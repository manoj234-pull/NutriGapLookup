"""Independent arithmetic verification against pinned source facts, not an LLM grade.

Does not call assess_diary, calculate_totals, derive_comparisons or protein_targets.
Agreement checks implementation consistency, not food identity or clinical adequacy.
"""
import hashlib
import json
import math
from decimal import Decimal
from pathlib import Path
from nutrition.food_catalog import FoodCatalog

ROOT = Path(__file__).resolve().parents[1]
KEYS = ('KCAL', 'PROT', 'CARB', 'TFAT', 'IRON', 'FDFE', 'VB12')
VERSION = 'diary-source-arithmetic-v1'


def read_reference(name):
    return json.loads((ROOT / 'data/references' / name).read_text(encoding='utf-8'))


def calculation_version():
    paths = ['nutrition/food_catalog.py', 'nutrition/diary.py', 'nutrition/intake_totals.py',
             'nutrition/assessment.py', 'nutrition/protein_targets.py', 'nutrition/derived_comparisons.py',
             'evals/diary_evidence.py', 'data/references/target_candidates.json',
             'data/references/protein_rules.json', 'data/references/macro_calculation_rules.json',
             'data/sources/usda_foundation_2026_10/json_manifest.json',
             'data/sources/usda_sr_legacy_2018/manifest.json',
             'data/sources/usda_fndds_2017_2018/manifest.json']
    return hashlib.sha256(b''.join((ROOT / p).read_bytes() for p in paths)).hexdigest()


