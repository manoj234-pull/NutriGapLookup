"""Explicit manual patient/day operations; nutrient values never come from the UI."""
import copy
import re
from datetime import date
from agents.diary_assessment import DiaryAssessmentAgent, VERSION as DIARY_WORKFLOW_VERSION
from nutrition.diary import DiaryStore,assess_diary
from nutrition.food_catalog import FoodCatalog
from nutrition.intake_totals import UNITS
from evals.diary_evidence import verify_diary,calculation_version
from nutrition.diary_review import evidence_for_report, report_from_evidence, inspect_diary

PROFILE={'age_years','sex_source_code','measured_weight_kg','requires_special_diet'}

class PatientService:
    def __init__(self,store=None):
        self.store=store or DiaryStore();self.catalog=FoodCatalog();self.agent=DiaryAssessmentAgent()
    def create(self,payload):
        if not isinstance(payload,dict) or set(payload) not in (PROFILE,PROFILE|{'patient_name'}):raise ValueError('Complete the patient profile fields.')
        return {'patient':self.store.create(payload['age_years'],payload['sex_source_code'],payload['measured_weight_kg'],payload['requires_special_diet'],payload.get('patient_name',''))}
    def summary(self,patient):return assess_diary(patient)
    def profile(self,payload):
        required=PROFILE|{'patient_id','revision','operation_id'}
        if not isinstance(payload,dict) or set(payload) not in (required,required|{'patient_name'}):raise ValueError('Invalid profile update.')
        patient=self.store.get(payload['patient_id']);patient.update({k:payload[k] for k in PROFILE})
        if 'patient_name' in payload:patient['patient_name']=payload['patient_name']
        return {'patient':self.store.save(patient,payload['revision'],payload['operation_id'])}
    def save_day(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'patient_id','revision','day','date','complete','operation_id','foods'}:raise ValueError('Invalid day submission.')
        if type(payload['day']) is not int or payload['day']<1 or type(payload['revision']) is not int or type(payload['complete']) is not bool:
            raise ValueError('Choose a saved diary day and reload the current patient revision.')
        if not re.fullmatch(r'[A-Za-z0-9-]{12,64}',str(payload['operation_id'])):raise ValueError('Invalid save request ID.')
        patient=self.store.get(payload['patient_id']);draft=copy.deepcopy(patient);index=payload['day']-1
        if index>=len(patient['days']):raise ValueError('Add this diary day before saving foods.')
        try:day_date=date.fromisoformat(payload['date'])
        except (ValueError,TypeError):raise ValueError('Choose a valid date.') from None
        if day_date>date.today():raise ValueError('A recorded food diary cannot have a future date.')
        if any(i!=index and d['date']==day_date.isoformat() for i,d in enumerate(patient['days'])):
            raise ValueError('This date already has a diary day. Edit that day instead.')
        rows=payload['foods']
        if not isinstance(rows,list) or len(rows)>100:raise ValueError('Use no more than 100 food entries per day.')
        if payload['complete'] and not rows:raise ValueError('Add the recorded foods before submitting the day. Empty days may be saved as drafts.')
        foods=[];seen=set()
        for row in rows:
            old_fields={'id','fdc_id','grams','amount_estimated'}
            new_fields={'id','fdc_id','quantity','unit','amount_estimated'}
            if not isinstance(row,dict) or set(row) not in (old_fields,new_fields):raise ValueError('Food rows must contain only source ID, amount and estimate fields.')
            ident=row['id']
            if not isinstance(ident,str) or not re.fullmatch(r'[a-f0-9]{8,32}',ident) or ident in seen:raise ValueError('Each food entry needs its own valid ID.')
            seen.add(ident)
            if type(row['amount_estimated']) is not bool:raise ValueError('Confirm whether each amount is an estimate.')
            grams,entered=self.catalog.resolve_amount(row['fdc_id'],row.get('quantity') if 'unit' in row else row['grams'],row.get('unit','g'))
            if grams is None:
                source=self.catalog.get(row['fdc_id'])
                food={'food_code':source['fdc_id'],'description':source['description'],'grams':None,'source_url':source['source_url'],
                      'nutrient_contributions':dict.fromkeys(UNITS),'composition_basis':f"USDA {source['source_type']} ({source['source_release']}); amount unknown"}
            else:food=self.catalog.contribution(row['fdc_id'],grams)
            food.update(id=ident,amount_estimated=row['amount_estimated'],entered_amount=entered);foods.append(food)
        draft['days'][index]={'day':index+1,'date':day_date.isoformat(),'complete':payload['complete'],'foods':foods}
        return {'patient':self.store.save(draft,payload['revision'],payload['operation_id'])}
    def add_day(self,payload):
        """Append one dated draft without replacing or hiding existing days."""
        if not isinstance(payload,dict) or set(payload)!={'patient_id','revision','operation_id','date'}:
            raise ValueError('Choose the date for the new diary day.')
        if type(payload['revision']) is not int or not re.fullmatch(r'[A-Za-z0-9-]{12,64}',str(payload['operation_id'])):
            raise ValueError('Invalid day request. Reload the patient and try again.')
        p=self.store.get(payload['patient_id'])
        with self.store.connect() as c:
            prior=c.execute('SELECT patient FROM edits WHERE operation=?',(payload['operation_id'],)).fetchone()
        if prior:
            return {'patient':self.store.save(p,payload['revision'],payload['operation_id'])}
        if p['revision']!=payload['revision']:raise ValueError('This diary changed. Reload it and review the edit again.')
        try:day_date=date.fromisoformat(payload['date'])
        except (ValueError,TypeError):raise ValueError('Choose a valid date.') from None
        if day_date>date.today():raise ValueError('A recorded food diary cannot have a future date.')
        if any(d['date']==day_date.isoformat() for d in p['days']):
            raise ValueError('This date already has a diary day. Edit that day instead.')
        p['days'].append({'day':len(p['days'])+1,'date':day_date.isoformat(),'complete':False,'foods':[]})
        return {'patient':self.store.save(p,payload['revision'],payload['operation_id'])}
    def compare(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'patient_id','revision'}:raise ValueError('Select a saved patient revision.')
        p=self.store.get(payload['patient_id'])
        if p['revision']!=payload['revision']:raise ValueError('The diary changed. Reload the patient before comparing.')
        if not any(d['complete'] and d['foods'] for d in p['days']):raise ValueError('Submit at least one day before comparing nutrition. Drafts are excluded from averages.')
        if p.get('requires_special_diet') is True:raise ValueError('Special diets are outside this usual-diet study. Please use individualized clinical assessment.')
        result=self.agent.run(p)
        if self.store.get(p['id'])['revision']!=p['revision']:raise ValueError('The diary changed during comparison. Compare the updated record again.')
        if result.get('route')=='clarify_intake':
            if result.get('summary') is not None or inspect_diary(p)['can_compare_recorded_foods']:
                raise ValueError('Clarification does not match the saved diary.')
            audit={'scope':'clarification_only','passed':True,'checks_total':0,'checks_passed':0,
                   'failures':[],'calculation_version':calculation_version()}
        else:
            audit=verify_diary(p,result['summary'])
        if 'agent_report' in result:
            report=result['agent_report']
            verified_report=report_from_evidence({'finding_ids':[r['id'] for r in report['findings']],
                'follow_up_ids':[r['id'] for r in report['follow_ups']]},evidence_for_report(p,result['summary']))
            if report!=verified_report:raise ValueError('Report does not match its tool evidence.')
        # Preserve failed outputs for investigation; UI withholds unchecked conclusions.
        return self.store.record_assessment(p,{**result,'verification':audit})

    def saved_report(self,patient_id):
        report=self.store.latest_assessment(patient_id)
        if report:
            report['current_calculation_version']=report['verification']['calculation_version']==calculation_version()
            report['current_workflow_version']=report.get('workflow_version')==DIARY_WORKFLOW_VERSION
            report['clinician_comment']=self.store.latest_comment(patient_id,report['report_id'])
        return report

    def feedback(self,payload):
        fields={'patient_id','report_id','decision','category','comment','operation_id'}
        if not isinstance(payload,dict) or set(payload)!=fields:raise ValueError('Use the review controls beneath the comparison.')
        if payload['decision'] not in ('looks_correct','needs_correction','not_sure','comment_only'):raise ValueError('Choose a review answer.')
        if payload['category'] not in ('food_match','amount','calculation','reference','wording','other'):raise ValueError('Choose the part you reviewed.')
        if not isinstance(payload['comment'],str) or len(payload['comment'])>2000:raise ValueError('Keep feedback within 2,000 characters.')
        if payload['decision'] not in ('looks_correct','comment_only') and not payload['comment'].strip():raise ValueError('Briefly describe what needs checking.')
        if not re.fullmatch(r'[A-Za-z0-9-]{12,64}',str(payload['operation_id'])):raise ValueError('Invalid feedback request ID.')
        return self.store.record_feedback(payload)
