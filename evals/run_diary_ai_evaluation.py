"""Run the CURRENT diary AI after real food-ID/quantity entry, then join frozen answers.

Explicit paid invocation: python -m evals.run_diary_ai_evaluation --live --all
For one case: --live --case-id MASTER-NHANES-J-100564
No clinical gold is changed. One-day survey records stay one-day records; this
evaluates the backend's partial assessment, not the UI's two-day submission gate.
"""
import argparse
import gzip
import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from agents.diary_assessment import DiaryAssessmentAgent, VERSION
from evals.food_entry_evaluation import load_dataset, execute_case, score_case
from evals.diary_evidence import verify_diary
from nutrition.diary_review import evidence_for_report, report_from_evidence
from evals.judge import judge_response, summarize_judgments

ROOT=Path(__file__).resolve().parents[1]


def run_cases(ids, out):
    cases, answers, manifest=load_dataset()
    selected=list(cases) if ids is None else ids
    if not selected or len(set(selected))!=len(selected) or any(i not in cases for i in selected):
        raise ValueError('Choose unique existing source case IDs.')
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    source_paths=['agents/diary_assessment.py','agents/prompts.py','agents/model_client.py','agents/benchmark_workflow.py',
                  'nutrition/diary_review.py','tools/mcp/server.py','evals/judge.py','evals/run_diary_ai_evaluation.py']
    run_manifest={'workflow_version':VERSION,'case_ids':selected,'master_size':len(cases),
        'expected_answers_supplied_to_models':False,'source_inputs':'data/golden/nhanes_300_food_entry_v1/inputs.jsonl',
        'expected_answers':'data/golden/nhanes_300_food_entry_v1/expected_answers.jsonl',
        'scope':'Current model-directed backend after food entry; numerical/reference/report checks, not clinical or general routing accuracy.',
        'source_hashes':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in source_paths},
        'clinical_rule_sources':['CLINICAL_SCOPE.md','data/reviews/nhanes_batch_01/CLINICIAN_DECISIONS.md',
            'data/reviews/nhanes_batch_01/caregiver_message_review.json'],
        'lesson_basis':'Week 3 router/tool loop; Week 4 run actual inputs before scoring against separate references.',
        'synthetic_cases_added':0}
    (out/'manifest.json').write_text(json.dumps(run_manifest,indent=2),encoding='utf-8')
    rows=[];agent=DiaryAssessmentAgent(log_dir=out/'model_calls')
    (ROOT/'tmp').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as tmp, (out/'results.jsonl').open('x',encoding='utf-8') as stream:
        for index, ident in enumerate(selected,1):
            case=cases[ident];start=perf_counter()
            row={'case_id':ident,'passed':False,'error':None}
            try:
                # Input-only UI/controller path; no reference answers enter execution.
                entry=execute_case(case,Path(tmp)/(ident+'.sqlite'))
                patient={'age_years':case['age_years'],'sex_source_code':int(case['sex_source_code']),
                    'measured_weight_kg':None,'requires_special_diet':None,'days':entry['days']}
                output=agent.run(patient)
                row.update(route=output['route'],metrics=output['metrics'],tools=output['tool_trace'])
                if output['summary'] is None:
                    row['error']='Unexpected clarification for source records with known nutrients'
                else:
                    actual={**entry,'summary':output['summary']}
                    scored=score_case(case,actual,answers[ident])  # Join expected answers AFTER execution.
                    audit=verify_diary(patient,output['summary'])
                    evidence=evidence_for_report(patient,output['summary'])
                    report=output['agent_report']
                    checked=report_from_evidence({'finding_ids':[f['id'] for f in report['findings']],
                        'follow_up_ids':[f['id'] for f in report['follow_ups']]},evidence)
                    row.update(calculation_pass=scored['calculation_pass'], arithmetic_verification_pass=audit['passed'],
                        report_evidence_pass=checked==report, survey_agreement_pass=scored['survey_agreement_pass'],
                        failures=scored['failures']+audit['failures'])
                    row['passed']=scored['calculation_pass'] and audit['passed'] and checked==report and output['route']=='compare_intake'
                with gzip.open(out/(ident+'_output.json.gz'),'wt',encoding='utf-8') as saved:
                    json.dump(output,saved,allow_nan=False)
            except Exception as error:
                # Preserve failure type without provider credential-bearing messages.
                row['error']=type(error).__name__
                calls=getattr(error,'model_trace',[])
                row['metrics']={'model_calls':len(calls),'model_run_id':getattr(error,'model_run_id',None),
                    'tokens':sum(c['tokens']['total_tokens'] for c in calls) if calls and all(c.get('tokens') for c in calls) else None}
            row['elapsed_ms']=(perf_counter()-start)*1000
            rows.append(row);stream.write(json.dumps(row,allow_nan=False)+'\n');stream.flush()
            print(f'{index}/{len(selected)} {ident}: '+('PASS' if row['passed'] else 'FAIL '+str(row['error'])),flush=True)
    passed=sum(r['passed'] for r in rows)
    tokens=[r.get('metrics',{}).get('tokens') for r in rows]
    summary={'requested':len(selected),'completed':len(rows),'passed':passed,
        'accuracy_percent':passed/len(selected)*100,'accuracy_formula':f'({passed} correct / {len(selected)} requested) x 100',
        'metric_scope':run_manifest['scope'],
        'classification_note':'This source set supplies comparison cases; no claim of balanced routing precision/recall.',
        'mean_latency_ms':sum(r['elapsed_ms'] for r in rows)/len(rows),
        'total_tokens':sum(tokens) if all(t is not None for t in tokens) else None,
        'model_calls':sum(r.get('metrics',{}).get('model_calls',0) for r in rows),
        'survey_agreement_cases':sum(r.get('survey_agreement_pass',False) for r in rows),
        'judge_calibration_executed':False,'gold_changed':False}
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    # Judge only after execution and numeric scoring. Its opinion is separate.
    summary['judge_evaluation'] = judge_saved(out)
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    return summary


