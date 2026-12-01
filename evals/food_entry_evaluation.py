"""Replay all 300 real records from food ID + quantity through the manual-save code.

Preparation reads raw USDA data with Decimal, without importing application
calculators. Execution receives no expected nutrient values. Scoring happens
after save_day and summary return. Historical survey answers remain unchanged.
"""
import argparse
import csv
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
import hashlib
import html
import gzip
import json
import math
from pathlib import Path
from statistics import mean
import tempfile
from time import perf_counter
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT/'data/golden/nhanes_300_v1'
DATASET = ROOT/'data/golden/nhanes_300_food_entry_v1'
SOURCE = ROOT/'data/sources/usda_fndds_2017_2018'
KEYS = {'KCAL': (1008, 'kcal'), 'PROT': (1003, 'g'), 'CARB': (1005, 'g'),
        'TFAT': (1004, 'g'), 'IRON': (1089, 'mg'), 'FDFE': (1190, 'ug'), 'VB12': (1178, 'ug')}
# NHANES contributions are published to whole kcal/DFE and .01 for the others.
# This diagnostic allowance is only half the published increment, not a fitted
# error budget. It does not hide differences between the two source releases.
SURVEY_HALF_INCREMENT = {k: .5 if k in ('KCAL', 'FDFE') else .005 for k in KEYS}
VERSION = 'food-entry-source-v1'
SCORER_VERSION = 'food-entry-source-v2'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line]


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def prepare_dataset(destination=DATASET):
    """Freeze a new input view of the SAME 300 participants; never edit the master."""
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError('Use a new dataset version; existing inputs and answer keys are read-only.')
    manifest = json.loads((SOURCE/'manifest.json').read_text())
    archive = SOURCE/manifest['archive']
    if digest(archive) != manifest['sha256']:
        raise ValueError('USDA archive hash does not match its source manifest.')
    with zipfile.ZipFile(archive) as z:
        foods = json.loads(z.read(manifest['member']), parse_float=Decimal)['SurveyFoods']
    sources = {int(f['foodCode']): f for f in foods}
    if len(sources) != len(foods):
        raise ValueError('Duplicate food codes: an exact food match is required.')
    original = read_rows(MASTER/'inputs.jsonl')
    old_gold = {r['case_id']: r['expected'] for r in read_rows(MASTER/'expected_answers.jsonl')}
    if len(original) != 300 or {r['case_id'] for r in original} != set(old_gold):
        raise ValueError('Expected the unchanged 300-case master.')
    entries, answers = [], []
    for record in original:
        ident, intake = record['case_id'], record['input']
        case = {'case_id': ident, 'age_years': intake['age_years'],
                'sex_source_code': int(intake['sex_source_code']), 'days': []}
        answer = {'case_id': ident, 'days': []}
        published = {r['case_id']: r['daily_totals'] for r in old_gold[ident]['daily_food_totals']}
        for day in intake['recorded_days']:
            entered = {'day': day['day'], 'source_case_id': day['source_case_id'], 'foods': []}
            wanted = {'day': day['day'], 'source_case_id': day['source_case_id'], 'foods': [],
                      'survey_daily_totals': published[day['source_case_id']]}
            for food in day['foods']:
                source = sources[food['food_code']]  # Exact official mapping; no fuzzy substitution.
                if (source['startDate'], source['endDate']) != ('1/1/2017', '12/31/2018'):
                    raise ValueError('Food code belongs to a different dietary cycle.')
                values = {n['nutrient']['id']: n for n in source['foodNutrients']}
                per100, calculated = {}, {}
                grams = Decimal(str(food['grams']))
                for key, (nid, unit) in KEYS.items():
                    nutrient = values[nid]
                    source_unit = nutrient['nutrient']['unitName'].lower().replace('µ', 'u').replace('μ', 'u')
                    if source_unit != unit:
                        raise ValueError('Unexpected source unit: '+key)
                    value = Decimal(str(nutrient['amount']))
                    per100[key], calculated[key] = float(value), float(value*grams/Decimal(100))
                row_id, fdc_id = f"{int(food['line']):08x}", str(source['fdcId'])
                entered['foods'].append({'id': row_id, 'fdc_id': fdc_id, 'quantity': food['grams'],
                                         'unit': 'g', 'amount_estimated': False})
                wanted['foods'].append({'id': row_id, 'fdc_id': fdc_id, 'survey_food_code': food['food_code'],
                    'description': source['description'], 'survey_description': food['description'],
                    'grams': food['grams'], 'per_100g': per100, 'nutrients': calculated,
                    'source_url': f'https://fdc.nal.usda.gov/food-details/{fdc_id}/nutrients',
                    'survey_nutrients': food['nutrient_contributions']})
            wanted['totals'] = {k: float(sum(Decimal(str(f['nutrients'][k])) for f in wanted['foods'])) for k in KEYS}
            case['days'].append(entered)
            answer['days'].append(wanted)
        answer['means'] = {k: float(sum(Decimal(str(d['totals'][k])) for d in answer['days'])/len(answer['days'])) for k in KEYS}
        # References are already clinician-approved. Only the intake side is recalculated.
        answer['references'] = [{k: r[k] for k in ('nutrient', 'reference', 'unit', 'source_url')}
                                for r in old_gold[ident]['reference_comparisons']]
        for ref in answer['references']:
            ref['mean_food_intake'] = answer['means'][ref['nutrient']]
            ref['food_only_shortfall'] = float(max(Decimal(0), Decimal(str(ref['reference']))-Decimal(str(ref['mean_food_intake']))))
        entries.append(case)
        answers.append(answer)
    destination.mkdir(parents=True)
    for filename, records in [('inputs.jsonl', entries), ('expected_answers.jsonl', answers)]:
        (destination/filename).write_text(''.join(json.dumps(r, allow_nan=False)+'\n' for r in records), encoding='utf-8')
    write_json(destination/'manifest.json', {
        'version': VERSION, 'source_participants': 300, 'recorded_days': sum(len(c['days']) for c in entries),
        'food_entries': sum(len(d['foods']) for c in entries for d in c['days']),
        'purpose': 'Additional food-entry evaluation view of the same 300 real master cases, not 300 new patients.',
        'input_boundary': 'Only food ID, recorded amount, unit and row identity enter save_day. No nutrient answers enter application inputs.',
        'answer_basis': 'Independent Decimal arithmetic from pinned raw USDA per-100-g data; survey contributions and published daily totals retained separately.',
        'limits': ['No invented missing day, measured weight, supplements or surgical eligibility.',
                   'Temporary diary dates are execution metadata, not observed NHANES dates.',
                   'Food IDs are explicit selections. Search ranking and browser clicks need separate checks.',
                   'This run measures deterministic entry and comparison code, not LLM interpretation or clinical correctness.'],
        'lesson_evidence': {
            'handout': 'Part 1: user-outcome metrics; Part 2: numeric and trajectory evaluators; Part 3: known answers before scoring; same cases for comparisons.',
            'session_1': 'Transcript 02:18:11-02:18:45; routing_agent_evals.ipynb cell 19 passes USER_INPUT only, then compares TARGET_INTENT; Routing Agent Evals.xlsx sheet 1_Golden Dataset separates these columns.',
            'session_2': 'Transcript 00:42:11-00:42:55 requires checking parameters and tool responses; RAG_Evals.ipynb cells 16/18 separate read-only gold and actual answers. Cell 25 tool-name F1 does not check arguments; do not copy that limitation.',
            'adaptation': 'Run selected ID/quantity through the real manual-save controller, check each saved food before totals, then compare daily totals and selected reference gaps.',
            'next_gate': 'Inspect actual mismatches; change one demonstrated fault and rerun the identical frozen inputs. No new clinical questions for existing rules.'},
        'files': {n: digest(destination/n) for n in ('inputs.jsonl', 'expected_answers.jsonl')},
        'sources': {str(p.relative_to(ROOT)): digest(p) for p in
                    [MASTER/'inputs.jsonl', MASTER/'expected_answers.jsonl', SOURCE/'manifest.json', archive]},
    })


