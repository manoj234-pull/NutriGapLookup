"""Source-backed report evidence and the recorded clinician's wording.

The LLM chooses relevant findings and their order. It cannot invent numbers,
remove missing-information notices, or change approved clinical language.
"""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NAMES = {'KCAL':'Energy', 'PROT':'Protein', 'CARB':'Carbohydrate', 'TFAT':'Fat',
         'IRON':'Iron', 'FDFE':'Folate', 'VB12':'Vitamin B12'}


def diary_context(patient):
    """Only necessary non-identifying facts go to the model, never patient IDs/dates."""
    return {
        'age_years': patient.get('age_years'),
        'sex_source_code': patient.get('sex_source_code'),
        'measured_weight_kg': patient.get('measured_weight_kg'),
        'requires_special_diet': patient.get('requires_special_diet'),
        'days': [{'day':d['day'], 'submitted':d.get('complete',False),
                  'food_entries':len(d['foods']),
                  'unknown_amounts':sum(f.get('grams') is None for f in d['foods']),
                  'estimated_amounts':sum(f.get('amount_estimated') is True for f in d['foods']),
                  'known_nutrient_entries':sum(any(v is not None for v in f.get('nutrient_contributions',{}).values()) for f in d['foods'])}
                 for d in patient['days']],
        'scope':f"{len(patient['days'])} recorded diary days; only submitted days enter averages. Usual-intake reference comparison, not postoperative targets.",
        'supplement_support':'not implemented; food-only partial results',
        'energy_target_support':'not implemented; recorded calories only',
    }


def inspect_diary(patient):
    """Read-only MCP tool: identify recorded facts and missing input, without guessing."""
    context = diary_context(patient)
    issues = []
    def add(ident, text): issues.append({'id':ident, 'text':text})
    for day in context['days']:
        n=day['day']
        if not day['submitted'] or not day['food_entries']:
            add(f'incomplete_day_{n}', f'Day {n} is incomplete. Were meals skipped or not recorded? Partial totals do not enter the daily average.')
        if day['unknown_amounts']:
            add(f'amount_day_{n}', f'Please clarify the unknown food amounts for Day {n}, using measured amounts or labelled caregiver estimates.')
    if context['measured_weight_kg'] is None:
        add('measured_weight', 'Please add the current measured weight for the weight-based protein comparison. Guideline weight is shown separately and is not a substitute.')
    if context['requires_special_diet'] is None:
        add('eligibility', 'Please confirm whether special nutrition is required. The available comparison does not establish clinical eligibility.')
    add('supplements', 'Please record whether supplements were taken and their confirmed amounts. Supplement calculation is not yet supported here, so the displayed totals include food only.')
    add('energy', 'An individual calorie target is not calculated here. Height, measured weight and clinician-confirmed activity would be needed for that assessment.')
    add('upper_limits', 'Upper intake limits have not been checked. That requires confirmed supplement details and the applicable nutrient-specific limits; the reference targets shown are not upper limits.')
    add('additional_records', 'Are there additional food records available to help clarify possible gaps and the overall intake trend? Only recorded days can be used.')
    return {'context':context, 'follow_ups':issues,
            'can_compare_recorded_foods':any(d['food_entries'] and d['known_nutrient_entries'] for d in context['days'])}


