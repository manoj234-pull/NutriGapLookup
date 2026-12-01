"""Model-directed diary assessment using read-only MCP tools; no AI intake edits."""
import os
import threading
import logging
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager, nullcontext
from time import perf_counter

from agents.model_client import ModelRoles
from agents.prompts import PROMPTS
from nutrition.diary import validate_profile
from nutrition.diary_review import diary_context, evidence_for_report, report_from_evidence
from tools.observability.tracing import CaseTrace
from tools.mcp.client import NutritionMCP
from tools.observability.prompt_log import save_private_model_run

VERSION='manual-diary-agent-v4'
MAX_DECISIONS=5
TIME_LIMIT_SECONDS=100


def choice_schema(field, choices):
    return {'type':'object','properties':{field:{'type':'string','enum':choices}},
            'required':[field],'additionalProperties':False}


class RedactedTrace(CaseTrace):
    @contextmanager
    def child(self,name,run_type,inputs,metadata=None):
        with super().child(name,run_type,{'content':'redacted'},metadata) as output:
            yield output
            # Keep resource measurements, but no private patient evidence in hosted traces.
            usage=output.get('usage_metadata')
            output.clear();output['content']='redacted'
            if usage is not None:output['usage_metadata']=usage


class DiaryAssessmentAgent:
    def __init__(self,log_dir=None):
        self.models=None;self.client=None;self.lock=threading.Lock()
        self.log_dir=Path(log_dir) if log_dir is not None else Path(__file__).resolve().parents[1]/'data/private/model_runs'

    def run_decisions(self,patient,telemetry,started):
        # Names are for the local UI, never model context or MCP arguments.
        patient={k:v for k,v in patient.items() if k!='patient_name'}
        context=diary_context(patient)
        tools=[];observations={};summary=None

        def decision(role,payload,schema):
            if perf_counter()-started>TIME_LIMIT_SECONDS:raise TimeoutError('Assessment time limit reached. No completed report was saved.')
            prompt_id=f'diary.{role}.v3' if role=='report' else f'diary.{role}.v2'
            return self.models.structured(role,PROMPTS[prompt_id],payload,schema,prompt_id=prompt_id)

        with NutritionMCP() as mcp:
            def call(name):
                # Bind arguments to the saved patient, never model-invented weights/IDs.
                if name in ('assess_diary','inspect_diary'):args={'patient':patient}
                elif name=='get_applicable_targets':args={'age_years':patient['age_years'],'sex_source_code':patient['sex_source_code']}
                elif name=='calculate_protein_targets':args={'age_years':patient['age_years'],
                    'current_measured_weight_kg':patient.get('measured_weight_kg'),
                    'sex':{1:'male',2:'female'}[patient['sex_source_code']]}
                else:raise ValueError('Unsupported assessment tool.')
                if name in observations:raise ValueError('Repeated tool call stopped; no silent retry.')
                tool_started=perf_counter()
                ctx=telemetry.child(name,'tool',{'saved_record':'redacted'}) if telemetry else nullcontext({})
                with ctx as logged:
                    value=mcp.call(name,args);logged['completed']=True
                tools.append({'tool':name,'transport':'MCP stdio','status':'ok',
                              'latency_ms':(perf_counter()-tool_started)*1000})
                return value

            route=decision('router',context,choice_schema('route',['compare_intake','clarify_intake','out_of_scope']))['route']
            if route not in ('compare_intake','clarify_intake','out_of_scope'):raise ValueError('Invalid route.')
            if route=='out_of_scope':raise ValueError('AI classified this saved diary as outside scope; no comparison was saved. Review the profile and retry.')
            if route=='clarify_intake':
                review=call('inspect_diary');observations['inspect_diary']=review
                if review['can_compare_recorded_foods']:
                    raise ValueError('AI requested clarification despite usable food records; no comparison was saved.')
                evidence=evidence_for_report(patient)
            else:
                tool_choices=['assess_diary','inspect_diary','get_applicable_targets','calculate_protein_targets']
                for _ in range(MAX_DECISIONS):
                    # The same saved diary cannot benefit from rerunning an
                    # identical read-only tool. Keep its result in context and
                    # let the AI choose among the actions that remain useful.
                    actions=[name for name in tool_choices if name not in observations]
                    if summary is not None:actions.append('finish')
                    action=decision('nutrition',{'diary':context,'observations':observations,
                        'available_actions':actions,
                        'remaining_decisions':MAX_DECISIONS-len(observations)},choice_schema('action',actions))['action']
                    if action not in actions:raise ValueError('Repeated or unavailable assessment action.')
                    if action=='finish':
                        if summary is None:raise ValueError('Cannot finish before the assessment tool succeeds.')
                        break
                    value=call(action)
                    if action=='assess_diary':
                        summary=value
                        # Aggregate tool evidence is sufficient; no private IDs or dates.
                        a=summary['assessment']
                        observations[action]={'assessment':{k:a[k] for k in (
                            'status','mean_food_totals','reference_comparisons','missing_fields',
                            'primary_protein_target','protein_reference_comparison',
                            'guideline_reference_protein_comparison','macro_balance',
                            'overall_food_plus_supplement_totals','upper_limit_assessment',
                            'energy_target','assessment_basis') if k in a}}
                    else:observations[action]=value
                else:raise ValueError('Assessment decision limit reached; no completed report was saved.')
                evidence=evidence_for_report(patient,summary)

        schema={'type':'object','properties':{},'required':['finding_ids','follow_up_ids'],'additionalProperties':False}
        for key,group in [('finding_ids','findings'),('follow_up_ids','follow_ups')]:
            schema['properties'][key]={'type':'array','items':{'type':'string','enum':[r['id'] for r in evidence[group]]},'maxItems':len(evidence[group])}
        selection=decision('report',evidence,schema)
        report=report_from_evidence(selection,evidence)
        return {'route':route,'summary':summary,'agent_report':report,'tool_trace':tools,'workflow_version':VERSION}

    def run(self,patient):
        # Invariants are not delegated: an LLM cannot admit excluded patients.
        validate_profile(patient.get('age_years'),patient.get('sex_source_code'),patient.get('measured_weight_kg'),patient.get('requires_special_diet'))
        if patient.get('requires_special_diet') is True or patient.get('eligible') is False:
            raise ValueError('Special nutrition is outside this usual-diet comparison.')
        with self.lock:
            started=perf_counter();trace=None;run_id='diary-'+uuid4().hex
            if self.models is None:self.models=ModelRoles()
            if os.getenv('LANGSMITH_TRACING','true').lower()=='true':
                from langsmith import Client
                if self.client is None:
                    self.client=Client(api_key=os.environ['LANGSMITH_API_KEY'],api_url=os.getenv('LANGSMITH_ENDPOINT') or 'https://api.smith.langchain.com',
                        workspace_id=os.getenv('LANGSMITH_WORKSPACE_ID') or None,auto_batch_tracing=True)
                trace=RedactedTrace(client=self.client,project=os.getenv('LANGSMITH_PROJECT','pediatric-nutrition-gap'),case_id='redacted',
                    metadata={'workflow':VERSION,'dataset_version':'user-entered-diary','patient_data_redacted':True,
                              'scope':'local_manual_diary','model_run_id':run_id,'prompt_version':'diary-v2'})
            ctx=trace.case({'record':'redacted'}) if trace else nullcontext(None)
            with ctx as telemetry:
                self.models.telemetry=telemetry;self.models.trace=[];metrics=None
                try:
                    result=self.run_decisions(patient,telemetry,started)
                    metrics={'latency_ms':(perf_counter()-started)*1000,
                        'tokens':sum(x['tokens']['total_tokens'] for x in self.models.trace) if all(x['tokens'] for x in self.models.trace) else None,
                        'known_tokens':sum((x.get('tokens') or {}).get('total_tokens',0) for x in self.models.trace),
                        'calls_with_unknown_tokens':sum(x.get('tokens') is None for x in self.models.trace),
                        'model_calls':len(self.models.trace),'tool_calls':len(result['tool_trace']),'model_run_id':run_id,
                        'trace_id':str(trace.root.id) if trace else None}
                    if trace:trace.finish({'route':result['route'],**metrics})
                    return {**result,'metrics':metrics}
                except Exception as error:
                    # Preserve successful earlier calls even if a later decision fails.
                    error.model_trace=self.models.trace
                    error.model_run_id=run_id
                    raise
                finally:
                    try:
                        save_private_model_run(self.log_dir,run_id,self.models.trace)
                        if metrics is not None:metrics['prompt_log_saved']=True
                    except OSError:
                        logging.getLogger(__name__).warning('Could not save the private model-run log.')
                        if metrics is not None:metrics['prompt_log_saved']=False
                    self.models.telemetry=None