def load_dataset():
    manifest = json.loads((DATASET/'manifest.json').read_text())
    for name, wanted in manifest['files'].items():
        if digest(DATASET/name) != wanted:
            raise ValueError('Food-entry golden file changed: '+name)
    for name, wanted in manifest['sources'].items():
        if digest(ROOT/name) != wanted:
            raise ValueError('Food-entry source changed: '+name)
    cases = {r['case_id']: r for r in read_rows(DATASET/'inputs.jsonl')}
    answers = {r['case_id']: r for r in read_rows(DATASET/'expected_answers.jsonl')}
    if len(cases) != 300 or set(cases) != set(answers):
        raise ValueError('Expected exactly the same 300 case IDs.')
    return cases, answers, manifest


@lru_cache(maxsize=1)
def source_portions():
    """Prepare equivalent input units from the RAW source, never the app's loader.

    Otherwise a wrong portion weight in the app could also alter our test input
    and cancel out its own error. Only portion facts are returned, not answers.
    """
    manifest = json.loads((SOURCE/'manifest.json').read_text())
    archive = SOURCE/manifest['archive']
    if digest(archive) != manifest['sha256']:
        raise ValueError('Raw portion source changed.')
    with zipfile.ZipFile(archive) as z:
        records = json.loads(z.read(manifest['member']))['SurveyFoods']
    result = {}
    for food in records:
        for portion in food.get('foodPortions', []):
            label = portion.get('portionDescription', '')
            weight = portion.get('gramWeight')
            if (label and type(weight) in (int, float) and weight > 0
                    and not any(word in label.lower() for word in ('not specified', 'guideline'))):
                result[str(food['fdcId'])] = {'unit': 'portion:survey-'+str(portion['id']), 'grams': weight}
                break
    return result


