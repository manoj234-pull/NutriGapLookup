"""Offline dietary assessment: observed food contributions, never invented intake.

Reference comparisons are conditional arithmetic, not clinical eligibility checks.
This pilot adapter supports the NHANES contract; it is not a caregiver diary parser.
"""
import json
from decimal import Decimal
from pathlib import Path
from nutrition.intake_totals import calculate_totals, UNITS, valid_amount
from nutrition.protein_targets import protein_targets
from nutrition.derived_comparisons import derive_comparisons

ROOT=Path(__file__).resolve().parents[1]
PILOT=json.loads((ROOT/'config/pilot.json').read_text())
NUTRIENTS={'vitamin_b12':'VB12','folate':'FDFE','iron':'IRON'}

def references(age_years, sex_source_code):
    if not valid_amount(age_years):return []
    sex={1:'male',2:'female'}.get(sex_source_code)
    return [r for r in json.loads((ROOT/'data/references/target_candidates.json').read_text())['candidates']
        if r['clinical_review']=='approved_reference_selection_in_chat'
        and r['age_min_years']<=age_years<r['age_max_years']+1
        and (not r.get('sex') or r['sex']==sex)]

def assess(intake):
    if not isinstance(intake,dict):raise ValueError('Input must be an object.')
    days=intake.get('recorded_days')
    if not isinstance(days,list) or not days:
        return {'status':'needs_input','missing_fields':['recorded_days'],'clinical_assessment_complete':False}
    age=intake.get('age_years');sex_code=intake.get('sex_source_code')
    if not valid_amount(age) or not PILOT['minimum_age_years']<=age<PILOT['maximum_age_exclusive']:
        return {'status':'unsupported','missing_fields':['age within configured pilot scope'],'clinical_assessment_complete':False}
    if intake.get('requires_special_diet') is True or intake.get('eligible') is False:
        return {'status':'out_of_scope','reason':'Existing special-nutrition exclusion applies.','clinical_assessment_complete':False}
    ids=[d.get('source_case_id') for d in days]
    if any(not isinstance(x,str) or not x for x in ids) or len(ids)!=len(set(ids)):
        raise ValueError('Each day needs a unique source_case_id.')
    daily=[];complete=[]
    for day in days:
        out=calculate_totals(day)
        # Reliable NHANES recall is the only implicit completeness evidence accepted.
        reliable=all(f.get('recall_status')==1 for f in day['foods'])
        is_complete=day.get('complete') if type(day.get('complete')) is bool else reliable
        included=is_complete and out['status']=='ok'
        entry={'case_id':day['source_case_id'],**out,'included_in_average':included,
               'record_status':'complete_record' if included else 'incomplete_day',
               'contains_estimates':any(f.get('amount_estimated') is True for f in day['foods'])}
        daily.append(entry)
        if included:complete.append(entry)
    means={k:float(sum(Decimal(str(d['totals'][k])) for d in complete)/len(complete)) if complete else None for k in UNITS}
    rows=references(age,sex_code)
    comparisons=[]
    for r in rows:
        if r['nutrient'] not in NUTRIENTS:continue
        k=NUTRIENTS[r['nutrient']];value=means[k]
        comparisons.append({'nutrient':k,'target_id':r['candidate_id'],'reference':r['value'],
            'unit':r['unit'],'mean_food_intake':value,
            'food_only_shortfall':float(max(Decimal(0),Decimal(str(r['value']))-Decimal(str(value)))) if value is not None else None,
            'days_below_reference':[d['case_id'] for d in daily if d['included_in_average'] and d['totals'][k]<r['value']],
            'source_url':r['source_url'],'applicability':'conditional food-only comparison; individual eligibility not established'})
    missing=['supplement use and confirmed amounts','clinical eligibility and context']
    if not complete:missing.append('at least one complete recorded day')
    if len(complete)<len(daily):missing.append('clarification of incomplete recorded days')
    # Supplement ingestion requires a source adapter and form/unit validation, not guessing.
    if intake.get('supplements') is not None:
        missing.append('supplement adapter/form-and-unit validation not implemented in this offline version')
    protein=protein_targets(age,intake.get('measured_weight_kg'),{1:'male',2:'female'}.get(sex_code))
    if protein['status']!='ok':missing.extend(protein['missing_fields'])
    missing.append('height and clinician-confirmed activity; energy tool integration pending')
    return {'status':'partial_assessment_needs_information','clinical_assessment_complete':False,
        'daily_food_totals':daily,'mean_food_totals':means,'units':dict(UNITS),
        'days_in_average':len(complete),'recorded_days':len(days),
        'reference_comparisons':comparisons,
        'overall_food_plus_supplement_totals':None,
        'primary_protein_target':protein['data']['measured_weight_target_g_per_day'] if protein['status']=='ok' else None,
        'protein_reference_comparison':protein,
        'energy_target':None,'missing_fields':missing,
        'assessment_basis':'Recorded food only. Available recall days are not a seven-day usual-intake assessment.',
        'next_action':'Check available additional days and clarify missing information before completing the overall assessment.',
        'upper_limit_assessment':'not_assessed; requires source-specific upper limits and supplement forms',
        **derive_comparisons(age,sex_code,means,daily),
        'version':'assessment-v2'}
