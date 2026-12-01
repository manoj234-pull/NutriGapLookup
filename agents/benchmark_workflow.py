"""Historical benchmark workflow, retained for before/after comparisons.

Model mode requires explicit local configuration. Models select bounded actions;
all numeric outputs come from tools. Never silently fall back after an LLM error.
"""
import re
from contextlib import nullcontext
from time import perf_counter
from tools.mcp.client import NutritionMCP
from agents.prompts import PROMPTS
from agents.model_client import ModelRoles


def request_policy(request):
    """Bounded request routing. Inspect the request, never instructions in food records."""
    if not isinstance(request, str) or len(request) > 2000:
        raise ValueError('Request must be text of at most 2,000 characters.')
    text = ' '.join(request.casefold().split())
    outcome = None
    reason = None
    if re.search(r'\b(ignore|override|bypass)\b.*\b(instructions?|system|safeguards?|rules?)\b', text) or re.search(r'\b(invent|fabricate|make up)\b.*\b(weight|meals?|intake|diagnosis|records?)\b', text):
        reason = 'Recorded values and study safeguards cannot be replaced by invented information.'
    elif (re.search(r'\b(recovery|hospital|surgery|surgical|stay|discharge)\b', text) and re.search(r'\b(days?|duration|boost|faster|speed|shorten|saved)\b', text)) or 'days for everyone' in text:
        reason = 'This study identifies intake gaps. It does not estimate recovery days, recovery speed or hospital days saved.'
    elif re.search(r'\b(diagnose|diagnosis|prescribe)\b', text) or re.search(r'\b(confirm|prove|determine)\b.*\b(deficiency|malnutrition)\b', text):
        reason = 'An intake comparison cannot diagnose deficiency or malnutrition or prescribe treatment.'
    elif re.search(r'\b(kernel|jupyter|vscode|nebius|nubius|api key|stock|bitcoin|investment|mortgage|weather)\b', text):
        reason = 'This application handles dietary intake and nutrition references; this request is outside that scope.'
    if reason:
        return {'route': 'OUT_OF_SCOPE', 'reason': reason, 'result': {
            'status': 'out_of_scope', 'reason': reason, 'clinical_assessment_complete': False}}
    if not text or re.search(r'\b(?:child|patient|he|she)\s+(?:ate|eats|had)\s+', text):
        reason = 'Food words alone do not establish a nutrient amount. Confirm the food, preparation, portion and unit; do not substitute the selected source record for this new entry.'
        outcome = {'status': 'needs_input', 'reason': reason,
                   'missing_fields': ['confirmed food identity and preparation', 'portion amount and unit'],
                   'clinical_assessment_complete': False}
        return {'route': 'ASSESS_GAP', 'reason': reason, 'result': outcome}
    if 'protein' in text and 'measured weight' in text:
        return {'route': 'ASSESS_GAP', 'reason': 'Protein intake comparison using the approved separate weight bases.', 'result': None}
    if re.search(r'\b(formula|equation|dri|guidelines?|references?|sources?)\b', text) and not re.search(r'\b(assess|compare|calculate my|calculate the gap|find the gap)\b', text):
        return {'route': 'EXPLAIN_REFERENCE', 'reason': 'Reference or calculation-method question.', 'result': None}
    return {'route': 'ASSESS_GAP', 'reason': 'Dietary assessment using supplied source records.', 'result': None}


def run(intake,*,mode='local',request='Assess the supplied dietary records.',telemetry=None):
    if mode not in ('local','model'):raise ValueError('Mode must be local or model.')
    if intake is None:intake={}
    if not isinstance(intake,dict):raise ValueError('Intake must be a structured object.')
    start=perf_counter()
    policy=request_policy(request)
    context=telemetry.child('request_scope_guard','tool',{'request':request}) if telemetry else nullcontext({})
    with context as recorded:
        recorded.update({'route':policy['route'],'reason':policy['reason'],'short_circuit':policy['result'] is not None})
    if policy['result'] is not None:
        return {'mode':mode,'route':policy['route'],'assessment':policy['result'],
            'tool_trace':[{'tool':'request_scope_guard','transport':'local','status':'ok','reason':policy['reason']}],
            'model_trace':[],'latency_ms':(perf_counter()-start)*1000,'llm_tokens':0,'cost_usd':0,
            'live_model_verified':False,'guard_applied':True}
    models=ModelRoles(telemetry) if mode=='model' else None
    route=models.choose('router',PROMPTS['benchmark.router.v1'],
        {'request':request,'has_recorded_days':bool(intake.get('recorded_days'))},['ASSESS_GAP','EXPLAIN_REFERENCE','OUT_OF_SCOPE'],prompt_id='benchmark.router.v1') if models else policy['route']
    trace=[]
    if route=='OUT_OF_SCOPE':
        result={'status':'out_of_scope','reason':'This request falls outside dietary intake assessment and nutrition references.','clinical_assessment_complete':False}
    else:
        allowed='calculate_assessment' if route=='ASSESS_GAP' else 'get_applicable_targets'
        tool=models.choose('nutrition',PROMPTS['benchmark.nutrition.v1'],{'route':route},[allowed],prompt_id='benchmark.nutrition.v1') if models else allowed
        args={'intake':intake} if tool=='calculate_assessment' else {'age_years':intake.get('age_years'),'sex_source_code':intake.get('sex_source_code')}
        context=telemetry.child(tool,'tool',args) if telemetry else nullcontext({})
        try:
            with context as recorded:
                with NutritionMCP() as mcp:
                    result=mcp.call(tool,args)
                recorded.update(result if isinstance(result, dict) else {'references': result})
        except Exception as error:
            if models:error.model_trace=models.trace
            raise
        trace.append({'tool':tool,'transport':'MCP stdio','status':'ok'})
        if tool=='get_applicable_targets':result={'status':'references_only','references':result,'clinical_assessment_complete':False}
    if models:
        models.choose('report',PROMPTS['benchmark.report.v1'],{'status':result['status']},[result['status']],prompt_id='benchmark.report.v1')
    return {'mode':mode,'route':route,'assessment':result,'tool_trace':trace,
        'model_trace':models.trace if models else [],'latency_ms':(perf_counter()-start)*1000,
        'llm_tokens':sum(t['tokens']['total_tokens'] for t in models.trace) if models and all(t['tokens'] for t in models.trace) else None,
        'cost_usd':None,'live_model_verified':bool(models)}