def execute_case(case, store_path, unit_mode='g'):
    """Real controller and storage, isolated from patients; NO expected-answer argument."""
    from controllers.patient_service import PatientService
    from nutrition.diary import DiaryStore
    service = PatientService(DiaryStore(store_path))
    patient = service.create({'age_years': case['age_years'], 'sex_source_code': case['sex_source_code'],
                              'measured_weight_kg': None, 'requires_special_diet': None})['patient']
    selections = []
    for day in case['days']:
        foods = []
        for row in day['foods']:
            # Reject answer leakage before sending the same fields as the UI.
            if set(row) != {'id', 'fdc_id', 'quantity', 'unit', 'amount_estimated'}:
                raise ValueError('Only food selection and quantity may enter the application.')
            food = service.catalog.get(row['fdc_id'])
            selections.append({'day': day['day'], 'id': row['id'], 'food': food})
            entered = dict(row)
            if unit_mode == 'kg':
                entered.update(quantity=row['quantity']/1000, unit='kg')
            elif unit_mode == 'portion' and row['fdc_id'] in source_portions():
                portion = source_portions()[row['fdc_id']]
                entered.update(quantity=float(Decimal(str(row['quantity']))/Decimal(str(portion['grams']))), unit=portion['unit'])
            elif unit_mode not in ('g', 'portion'):
                raise ValueError('Unknown entry unit mode.')
            foods.append(entered)
        patient = service.save_day({'patient_id': patient['id'], 'revision': patient['revision'],
            'day': day['day'], 'date': patient['days'][day['day']-1]['date'], 'complete': True,
            'operation_id': f"entry-eval-{patient['id']}-{day['day']}", 'foods': foods})['patient']
    # Read the persisted record, not merely the in-memory response.
    patient = service.store.get(patient['id'])
    return {'days': patient['days'], 'summary': service.summary(patient), 'selections': selections,
            'recorded_day_count': len(case['days']), 'unit_mode': unit_mode,
            'missing_second_day': len(case['days']) == 1}


