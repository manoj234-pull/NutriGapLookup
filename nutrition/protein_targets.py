"""Deterministic tool logic for the clinician-selected dual weight comparison."""
from decimal import Decimal
import json
from math import isfinite
from pathlib import Path

RULES = Path(__file__).resolve().parents[1]/'data/references/protein_rules.json'


def _number(value):
    return type(value) in (int,float) and isfinite(value)


def protein_targets(age_years, current_measured_weight_kg, sex=None):
    """Calculate two protein reference amounts; do not judge clinical eligibility."""
    rules=json.loads(RULES.read_text(encoding='utf-8'))
    base={'data':None,'missing_fields':[], 'source_ids':[rules['source_id']],
          'data_version':rules['version']}
    if not _number(age_years):
        return {**base,'status':'needs_input','missing_fields':['age_years']}
    rows=[r for r in rules['rows'] if r['age_min']<=age_years<r['age_max_exclusive']]
    if not rows:return {**base,'status':'unsupported','error_code':'age_outside_reference_scope'}
    if not _number(current_measured_weight_kg) or current_measured_weight_kg<=0:
        return {**base,'status':'needs_input','missing_fields':['current_measured_weight_kg']}
    selected=[r for r in rows if r['sex'] is None or r['sex']==sex]
    if len(selected)!=1:
        return {**base,'status':'needs_input','missing_fields':['sex_for_reference_table']}
    row=selected[0];factor=Decimal(str(row['factor_g_per_kg_per_day']))
    measured=factor*Decimal(str(current_measured_weight_kg))
    reference=factor*Decimal(str(row['reference_weight_kg']))
    return {**base,'status':'ok','data':{
        'rule_id':row['id'],'factor_g_per_kg_per_day':float(factor),
        'current_measured_weight_kg':current_measured_weight_kg,
        'guideline_reference_weight_kg':row['reference_weight_kg'],
        'measured_weight_target_g_per_day':float(measured),
        'reference_weight_target_g_per_day':float(reference),
        'primary_basis':'current measured weight',
        'comparison_basis':'guideline reference weight',
        'factor_source':rules['factor_source'],'weight_source':rules['weight_source'],
        'scope':'Arithmetic reference comparison only; caller must establish clinical eligibility.'}}
