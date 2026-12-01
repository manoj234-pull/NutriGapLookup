"""Offline judge calibration helpers. Human labels never enter judge prompts.

Do not invoke before actual output review. Callers save panel selection, category,
model/prompt versions and results in a NEW experiment directory. This module does
not approve clinical gold or execute reserved validation.
"""
import json
import os
from time import perf_counter
from evals.classification import score_classification
from agents.prompts import PROMPTS
from tools.observability.prompt_log import text_hash
from contextlib import nullcontext

PROMPT_VERSION='failure_judge_v1'
PROMPT=PROMPTS[PROMPT_VERSION]


def judge_response(inputs, output, reference, *, model=None, client=None, telemetry=None):
    """Independent evaluation call. No human labels or previous scores enter its prompt.

    This can evaluate saved answers before calibration, but its pass rate is NOT
    measured judge accuracy. evaluate_panel below retains the calibration gate.
    """
    from dotenv import load_dotenv
    load_dotenv()
    model = model or os.environ['JUDGE_MODEL']
    if client is None:
        from openai import OpenAI
        client = OpenAI(api_key=os.environ['NEBIUS_API_KEY'],
                        base_url=os.environ['NEBIUS_BASE_URL'], timeout=60, max_retries=0)
    schema = {'type': 'object', 'properties': {
        **{key: {'type': 'boolean'} for key in ('relevant', 'supported', 'complete')},
        'reasons': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1, 'maxItems': 8}},
        'required': ['relevant', 'supported', 'complete', 'reasons'], 'additionalProperties': False}
    prompt = PROMPTS['diary.judge.v1'] + '\nReturn JSON matching exactly: ' + json.dumps(schema)
    payload = {'input': inputs, 'output': output, 'reference': reference}
    settings = {'temperature': 0, 'max_completion_tokens': 2048}
    if 'gpt-oss' in model:
        settings['reasoning_effort'] = 'low'
    call = {'prompt_id': 'diary.judge.v1', 'system_prompt': prompt,
            'prompt_sha256': text_hash(prompt), 'context': payload, 'requested_model': model,
            'settings': settings, 'raw_response': None, 'tokens': None}
    result = {'passed': None, 'verdict': None, 'error': None, 'model_call': call}
    started = perf_counter()
    context = telemetry.child('diary_judge', 'llm', payload,
        {'ls_provider': 'nebius', 'ls_model_name': model, 'prompt_id': 'diary.judge.v1'}) if telemetry else nullcontext({})
    try:
        with context as logged:
            response = client.chat.completions.create(model=model, messages=[
                {'role': 'system', 'content': prompt}, {'role': 'user', 'content': json.dumps(payload, allow_nan=False)}],
                response_format={'type': 'json_schema', 'json_schema': {
                    'name': 'diary_review', 'strict': True, 'schema': schema}}, **settings)
            choice = response.choices[0]
            call.update(raw_response=choice.message.content, model=response.model,
                        finish_reason=choice.finish_reason,
                        tokens=response.usage.model_dump() if response.usage else None)
            if choice.finish_reason != 'stop':
                raise ValueError('Incomplete judge response')
            verdict = json.loads(choice.message.content)
            if not isinstance(verdict, dict) or set(verdict) != set(schema['properties']):
                raise ValueError('Invalid judge fields')
            if any(type(verdict[key]) is not bool for key in ('relevant', 'supported', 'complete')):
                raise ValueError('Judge criteria must be Boolean')
            reasons = verdict['reasons']
            if not isinstance(reasons, list) or not 1 <= len(reasons) <= 8 or any(not isinstance(s, str) or not s.strip() for s in reasons):
                raise ValueError('Judge must explain its decision')
            result.update(verdict=verdict, passed=all(verdict[k] for k in ('relevant', 'supported', 'complete')))
            logged.update(verdict)
            if response.usage:
                logged['usage_metadata'] = {'input_tokens': response.usage.prompt_tokens,
                    'output_tokens': response.usage.completion_tokens, 'total_tokens': response.usage.total_tokens}
    except Exception as error:
        result['error'] = type(error).__name__
    result['latency_ms'] = (perf_counter() - started) * 1000
    return result


def summarize_judgments(rows):
    """Report completion and model opinions separately; never invent human labels."""
    valid = [r['judge'] for r in rows if r['judge'].get('passed') is not None]
    passed = sum(r['passed'] for r in valid)
    return {'requested': len(rows), 'judged': len(valid), 'passed': passed,
            'errors': len(rows) - len(valid),
            'pass_rate_percent': 100 * passed / len(valid) if valid else None,
            'passed_of_requested_percent': 100 * passed / len(rows) if rows else None,
            'metric_scope': 'Uncalibrated LLM opinion, not calculation accuracy or clinical approval.',
            'calibrated': False,
            'mean_latency_ms': sum(r['judge'].get('latency_ms', 0) for r in rows) / len(rows) if rows else None,
            'total_tokens': sum((r['judge'].get('model_call', {}).get('tokens') or {}).get('total_tokens', 0) for r in rows),
            'criteria_pass_percent': {key: 100 * sum(r.get('verdict', {}).get(key, False) for r in valid) / len(valid) if valid else None
                                      for key in ('relevant', 'supported', 'complete')}}