def score_case(case, actual, expected):
    """Independent source answers checked only AFTER app execution; no cached pass flags."""
    checks, survey = [], []
    def check(field, wanted, got):
        numeric = type(wanted) in (int, float)
        ok = (type(got) in (int, float) and math.isfinite(got) and math.isclose(wanted, got, rel_tol=1e-9, abs_tol=1e-8)) if numeric else wanted == got
        checks.append({'field': field, 'expected': wanted, 'actual': got, 'passed': bool(ok)})
    def survey_check(field, wanted, got, allowance):
        ok = type(got) in (int, float) and math.isfinite(got) and abs(got-wanted) <= allowance+1e-8
        survey.append({'field': field, 'survey': wanted, 'calculated': got, 'allowance': allowance,
                       'difference': None if got is None else got-wanted, 'passed': bool(ok)})
    days = {d['day']: d for d in actual.get('days', [])}
    summaries = {d['day']: d for d in actual.get('summary', {}).get('days', [])}
    selected = {(s['day'], s['id']): s['food'] for s in actual.get('selections', [])}
    check('recorded_day_count', len(case['days']), actual.get('recorded_day_count'))
    for day in expected['days']:
        number = day['day']; saved = days.get(number, {})
        rows = {f['id']: f for f in saved.get('foods', [])}
        check(f'day{number}.food_ids', [f['id'] for f in day['foods']], [f['id'] for f in saved.get('foods', [])])
        check(f'day{number}.complete', True, saved.get('complete'))
        for food in day['foods']:
            prefix = f"day{number}.food{food['id']}"
            got = rows.get(food['id'], {}); selection = selected.get((number, food['id']), {})
            for field, name in [('fdc_id', 'food_code'), ('description', 'description'), ('grams', 'grams'), ('source_url', 'source_url')]:
                check(prefix+'.'+name, food[field], got.get(name))
            for key in KEYS:
                check(prefix+'.source.'+key, food['per_100g'][key], selection.get('per_100g', {}).get(key))
                value = got.get('nutrient_contributions', {}).get(key)
                check(prefix+'.'+key, food['nutrients'][key], value)
                survey_check(prefix+'.'+key, food['survey_nutrients'][key], value, SURVEY_HALF_INCREMENT[key])
        for key in KEYS:
            got = summaries.get(number, {}).get('totals', {}).get(key)
            check(f'day{number}.total.{key}', day['totals'][key], got)
            survey_check(f'day{number}.total.{key}', day['survey_daily_totals'][key], got,
                         len(day['foods'])*SURVEY_HALF_INCREMENT[key])
    for day in actual.get('days', []):
        if day['day'] not in {d['day'] for d in expected['days']}:
            check('unrecorded_day.foods', [], day['foods'])
            check('unrecorded_day.complete', False, day['complete'])
    assessment = actual.get('summary', {}).get('assessment', {})
    for key, wanted in expected['means'].items():
        check('mean.'+key, wanted, assessment.get('mean_food_totals', {}).get(key))
    refs = {r['nutrient']: r for r in assessment.get('reference_comparisons', [])}
    check('reference_count', len(expected['references']), len(refs))
    for ref in expected['references']:
        for field in ('reference', 'unit', 'source_url', 'mean_food_intake', 'food_only_shortfall'):
            check('reference.'+ref['nutrient']+'.'+field, ref[field], refs.get(ref['nutrient'], {}).get(field))
    check('clinical_assessment_complete', False, assessment.get('clinical_assessment_complete'))
    for name in ('primary_protein_target', 'energy_target', 'overall_food_plus_supplement_totals'):
        check(name, None, assessment.get(name))
    return {'case_id': case['case_id'], 'calculation_pass': bool(checks) and all(c['passed'] for c in checks),
            'survey_agreement_pass': bool(survey) and all(c['passed'] for c in survey),
            'checks': checks, 'failures': [c for c in checks if not c['passed']],
            'survey_checks': survey, 'survey_differences': [c for c in survey if not c['passed']]}