def evidence_for_report(patient, summary=None):
    """Build factual sentences from tools. Source paths remain attached to each finding."""
    review=inspect_diary(patient)
    evidence={'findings':[], 'follow_ups':review['follow_ups']}
    def add(ident, text, path, url=None):
        evidence['findings'].append({'id':ident, 'text':text, 'evidence_path':path, 'source_url':url})
    add('snapshot', 'This is a snapshot of the recorded diet, not a full picture of usual intake.', 'patient.days')
    if any(d['estimated_amounts'] for d in review['context']['days']):
        add('estimates', 'Caregiver-estimated amounts are included and labelled as estimates.', 'patient.days.foods.amount_estimated')
    if any(d['unknown_amounts'] for d in review['context']['days']):
        # Verbatim final caregiver wording accepted in the conversation.
        add('unknown_amount', "That's okay. We'll mark the amount as unknown rather than guess. While this means we may not be able to calculate a complete nutrient total for that day, we will try to use the following data from the following days to create an overall trend estimate to analyze.", 'patient.days.foods.grams')
    if summary is None:
        return evidence
    a=summary['assessment']
    for index, row in enumerate(a.get('reference_comparisons', [])):
        k=row['nutrient']; name=NAMES[k]; amount=row['mean_food_intake']; gap=row['food_only_shortfall']
        text=(f'{name}: the available records do not support a complete comparison.' if amount is None else
              f'{name}: recorded daily average {amount:.2f} {row["unit"]}; reference {row["reference"]:g} {row["unit"]}; possible food-only gap {gap:.2f} {row["unit"]}.')
        add('reference_'+k, text, f'assessment.reference_comparisons.{index}', row['source_url'])
        # Show day variation even where the average meets the reference.
        below=[d['day'] for d in summary['days'] if d.get('complete') and d.get('totals',{}).get(k) is not None and d['totals'][k]<row['reference']]
        if below:
            add('daily_'+k, f'{name}: recorded intake was below the reference on day(s) '+', '.join(map(str,below))+'.', 'days.totals.'+k, row['source_url'])
    target=a.get('primary_protein_target'); mean=a.get('mean_food_totals',{}).get('PROT')
    benchmark=a.get('guideline_reference_protein_comparison') or {}
    if mean is not None:
        text=f'Protein: recorded daily average {mean:.2f} g. '
        text+=('Measured-weight target is unavailable. ' if target is None else f'Measured-weight target: {target:.2f} g/day. ')
        ref=benchmark.get('reference_weight_target_g_per_day')
        if ref is not None:text+=f'Separate guideline-weight target: {ref:.2f} g/day.'
        add('protein',text,'assessment.primary_protein_target',benchmark.get('source_url'))
    for i,row in enumerate(a.get('macro_balance',{}).get('mean',[])):
        val=row.get('percent_recorded_energy')
        if val is not None:
            add('macro_'+row['nutrient'], f'{NAMES[row["nutrient"]]} supplies {val:.2f}% of recorded energy; reference range {row["reference_low"]:g}–{row["reference_high"]:g}% ({row["status"].replace("_"," ")}).',f'assessment.macro_balance.mean.{i}',row['source_url'])
    # The clinician requested individual-day findings as well as averages.
    # Reuse the tool's existing daily calculation; do not recalculate in the LLM.
    day_numbers={f'diary-day-{d["day"]}':d['day'] for d in summary['days']}
    for i,day in enumerate(a.get('macro_balance',{}).get('daily',[])):
        number=day_numbers.get(day['case_id'])
        if number is None or not day.get('included_in_average'):continue
        for j,row in enumerate(day.get('comparisons',[])):
            val=row.get('percent_recorded_energy')
            if val is not None and row['status'] in ('below_range','above_range'):
                add(f'daily_macro_{number}_{row["nutrient"]}',
                    f'Day {number}: {NAMES[row["nutrient"]]} supplies {val:.2f}% of recorded energy; reference range {row["reference_low"]:g}–{row["reference_high"]:g}% ({row["status"].replace("_"," ")}).',
                    f'assessment.macro_balance.daily.{i}.comparisons.{j}',row['source_url'])
    # Never use the reassuring no-gap message merely because some comparisons are unknown.
    if not a.get('missing_fields') and a.get('clinical_assessment_complete') is True and all(r.get('food_only_shortfall')==0 for r in a.get('reference_comparisons',[])) and a.get('reference_comparisons'):
        messages=json.loads((ROOT/'data/reviews/nhanes_batch_01/caregiver_message_review.json').read_text(encoding='utf-8'))
        text=next(x['message'] for x in messages['accepted_messages'] if x['topic']=='No gap identified')
        add('reassuring',text,'assessment.reference_comparisons')
    return evidence


def report_from_evidence(selection, evidence):
    """Resolve selected IDs after inference; fabricated statements cannot be displayed."""
    if set(selection)!={'finding_ids','follow_up_ids'}:raise ValueError('Invalid report fields.')
    result={}
    for key, group in [('finding_ids','findings'),('follow_up_ids','follow_ups')]:
        ids=selection[key]; available={r['id']:r for r in evidence[group]}
        if not isinstance(ids,list) or any(not isinstance(x,str) for x in ids) or len(ids)!=len(set(ids)) or any(x not in available for x in ids):
            raise ValueError('Report cites unsupported or duplicate evidence.')
        # All unresolved information must remain visible. The AI can prioritize its order.
        if group=='follow_ups' and set(ids)!=set(available):raise ValueError('Report omitted missing information.')
        if group=='findings' and available and not ids:raise ValueError('Report omitted all findings.')
        required={'snapshot','estimates','unknown_amount'} & set(available)
        required.update(k for k in available if k.startswith('daily_macro_'))
        if group=='findings' and not required<=set(ids):raise ValueError('Report omitted an uncertainty notice.')
        result[group]=[available[x] for x in ids]
    return result
