"""Additional source-backed arithmetic using already-selected study rules."""
from decimal import Decimal
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def derive_comparisons(age, sex_code, means, daily):
    config = json.loads((ROOT/'data/references/macro_calculation_rules.json').read_text())
    references = json.loads((ROOT/'data/references/target_candidates.json').read_text())['candidates']
    selected = {r['nutrient']: r for r in references if r['reference_type'] == 'AMDR'
                and r['clinical_review'] == 'approved_reference_selection_in_chat'
                and r['age_min_years'] <= age < r['age_max_years'] + 1}

    def percentages(totals):
        output = []
        for nutrient, key in [('carbohydrate', 'CARB'), ('protein', 'PROT'), ('fat', 'TFAT')]:
            rule = selected.get(nutrient)
            if rule is None:
                continue
            kcal = totals.get('KCAL'); grams = totals.get(key)
            value = float(Decimal(str(grams))*config['kcal_per_gram'][key]/Decimal(str(kcal))*100) if grams is not None and kcal is not None and kcal > 0 else None
            status = 'not_calculable' if value is None else 'below_range' if value < rule['lower'] else 'above_range' if value > rule['upper'] else 'within_range'
            output.append({'nutrient': key, 'percent_recorded_energy': value,
                           'reference_low': rule['lower'], 'reference_high': rule['upper'],
                           'unit': 'percent of recorded food energy', 'status': status,
                           'target_id': rule['candidate_id'], 'source_url': rule['source_url'],
                           'applicability': 'Conditional recorded-food comparison; not a conclusion about nutritional adequacy.'})
        return output

    protein_rules = json.loads((ROOT/'data/references/protein_rules.json').read_text())
    sex = {1: 'male', 2: 'female'}.get(sex_code)
    rows = [r for r in protein_rules['rows'] if r['age_min'] <= age < r['age_max_exclusive']
            and (r['sex'] is None or r['sex'] == sex)]
    benchmark = None
    if len(rows) == 1:
        rule = rows[0]
        reference = float(Decimal(str(rule['reference_weight_kg']))*Decimal(str(rule['factor_g_per_kg_per_day'])))
        value = means.get('PROT')
        benchmark = {'rule_id': rule['id'], 'reference_weight_kg': rule['reference_weight_kg'],
                     'factor_g_per_kg_per_day': rule['factor_g_per_kg_per_day'],
                     'reference_weight_target_g_per_day': reference,
                     'recorded_mean_protein_g_per_day': value,
                     'food_only_shortfall': float(max(Decimal(0), Decimal(str(reference))-Decimal(str(value)))) if value is not None else None,
                     'primary_measured_weight_target': None,
                     'unit': 'g/day', 'source_url': protein_rules['weight_source'],
                     'factor_source_url': protein_rules['factor_source'],
                     'applicability': 'Separate guideline-weight benchmark, not the child\'s measured-weight requirement. No missing weight is substituted.'}
    return {'macro_balance': {'mean': percentages(means),
                             'daily': [{'case_id': d['case_id'], 'included_in_average': d['included_in_average'],
                                        'comparisons': percentages(d['totals'])} for d in daily],
                             'method': config['formula'], 'conversion_source': config['conversion_source'],
                             'limitation': config['limitations']},
            'guideline_reference_protein_comparison': benchmark}
