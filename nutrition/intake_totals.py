"""Add cycle-matched NHANES nutrient contributions, not per-100-g composition."""
from decimal import Decimal
from math import isfinite

UNITS = {'KCAL': 'kcal', 'PROT': 'g', 'CARB': 'g', 'TFAT': 'g',
         'IRON': 'mg', 'FDFE': 'mcg DFE', 'VB12': 'mcg'}


def valid_amount(value):
    return (type(value) in (int, float) and isfinite(value) and value >= 0)


def calculate_totals(intake):
    """No expected answers or clinical targets are accepted by this interface."""
    foods = intake.get('foods')
    if not isinstance(foods, list) or not foods:
        raise ValueError('A nonempty list of observed food rows is required.')
    if intake.get('observed_hours') != 24:
        raise ValueError('This adapter supports recorded 24-hour recalls only.')
    lines = [f.get('line') for f in foods]
    if any(type(x) is not int for x in lines) or len(set(lines)) != len(lines):
        raise ValueError('Food line IDs must be present and unique.')
    totals, missing = {}, {}
    for nutrient in UNITS:
        amounts = [f.get('nutrient_contributions', {}).get(nutrient) for f in foods]
        missing[nutrient] = [f['line'] for f, value in zip(foods, amounts) if not valid_amount(value)]
        totals[nutrient] = (None if missing[nutrient] else
                            float(sum((Decimal(str(v)) for v in amounts), Decimal(0))))
    return {'status': 'needs_input' if any(missing.values()) else 'ok',
            'totals': totals, 'units': dict(UNITS), 'food_count': len(foods),
            'observed_hours': 24, 'unknown_food_lines': missing}