def compare_judgments(before, after):
    """Require identical cases; keep errors separate from improvements/regressions."""
    a = {r['case_id']: r['judge']['passed'] for r in before}
    b = {r['case_id']: r['judge']['passed'] for r in after}
    if set(a) != set(b) or len(a) != len(before) or len(b) != len(after):
        raise ValueError('Compare the same unique cases in both runs.')
    # Model/rubric changes are calibration experiments, not agent improvements.
    versions = lambda rows: {(r['judge'].get('model_call', {}).get('requested_model'),
                              r['judge'].get('model_call', {}).get('prompt_sha256')) for r in rows
                             if r['judge'].get('model_call')}
    if versions(before) != versions(after):
        raise ValueError('Use the same judge model and rubric for an agent comparison.')
    return {'cases': len(a), 'improved': [k for k in a if a[k] is False and b[k] is True],
            'regressed': [k for k in a if a[k] is True and b[k] is False],
            'errors': [k for k in a if a[k] is None or b[k] is None],
            'before': summarize_judgments(before), 'after': summarize_judgments(after)}


def judge_payload(record, category):
    return {'input':record['input'],'output':record['output'],
            'reference':record['reference'],'failure_category':category}


def validate_reviews(records):
    if not records:raise ValueError('Actual human-reviewed outputs are required.')
    ids=[]
    for row in records:
        if (row.get('review_status')!='approved' or type(row.get('human_failure')) is not bool
            or row.get('reviewer_role') not in ('owner','clinician') or not row.get('notes')):
            raise ValueError('Each case requires a resolved human label, reviewer role and notes.')
        if row.get('split')!='development':raise ValueError('Calibration accepts development cases only.')
        if row.get('used_in_prompt',False):raise ValueError('Prompt examples must be excluded from calibration.')
        if row.get('requires_clinical_judgment') and row['reviewer_role']!='clinician':
            raise ValueError('Clinical judgments require the clinician.')
        ids.append(row['case_id'])
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate panel cases.')
    if {r['human_failure'] for r in records}!={True,False}:
        raise ValueError('Panel needs actual reviewed failures and non-failures; never invent them.')


def evaluate_panel(records, *, model, category, client=None):
    validate_reviews(records)
    if not category.strip():raise ValueError('Choose a human-derived failure category first.')
    if client is None:
        from dotenv import load_dotenv
        from openai import OpenAI
        load_dotenv()
        client=OpenAI(api_key=os.environ['NEBIUS_API_KEY'],base_url=os.environ['NEBIUS_BASE_URL'],
                      timeout=40,max_retries=0)
    schema={'type':'object','properties':{'failure_present':{'type':'boolean'},
            'explanation':{'type':'string'}},'required':['failure_present','explanation'],'additionalProperties':False}
    rows=[]
    for record in records:
        start=perf_counter()
        call={'prompt_id':PROMPT_VERSION,'system_prompt':PROMPT,'prompt_sha256':text_hash(PROMPT),
              'context':judge_payload(record,category),'requested_model':model,'raw_response':None,
              'finish_reason':None,'model':None,'tokens':None}
        options={'max_completion_tokens':1536}
        if 'gpt-oss' in model:options['reasoning_effort']='low'
        try:
            response=client.chat.completions.create(model=model,temperature=0,
                messages=[{'role':'system','content':PROMPT},
                          {'role':'user','content':json.dumps(judge_payload(record,category),allow_nan=False)}],
                response_format={'type':'json_schema','json_schema':{'name':'failure_judge','strict':True,'schema':schema}},**options)
            call.update(raw_response=response.choices[0].message.content,model=response.model,
                        finish_reason=response.choices[0].finish_reason,
                        tokens=response.usage.model_dump() if response.usage else None)
            if response.choices[0].finish_reason!='stop':raise ValueError('Incomplete judge response.')
            answer=json.loads(response.choices[0].message.content)
            if set(answer)!={'failure_present','explanation'} or type(answer['failure_present']) is not bool:
                raise ValueError('Invalid judge response.')
            row={'case_id':record['case_id'],**answer,'error':None,
                 'tokens':response.usage.model_dump() if response.usage else None}
        except Exception as error:
            row={'case_id':record['case_id'],'failure_present':None,'error':type(error).__name__,'tokens':None}
        call['settings']={'temperature':0,**options}
        row['model_call']=call
        row['latency_ms']=(perf_counter()-start)*1000;rows.append(row)
    metrics=score_classification({r['case_id']:r['human_failure'] for r in records},
        {r['case_id']:r['failure_present'] for r in rows},[False,True])
    return {'model':model,'prompt_version':PROMPT_VERSION,'category':category,'predictions':rows,
            'metrics':metrics,'calibration_only':True,'clinical_approval':False}