def run_evaluation(out):
    out = Path(out)
    if out.exists():
        raise FileExistsError('Use a new run folder; previous results are evidence.')
    cases, answers, manifest = load_dataset()
    out.mkdir(parents=True)
    (ROOT/'tmp').mkdir(exist_ok=True)
    results = []; numeric_count = 0
    with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
        for index, (ident, case) in enumerate(cases.items(), 1):
            start = perf_counter(); actuals, scores = {}, {}
            error = None
            try:
                for unit in ('g', 'kg', 'portion'):
                    actual = execute_case(case, Path(folder)/'replay.sqlite', unit)
                    actuals[unit] = actual
                    scores[unit] = score_case(case, actual, answers[ident])
            except Exception as exc:
                error = f'{type(exc).__name__}: {exc}'
            row = {'case_id': ident, 'calculation_pass': len(scores)==3 and all(s['calculation_pass'] for s in scores.values()),
                   'survey_agreement_pass': scores.get('g', {}).get('survey_agreement_pass', False),
                   'error': error, 'latency_ms': (perf_counter()-start)*1000, 'scores': scores}
            # Keep full evidence compressed instead of duplicating large tables.
            with gzip.open(out/'checks.jsonl.gz', 'at', encoding='utf-8') as stream:
                for unit, score in scores.items():
                    numeric_count += len(score['checks'])
                    stream.write(json.dumps({'case_id': ident, 'unit_mode': unit, 'checks': score['checks']}, allow_nan=False)+'\n')
            with gzip.open(out/'predictions.jsonl.gz', 'at', encoding='utf-8') as stream:
                stream.write(json.dumps({'case_id': ident, 'outputs': actuals}, allow_nan=False)+'\n')
            # Lightweight case summaries retain every failure; detailed correct
            # values remain in the compressed evidence for notebook inspection.
            row['scores'] = {unit: {k: v for k, v in score.items() if k not in ('checks', 'survey_checks')}
                             for unit, score in scores.items()}
            for unit in ('kg', 'portion'):
                if unit in row['scores']:
                    row['scores'][unit].pop('survey_differences', None)
            results.append(row)
            with (out/'results.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(row, allow_nan=False)+'\n')
            if index % 25 == 0:
                print(f'FOOD ENTRY {index}/300 | calculation passes {sum(r["calculation_pass"] for r in results)} | survey matches {sum(r["survey_agreement_pass"] for r in results)}', flush=True)
    correct = sum(r['calculation_pass'] for r in results)
    agreed = sum(r['survey_agreement_pass'] for r in results)
    summary = {'version': SCORER_VERSION, 'dataset_sha256': digest(DATASET/'manifest.json'),
        'total': len(cases), 'completed': len(results), 'passed': correct, 'failed': len(cases)-correct,
        'accuracy_percent': correct/len(cases)*100,
        'accuracy_formula': f'({correct} correct / {len(cases)} cases) x 100 = {correct/len(cases)*100:.2f}%',
        'survey_agreement_cases': agreed, 'survey_agreement_percent': agreed/len(cases)*100,
        'recorded_days': manifest['recorded_days'], 'food_entries': manifest['food_entries'],
        'entry_modes': ['original grams', 'same amount expressed in kg', 'same amount expressed as source portions, grams where none exists'],
        'check_count': numeric_count, 'latency_mean_ms': mean(r['latency_ms'] for r in results),
        'latency_p95_ms': sorted(r['latency_ms'] for r in results)[math.ceil(len(results)*.95)-1],
        'latency_scope': 'Three local entry replays per case, including temporary database writes; not AI latency.',
        'model_calls': 0, 'tokens': 0, 'live_patient_writes': 0,
        'scope': 'Food selection ID, entered quantity conversion, saved per-food nutrients, daily sums, averages and selected reference gaps. Not overall AI or clinical accuracy.',
        'not_measured': ['Browser interactions', 'Search ranking for every food', 'LLM response quality', 'Clinical diagnosis', 'Unimplemented supplement and energy assessments'],
        'survey_warning': 'Source agreement is a separate test, not app accuracy. Keep all differences; no source values were replaced to improve the score.',
        'source_hashes': {p: digest(ROOT/p) for p in ['nutrition/food_catalog.py','controllers/patient_service.py',
            'nutrition/diary.py','nutrition/intake_totals.py','nutrition/assessment.py','evals/food_entry_evaluation.py']}}
    write_json(out/'summary.json', summary)
    differences = [{'case_id': r['case_id'], **d} for r in results for d in r['scores'].get('g', {}).get('survey_differences', [])]
    with (out/'survey_differences.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=['case_id','field','survey','calculated','allowance','difference','passed'])
        writer.writeheader();writer.writerows(differences)
    text = ('FOOD SELECTION + AMOUNT CALCULATION\n'+summary['accuracy_formula']+'\n'
            +f'Survey source agreement: {agreed}/{len(cases)} cases.\n'
            +summary['scope']+'\n'+summary['survey_warning']+'\n')
    (out/'report.txt').write_text(text, encoding='utf-8')
    bars = ''.join(f'<p>{html.escape(label)}: {value:.2f}%</p><div style="background:#e4eded"><div style="background:{color};height:18px;width:{value}%"></div></div>'
                   for label, value, color in [('App calculation against food reference', summary['accuracy_percent'], '#087e83'),
                                               ('Agreement with survey values', summary['survey_agreement_percent'], '#b06419')])
    (out/'chart.html').write_text('<div style="max-width:650px;font-family:Segoe UI;padding:18px;border:1px solid #cbd">'+bars+
        '<p>Different questions, not before/after scores. Previous runs did not measure this entry step.</p></div>', encoding='utf-8')
    print(text, flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--out')
    args = parser.parse_args()
    if args.prepare:
        prepare_dataset()
        print('Prepared the input-only replay and separate source answers for all 300 existing cases.')
    if args.out:
        if not args.out.replace('_','').isalnum():
            raise ValueError('Use letters, digits and underscores for the run name.')
        report = run_evaluation(ROOT/'data/evaluations'/args.out)
        if report['failed']:
            raise SystemExit(1)