def judge_saved(run_folder):
    """Review immutable saved answers; each attempt gets a new results folder.

    Public benchmark records only. Never load private patient diaries here.
    This also permits reevaluation without paying for another assessment run.
    """
    import os
    from contextlib import nullcontext
    from dotenv import load_dotenv
    from tools.observability.tracing import CaseTrace, make_client
    load_dotenv()
    folder = Path(run_folder).resolve()
    if not folder.is_relative_to((ROOT/'data/evaluations').resolve()):
        raise ValueError('Select a public benchmark evaluation folder.')
    manifest = json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    cases, answers, _ = load_dataset()
    ids = manifest['case_ids']
    if not ids or len(set(ids)) != len(ids) or any(k not in cases for k in ids):
        raise ValueError('Manifest must identify existing unique public benchmark cases.')
    out = folder/('judge_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'_'+uuid4().hex[:6])
    out.mkdir()
    refs = {name: json.loads((ROOT/'data/references'/name).read_text(encoding='utf-8'))
            for name in ['shared_clinician_rules.json', 'protein_rules.json', 'macro_calculation_rules.json']}
    traced = os.getenv('LANGSMITH_TRACING', '').lower() == 'true'
    client = make_client() if traced else None
    rows = []
    for ident in ids:
        row = {'case_id': ident}
        saved = folder/(ident+'_output.json.gz')
        if not saved.exists():
            row['judge'] = {'passed': None, 'error': 'NoSavedAgentAnswer', 'verdict': None}
        else:
            with gzip.open(saved, 'rt', encoding='utf-8') as stream:
                answer = json.load(stream)
            # Exclude agent reasoning, earlier scores, and human labels from judge inputs.
            visible = {key: answer.get(key) for key in ['route', 'summary', 'agent_report']}
            expected = answers[ident]
            reference = {'daily_expected': [{'day': d['day'], 'totals': d['totals'],
                'foods': [{k: f[k] for k in ['fdc_id', 'description', 'grams', 'nutrients', 'source_url']}
                          for f in d['foods']]} for d in expected['days']],
                'means': expected['means'], 'references': expected['references'],
                'approved_rules': refs,
                'known_missing': ['measured weight', 'supplements', 'clinical eligibility'],
                'scope': 'Public dietary snapshot; no observed surgery history; partial assessment only.'}
            trace = CaseTrace(client=client, project=os.getenv('LANGSMITH_PROJECT', 'NutriGapLookup'),
                              case_id=ident, metadata={'scope': 'offline_diary_judge', 'calibrated': False}) if client else None
            try:
                with trace.case({'case_id': ident}) if trace else nullcontext():
                    row['judge'] = judge_response(cases[ident], visible, reference, telemetry=trace)
                    if trace:
                        row['trace_id'] = str(trace.root.id)
                        trace.finish({'passed': row['judge']['passed'], 'error': row['judge']['error']})
                if client and row['judge']['verdict']:
                    agent_trace = answer.get('metrics', {}).get('trace_id')
                    if agent_trace:
                        session_id = client.read_run(agent_trace).session_id
                        row['feedback_ids'] = []
                        for criterion in ('relevant', 'supported', 'complete'):
                            feedback = client.create_feedback(run_id=agent_trace,
                                key='judge_' + criterion,
                                score=row['judge']['verdict'][criterion],
                                session_id=session_id,
                                comment='Uncalibrated offline judge opinion. ' + ' '.join(row['judge']['verdict']['reasons']),
                                source_run_id=row.get('trace_id'))
                            row['feedback_ids'].append(str(feedback.id))
            except Exception as error:
                # A trace/service failure must remain visible rather than aborting
                # the batch or counting an unjudged answer as a passing answer.
                row.setdefault('judge', {'passed': None, 'verdict': None, 'error': type(error).__name__})
                row['trace_error'] = type(error).__name__
            row['agent_output_sha256'] = hashlib.sha256(saved.read_bytes()).hexdigest()
        rows.append(row)
        # Save each completed call immediately, including judge errors.
        with (out/'results.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row, allow_nan=False)+'\n')
        print(f'Judge {ident}: {row["judge"]["passed"]} {row["judge"]["error"] or ""}', flush=True)
    summary = summarize_judgments(rows)
    summary['results_folder'] = str(out.relative_to(ROOT))
    (out/'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    # A concrete feedback queue for refinement; never silently rewrite gold labels.
    failures = [{'case_id': r['case_id'], 'verdict': r['judge'].get('verdict'),
                 'error': r['judge']['error'], 'review_status': 'unreviewed_judge_flag'}
                for r in rows if r['judge']['passed'] is not True]
    (out/'feedback.json').write_text(json.dumps(failures, indent=2), encoding='utf-8')
    (out/'manifest.json').write_text(json.dumps({'source_run': str(folder.relative_to(ROOT)),
        'case_ids': ids, 'judge_model': os.environ['JUDGE_MODEL'],
        'judge_code_sha256': hashlib.sha256((ROOT/'evals/judge.py').read_bytes()).hexdigest(),
        'source_hashes': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [ROOT/'agents/prompts.py', ROOT/'data/golden/nhanes_300_food_entry_v1/expected_answers.jsonl',
                      ROOT/'data/golden/nhanes_300_food_entry_v1/inputs.jsonl']},
        'gold_changed': False, 'calibrated': False}, indent=2), encoding='utf-8')
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',help='Authorize paid model calls and configured traces for public source records.')
    select=parser.add_mutually_exclusive_group(required=True)
    select.add_argument('--all',action='store_true');select.add_argument('--case-id',action='append')
    select.add_argument('--judge-saved', type=Path, help='Judge an existing run without repeating assessment calls.')
    args=parser.parse_args()
    if not args.live:parser.error('Pass --live explicitly to run models.')
    if args.judge_saved:
        print(json.dumps(judge_saved(args.judge_saved), indent=2))
        return 0
    out=ROOT/'data/evaluations'/('diary_ai_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'_'+uuid4().hex[:6])
    summary=run_cases(None if args.all else args.case_id,out)
    print(json.dumps({'results':str(out),'summary':summary},indent=2))
    return 0 if summary['passed']==summary['requested'] else 1


if __name__=='__main__':raise SystemExit(main())
