"""Manual entry regression checks; isolated stores and real source composition."""
import json
import tempfile
import unittest
from pathlib import Path
from controllers.patient_service import PatientService
from nutrition.diary import DiaryStore

ROOT=Path(__file__).resolve().parents[1]

class PatientEditorTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'tmp').mkdir(exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'tmp')
        self.service=PatientService(DiaryStore(Path(self.tmp.name)/'diaries.sqlite'))
        source=json.loads((ROOT/'data/golden/nhanes_300_v1/inputs.jsonl').read_text().splitlines()[0])['input']
        self.patient=self.service.create({'age_years':source['age_years'],'sex_source_code':int(source['sex_source_code']),'measured_weight_kg':None,'requires_special_diet':None})['patient']
    def tearDown(self):self.tmp.cleanup()
    def test_display_name_preserves_patient_separation_and_existing_diary(self):
        fields={k:self.patient[k] for k in ('age_years','sex_source_code','measured_weight_kg','requires_special_diet')}
        named=self.service.create({**fields,'patient_name':'UI test label'})['patient']
        updated=self.service.profile({**fields,'patient_name':'UI test label',
            'patient_id':self.patient['id'],'revision':0,'operation_id':'name-update-000001'})['patient']
        self.assertNotEqual(named['id'],updated['id'])
        self.assertEqual(updated['days'],self.patient['days'])
        self.assertEqual(self.service.store.get(updated['id'])['patient_name'],'UI test label')
        self.assertTrue(all(p['patient_name']=='UI test label' for p in self.service.store.list()))

    def test_reject_invalid_display_name(self):
        fields={k:self.patient[k] for k in ('age_years','sex_source_code','measured_weight_kg','requires_special_diet')}
        for name in (123,'x'*121,'bad\nname'):
            with self.assertRaises(ValueError):self.service.create({**fields,'patient_name':name})
    def request(self,**extra):
        food=self.service.catalog.search('milk')[0]
        return {'patient_id':self.patient['id'],'revision':self.patient['revision'],'day':1,'date':self.patient['days'][0]['date'],
                'complete':True,'operation_id':'editor-test-000001','foods':[{'id':'a1234567','fdc_id':food['fdc_id'],'grams':100,'amount_estimated':False}],**extra}
    def test_submit_and_update_only_selected_day(self):
        p=self.service.save_day(self.request())['patient']
        self.assertTrue(p['days'][0]['complete']);self.assertEqual(p['days'][1]['foods'],[])
        self.patient=p
        p=self.service.save_day(self.request(operation_id='editor-test-000002',foods=[] ,complete=False))['patient']
        self.assertFalse(p['days'][0]['complete']);self.assertEqual(p['days'][0]['foods'],[])
    def test_duplicate_and_stale_save(self):
        request=self.request();a=self.service.save_day(request)['patient'];b=self.service.save_day(request)['patient']
        self.assertEqual(a,b)
        with self.assertRaises(ValueError):self.service.save_day({**request,'operation_id':'different-operation'})
    def test_missing_amount_and_invalid_source(self):
        req=self.request();req['foods'][0]['grams']=None
        p=self.service.save_day(req)['patient'];self.assertIsNone(p['days'][0]['foods'][0]['nutrient_contributions']['PROT'])
        self.assertIsNone(self.service.summary(p)['assessment']['mean_food_totals']['PROT'])
        self.patient=p;req=self.request(operation_id='new-invalid-operation');req['foods'][0]['fdc_id']='not-a-source-id'
        with self.assertRaises(ValueError):self.service.save_day(req)
    def test_numeric_fields_are_server_calculated(self):
        req=self.request();req['foods'][0]['nutrient_contributions']={'KCAL':123456}
        with self.assertRaises(ValueError):self.service.save_day(req)
    def test_patient_separation_and_compare_gate(self):
        other=self.service.create({k:self.patient[k] for k in ('age_years','sex_source_code','measured_weight_kg','requires_special_diet')})['patient']
        self.service.save_day(self.request())
        self.assertEqual(self.service.store.get(other['id'])['days'][0]['foods'],[])
        with self.assertRaises(ValueError):self.service.compare({'patient_id':other['id'],'revision':0})

    def test_add_many_days_preserves_records_and_rejects_invalid_dates(self):
        from datetime import date, timedelta
        original=self.patient['days']
        for offset in range(2,36):
            request={'patient_id':self.patient['id'],'revision':self.patient['revision'],
                     'date':(date.today()-timedelta(days=offset)).isoformat(),
                     'operation_id':f'add-day-test-{offset:05}'}
            self.patient=self.service.add_day(request)['patient']
        self.assertEqual(len(self.patient['days']),36)
        self.assertEqual(self.patient['days'][:2],original)
        self.assertEqual(self.service.add_day(request)['patient'],self.patient)
        for day_date in (original[0]['date'],(date.today()+timedelta(days=1)).isoformat()):
            with self.assertRaises(ValueError):
                self.service.add_day({**request,'revision':self.patient['revision'],
                    'date':day_date,'operation_id':'invalid-add-day-0001'})
        with self.assertRaisesRegex(ValueError,'changed'):
            self.service.add_day({**request,'date':'2000-01-01','operation_id':'stale-add-day-00001'})

    def test_any_number_of_submitted_days_and_drafts_excluded(self):
        from datetime import date, timedelta
        from unittest.mock import Mock
        for offset in range(2,35):
            self.patient=self.service.add_day({'patient_id':self.patient['id'],
                'revision':self.patient['revision'],'date':(date.today()-timedelta(days=offset)).isoformat(),
                'operation_id':f'add-mean-day-{offset:05}'})['patient']
        # Reuse the existing real-source food test entry; this is a software fixture, not new gold.
        for index in range(35):
            req=self.request(day=index+1,date=self.patient['days'][index]['date'],
                operation_id=f'save-mean-day-{index:05}',complete=index!=34)
            req['foods'][0]['grams']=200 if index==34 else 100
            self.patient=self.service.save_day(req)['patient']
        summary=self.service.summary(self.patient)
        expected=self.patient['days'][0]['foods'][0]['nutrient_contributions']['PROT']
        self.assertAlmostEqual(summary['assessment']['mean_food_totals']['PROT'],expected)
        self.assertEqual(summary['assessment']['confirmed_complete_days'],34)
        self.service.agent.run=Mock(return_value={'summary':summary,'metrics':{'model_calls':0}})
        result=self.service.compare({'patient_id':self.patient['id'],'revision':self.patient['revision']})
        self.assertTrue(result['verification']['passed'])
        self.assertEqual(len(result['summary']['days']),35)

    def test_compare_uses_saved_days_and_rejects_special_diet(self):
        from unittest.mock import Mock
        self.patient=self.service.save_day(self.request())['patient']
        self.patient=self.service.save_day(self.request(day=2,date=self.patient['days'][1]['date'],operation_id='editor-test-000002'))['patient']
        self.service.agent.run=Mock(return_value={'summary':self.service.summary(self.patient),'metrics':{'model_calls':0}})
        result=self.service.compare({'patient_id':self.patient['id'],'revision':self.patient['revision']})
        self.assertEqual(result['analyzed_revision'],2)
        self.service.agent.run.assert_called_once_with(self.patient)
        self.patient['requires_special_diet']=True
        self.patient=self.service.store.save(self.patient,2,'special-diet-update')
        with self.assertRaisesRegex(ValueError,'outside'):
            self.service.compare({'patient_id':self.patient['id'],'revision':3})
        self.assertEqual(self.service.agent.run.call_count,1)

    def test_clarification_report_is_saved_without_arithmetic_pass_claim(self):
        from unittest.mock import Mock
        from nutrition.diary_review import evidence_for_report, report_from_evidence
        self.patient=self.service.save_day(self.request())['patient']
        self.patient=self.service.save_day(self.request(day=2,date=self.patient['days'][1]['date'],operation_id='editor-test-000002'))['patient']
        # Redact quantities in the stored test record; no invented patient data.
        for day in self.patient['days']:
            for food in day['foods']:
                food['grams']=None
                food['nutrient_contributions']=dict.fromkeys(food['nutrient_contributions'])
                food['entered_amount']['quantity']=None
        self.patient=self.service.store.save(self.patient,2,'redact-amounts-test')
        e=evidence_for_report(self.patient)
        report=report_from_evidence({'finding_ids':[r['id'] for r in e['findings']], 'follow_up_ids':[r['id'] for r in e['follow_ups']]},e)
        self.service.agent.run=Mock(return_value={'summary':None,'route':'clarify_intake','agent_report':report,'workflow_version':'manual-diary-agent-v2','metrics':{}})
        result=self.service.compare({'patient_id':self.patient['id'],'revision':self.patient['revision']})
        self.assertEqual(result['verification']['scope'],'clarification_only')
        self.assertEqual(result['verification']['checks_total'],0)
        self.assertEqual(result['agent_report'],report)
    def test_edit_remove_and_date_validation(self):
        self.patient=self.service.save_day(self.request())['patient']
        req=self.request(operation_id='editor-test-000002');req['foods'][0]['grams']=50
        self.patient=self.service.save_day(req)['patient']
        self.assertEqual(len(self.patient['days'][0]['foods']),1)
        self.assertEqual(self.patient['days'][0]['foods'][0]['grams'],50)
        req=self.request(operation_id='editor-test-000003',date=self.patient['days'][1]['date'])
        with self.assertRaisesRegex(ValueError,'already'):self.service.save_day(req)
        req=self.request(operation_id='editor-test-000004',foods=[])
        with self.assertRaisesRegex(ValueError,'Empty'):self.service.save_day(req)
    def test_profile_validation_and_stale_revision(self):
        fields={k:self.patient[k] for k in ('age_years','sex_source_code','measured_weight_kg','requires_special_diet')}
        req={**fields,'patient_id':self.patient['id'],'revision':0,'operation_id':'profile-update-one'}
        with self.assertRaises(ValueError):self.service.profile({**req,'age_years':-1})
        self.service.save_day(self.request())
        with self.assertRaisesRegex(ValueError,'changed'):self.service.profile(req)
