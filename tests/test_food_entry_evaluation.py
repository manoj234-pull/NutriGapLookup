"""Check the omitted food-ID/amount path using actual NHANES observations.

No new patient histories or clinical labels. Fault injection checks the evaluator,
not a new golden case; the immutable source and answers remain untouched.
"""
import copy
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class FoodEntryEvaluationTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'tmp').mkdir(exist_ok=True)

    def evaluator(self):
        self.assertIsNotNone(importlib.util.find_spec('evals.food_entry_evaluation'),
                             'Missing evaluation from selected food ID and entered quantity')
        from evals import food_entry_evaluation
        return food_entry_evaluation

    def test_master_replay_starts_with_food_and_amount_only(self):
        ev = self.evaluator()
        cases, expected, manifest = ev.load_dataset()
        self.assertEqual(len(cases), 300)
        self.assertEqual(set(cases), set(expected))
        self.assertEqual(manifest['source_participants'], 300)
        self.assertEqual(sum(len(d['foods']) for c in cases.values() for d in c['days']), 7157)
        for case in cases.values():
            for day in case['days']:
                for row in day['foods']:
                    self.assertEqual(set(row), {'id', 'fdc_id', 'quantity', 'unit', 'amount_estimated'})

    def test_actual_milk_entry_is_recalculated_before_day_is_added(self):
        ev = self.evaluator()
        cases, gold, _ = ev.load_dataset()
        case = cases['MASTER-NHANES-J-100564']
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
            actual = ev.execute_case(case, Path(folder)/'diary.sqlite')
        scored = ev.score_case(case, actual, gold[case['case_id']])
        self.assertTrue(scored['calculation_pass'], scored['failures'][:5])
        milk = next(f for f in actual['days'][0]['foods'] if f['id'] == '0000000b')
        self.assertEqual(milk['grams'], 152.5)
        # Independent published FNDDS values: 60 kcal and 3.28 g protein / 100 g.
        self.assertAlmostEqual(milk['nutrient_contributions']['KCAL'], 91.5)
        self.assertAlmostEqual(milk['nutrient_contributions']['PROT'], 5.002)

    def test_scorer_catches_wrong_quantity_conversion_and_bad_sum(self):
        ev = self.evaluator()
        cases, gold, _ = ev.load_dataset()
        case = cases['MASTER-NHANES-J-100564']
        from nutrition.food_catalog import FoodCatalog
        original = FoodCatalog.contribution
        def broken_amount(catalog, food_id, grams):
            # Simulate the exact concern: always use 100 g, regardless of entry.
            return original(catalog, food_id, 100)
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
            with patch.object(FoodCatalog, 'contribution', broken_amount):
                actual = ev.execute_case(case, Path(folder)/'broken.sqlite')
        self.assertFalse(ev.score_case(case, actual, gold[case['case_id']])['calculation_pass'])
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
            actual = ev.execute_case(case, Path(folder)/'correct.sqlite')
        bad = copy.deepcopy(actual)
        bad['summary']['days'][0]['totals']['KCAL'] += 10
        self.assertFalse(ev.score_case(case, bad, gold[case['case_id']])['calculation_pass'])

    def test_wrong_food_or_missing_output_cannot_pass(self):
        ev = self.evaluator()
        cases, gold, _ = ev.load_dataset()
        case = cases['MASTER-NHANES-J-100564']
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
            actual = ev.execute_case(case, Path(folder)/'diary.sqlite')
        bad = copy.deepcopy(actual)
        bad['days'][0]['foods'][0]['food_code'] = '746782'
        self.assertFalse(ev.score_case(case, bad, gold[case['case_id']])['calculation_pass'])
        self.assertFalse(ev.score_case(case, {}, gold[case['case_id']])['calculation_pass'])

    def test_survey_disagreement_is_not_silently_accepted_as_accuracy(self):
        ev = self.evaluator()
        cases, gold, _ = ev.load_dataset()
        case = cases['MASTER-NHANES-J-98943']
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
            actual = ev.execute_case(case, Path(folder)/'diary.sqlite')
        result = ev.score_case(case, actual, gold[case['case_id']])
        self.assertTrue(result['calculation_pass'])
        self.assertFalse(result['survey_agreement_pass'])
        self.assertGreater(len(result['survey_differences']), 0)

    def test_bad_catalog_portion_weight_cannot_change_test_input_to_match(self):
        ev = self.evaluator()
        cases, gold, _ = ev.load_dataset()
        case = cases['MASTER-NHANES-J-100564']
        from nutrition.food_catalog import FoodCatalog
        original = FoodCatalog.get
        def bad_portion(catalog, food_id):
            food = copy.deepcopy(original(catalog, food_id))
            for portion in food['portions']:
                portion['grams'] *= 2
            return food
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp') as folder:
            with patch.object(FoodCatalog, 'get', bad_portion):
                actual = ev.execute_case(case, Path(folder)/'diary.sqlite', 'portion')
        self.assertFalse(ev.score_case(case, actual, gold[case['case_id']])['calculation_pass'])


if __name__ == '__main__':
    unittest.main()