def verify_diary(patient, summary):
    checks = []

    def check(path, expected, actual):
        equal = (math.isclose(expected, actual, rel_tol=1e-9, abs_tol=1e-8)
                 if type(expected) in (int, float) and type(actual) in (int, float)
                 else type(expected) is type(actual) and expected == actual)
        checks.append({'field': path, 'passed': equal, 'expected': expected, 'actual': actual})

    def total(values):
        return None if not values or any(v is None for v in values) else float(sum(map(lambda v: Decimal(str(v)), values)))

    def average(values):
        return None if not values else float(sum(Decimal(str(v)) for v in values) / len(values))

    catalog = FoodCatalog(); evidence = []; days = []
    check('day_count', len(patient['days']), len(summary.get('days', [])))
    for position, day in enumerate(patient['days']):
        calculated = []
        for food in day['foods']:
            source = catalog.get(food['food_code']); grams = food['grams']
            prefix = f"day_{day['day']}.food_{food['id']}"
            check(prefix + '.source_url', source['source_url'], food.get('source_url'))
            check(prefix + '.description', source['description'], food.get('description'))
            if 'entered_amount' in food:
                entry = food['entered_amount']
                try:
                    # Read source portion facts directly, separately from resolve_amount.
                    if entry['unit'] in ('g', 'kg'):
                        factor = 1 if entry['unit'] == 'g' else 1000
                    else:
                        p = next(p for p in source['portions'] if 'portion:' + p['id'] == entry['unit'])
                        factor = p['grams'] / p['amount']
                    check(prefix + '.portion_grams', None if entry['quantity'] is None else entry['quantity'] * factor, grams)
                except (KeyError, StopIteration):
                    check(prefix + '.source_portion', True, False)
            values = {k: None if grams is None or source['per_100g'][k] is None else
                      float(Decimal(str(grams)) * Decimal(str(source['per_100g'][k])) / 100) for k in KEYS}
            for k in KEYS:
                check(prefix + '.' + k, values[k], food.get('nutrient_contributions', {}).get(k))
            calculated.append(values)
            evidence.append({'day': day['day'], 'date': day['date'], 'entry_id': food['id'],
                             'food': source['description'], 'fdc_id': source['fdc_id'], 'grams': grams,
                             'entered_amount': food.get('entered_amount'), 'estimated': food.get('amount_estimated', False),
                             'source_url': source['source_url'], 'source_type': source['source_type'],
                             'source_release': source['source_release'], 'per_100g': source['per_100g'],
                             'contributions': values})
        values = {k: total([r[k] for r in calculated]) for k in KEYS}
        actual = summary.get('days', [])[position] if position < len(summary.get('days', [])) else {}
        for k in KEYS:
            check(f"day_{day['day']}.total.{k}", values[k], actual.get('totals', {}).get(k))
        check(f"day_{day['day']}.date", day['date'], actual.get('date'))
        days.append({'complete': bool(day['complete'] and day['foods']), 'totals': values})

    result = summary.get('assessment', {}); means = {}; coverage = {}
    for k in KEYS:
        values = [d['totals'][k] for d in days if d['complete'] and d['totals'][k] is not None]
        means[k] = average(values); coverage[k] = len(values)
        check('mean.' + k, means[k], result.get('mean_food_totals', {}).get(k))
        check('coverage.' + k, coverage[k], result.get('nutrient_day_coverage', {}).get(k))
    age = patient['age_years']; sex = {1: 'male', 2: 'female'}[patient['sex_source_code']]
    refs = [r for r in read_reference('target_candidates.json')['candidates']
            if r['clinical_review'] == 'approved_reference_selection_in_chat'
            and r['age_min_years'] <= age < r['age_max_years'] + 1 and (not r.get('sex') or r['sex'] == sex)]
    keys = {'vitamin_b12': 'VB12', 'folate': 'FDFE', 'iron': 'IRON'}
    expected_refs = [r for r in refs if r['nutrient'] in keys]
    actual_refs = result.get('reference_comparisons', [])
    check('reference_nutrients', sorted(keys[r['nutrient']] for r in expected_refs), sorted(r.get('nutrient', '') for r in actual_refs))
    for ref in expected_refs:
        key = keys[ref['nutrient']]; row = next((r for r in actual_refs if r.get('nutrient') == key), {})
        for name, value in {'reference': ref['value'], 'unit': ref['unit'], 'source_url': ref['source_url'],
                            'mean_food_intake': means[key], 'days_in_average': coverage[key],
                            'food_only_shortfall': None if means[key] is None else max(0., ref['value'] - means[key])}.items():
            check('reference.' + key + '.' + name, value, row.get(name))

    rules = read_reference('protein_rules.json')
    rule = next(r for r in rules['rows'] if r['age_min'] <= age < r['age_max_exclusive'] and (r['sex'] is None or r['sex'] == sex))
    weight = patient.get('measured_weight_kg'); factor = rule['factor_g_per_kg_per_day']
    check('protein.measured_target', None if weight is None else weight * factor, result.get('primary_protein_target'))
    benchmark = result.get('guideline_reference_protein_comparison') or {}
    for name, value in {'reference_weight_kg': rule['reference_weight_kg'], 'factor_g_per_kg_per_day': factor,
                        'reference_weight_target_g_per_day': rule['reference_weight_kg'] * factor,
                        'source_url': rules['weight_source'], 'factor_source_url': rules['factor_source']}.items():
        check('protein.benchmark.' + name, value, benchmark.get(name))
    macro_config = read_reference('macro_calculation_rules.json')
    macro_days = [d for d in days if d['complete'] and all(d['totals'][k] is not None for k in KEYS[:4])]
    macro_means = {k: average([d['totals'][k] for d in macro_days]) for k in KEYS[:4]}
    macro = result.get('macro_balance', {})
    check('macro.days_used', len(macro_days), macro.get('days_in_average'))
    check('macro.row_count', 3, len(macro.get('mean', [])))
    for key, nutrient in [('CARB', 'carbohydrate'), ('PROT', 'protein'), ('TFAT', 'fat')]:
        ref = next(r for r in refs if r['nutrient'] == nutrient and r['reference_type'] == 'AMDR')
        row = next((r for r in macro.get('mean', []) if r['nutrient'] == key), {})
        share = None if not macro_means['KCAL'] or macro_means[key] is None else macro_means[key] * macro_config['kcal_per_gram'][key] / macro_means['KCAL'] * 100
        status = 'not_calculable' if share is None else 'below_range' if share < ref['lower'] else 'above_range' if share > ref['upper'] else 'within_range'
        for name, value in {'percent_recorded_energy': share, 'reference_low': ref['lower'], 'reference_high': ref['upper'],
                            'source_url': ref['source_url'], 'status': status}.items():
            check('macro.' + key + '.' + name, value, row.get(name))
    failures = [c for c in checks if not c['passed']]
    return {'version': VERSION, 'calculation_version': calculation_version(), 'passed': not failures,
            'checks_passed': len(checks) - len(failures), 'checks_total': len(checks), 'failures': failures,
            'foods': evidence, 'references': expected_refs, 'protein_rule': {**rule, 'factor_source': rules['factor_source'],
                'weight_source': rules['weight_source']}, 'macro_rules': macro_config,
            'scope': 'Independent arithmetic and source-reference consistency checks; not validation of the reported foods, source measurements, or individual clinical suitability.'}
