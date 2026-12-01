"""Local patient diaries, separate from immutable research inputs and gold."""
import copy
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from uuid import uuid4
from nutrition.intake_totals import calculate_totals,valid_amount
from nutrition.assessment import assess
from nutrition.assessment import references,NUTRIENTS
from nutrition.intake_totals import UNITS
from nutrition.derived_comparisons import derive_comparisons

ROOT=Path(__file__).resolve().parents[1]
PILOT=json.loads((ROOT/'config/pilot.json').read_text())

def validate_patient_name(value):
    """The optional display name stays local; IDs still separate patient records."""
    if not isinstance(value,str) or len(value)>120 or any(ord(c)<32 for c in value):
        raise ValueError('Enter a patient name of up to 120 characters on one line.')
    return value.strip()
def validate_profile(age,sex,weight=None,special=None):
    if not valid_amount(age) or not PILOT['minimum_age_years']<=age<PILOT['maximum_age_exclusive']:
        raise ValueError('This pilot supports ages 4 through 18. Please confirm the age.')
    if type(sex) is not int or sex not in (1,2): raise ValueError('Confirm male or female for reference selection.')
    if weight is not None and (not valid_amount(weight) or weight<=0 or weight>400): raise ValueError('Confirm measured weight in kilograms.')
    if special is not None and type(special) is not bool: raise ValueError('Special-diet status must be yes, no or unknown.')

class DiaryStore:
    def __init__(self,path=None):
        self.path=Path(path or ROOT/'data/private/patient_diaries.sqlite')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS patients (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS edits (operation TEXT PRIMARY KEY, patient TEXT NOT NULL, created TEXT NOT NULL, before_data TEXT, after_data TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS assessments (id TEXT PRIMARY KEY, patient TEXT NOT NULL, revision INTEGER NOT NULL, created TEXT NOT NULL, snapshot TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS feedback (operation TEXT PRIMARY KEY, report TEXT NOT NULL, patient TEXT NOT NULL, created TEXT NOT NULL, data TEXT NOT NULL)')
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.path,timeout=5)
        try:
            with c: yield c
        finally: c.close()
    def list(self):
        with self.connect() as c:
            return [{'id':r[0],'age_years':json.loads(r[1])['age_years'],'patient_name':json.loads(r[1]).get('patient_name','')} for r in c.execute('SELECT id,data FROM patients ORDER BY rowid DESC')]
    def get(self,ident):
        if not re.fullmatch(r'PN-[A-F0-9]{12}',str(ident)): raise ValueError('Enter the exact saved patient ID, such as PN- followed by its 12 characters.')
        with self.connect() as c: row=c.execute('SELECT data FROM patients WHERE id=?',(ident,)).fetchone()
        if not row: raise ValueError('No patient has that ID. Create a new diary or check the saved ID.')
        return json.loads(row[0])
    def create(self,age,sex,weight=None,special=None,patient_name=''):
        validate_profile(age,sex,weight,special)
        patient_name=validate_patient_name(patient_name)
        today=date.today()
        p={'id':'PN-'+uuid4().hex[:12].upper(),'revision':0,'age_years':age,'sex_source_code':sex,
           'measured_weight_kg':weight,'requires_special_diet':special,'patient_name':patient_name,
           'days':[{'day':i+1,'date':(today-timedelta(days=1-i)).isoformat(),'complete':False,'foods':[]} for i in range(2)]}
        with self.connect() as c: c.execute('INSERT INTO patients VALUES (?,?,?)',(p['id'],0,json.dumps(p)))
        return p
    def save(self,patient,revision,operation):
        validate_profile(patient['age_years'],patient['sex_source_code'],patient.get('measured_weight_kg'),patient.get('requires_special_diet'))
        if 'patient_name' in patient:patient['patient_name']=validate_patient_name(patient['patient_name'])
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            prior=c.execute('SELECT patient FROM edits WHERE operation=?',(operation,)).fetchone()
            if prior:
                if prior[0]!=patient['id']: raise ValueError('Confirmation belongs to a different patient.')
                return json.loads(c.execute('SELECT data FROM patients WHERE id=?',(patient['id'],)).fetchone()[0])
            row=c.execute('SELECT revision,data FROM patients WHERE id=?',(patient['id'],)).fetchone()
            if not row or row[0]!=revision: raise ValueError('This diary changed. Reload it and review the edit again.')
            result=copy.deepcopy(patient);result['revision']=revision+1
            raw=json.dumps(result,allow_nan=False)
            c.execute('UPDATE patients SET revision=?,data=? WHERE id=?',(revision+1,raw,patient['id']))
            c.execute('INSERT INTO edits VALUES (?,?,?,?,?)',(operation,patient['id'],datetime.now(timezone.utc).isoformat(),row[1],raw))
            return result

    def record_assessment(self,patient,result):
        report={'report_id':'RPT-'+uuid4().hex,'recorded_at':datetime.now(timezone.utc).isoformat(),
                'patient':patient,'analyzed_revision':patient['revision'],**result}
        report['snapshot_sha256']=hashlib.sha256(json.dumps(report,sort_keys=True,allow_nan=False).encode()).hexdigest()
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT revision FROM patients WHERE id=?',(patient['id'],)).fetchone()
            if not row or row[0]!=patient['revision']:raise ValueError('The diary changed. Compare the updated record again.')
            c.execute('INSERT INTO assessments VALUES (?,?,?,?,?)',(report['report_id'],patient['id'],patient['revision'],report['recorded_at'],json.dumps(report,allow_nan=False)))
        return report

    def latest_assessment(self,patient_id):
        patient=self.get(patient_id)
        with self.connect() as c:
            row=c.execute('SELECT snapshot FROM assessments WHERE patient=? AND revision=? ORDER BY rowid DESC LIMIT 1',(patient_id,patient['revision'])).fetchone()
        return json.loads(row[0]) if row else None

    def latest_comment(self,patient_id,report_id):
        """Restore the latest free-text comment for this patient's comparison."""
        with self.connect() as c:
            rows=c.execute('SELECT data FROM feedback WHERE patient=? AND report=? ORDER BY rowid DESC',(patient_id,report_id)).fetchall()
        for row in rows:
            note=json.loads(row[0])
            if note.get('decision')=='comment_only':return note['comment']
        return ''

    def record_feedback(self,note):
        self.get(note['patient_id'])
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            report=c.execute('SELECT patient FROM assessments WHERE id=?',(note['report_id'],)).fetchone()
            if not report or report[0]!=note['patient_id']:raise ValueError('This result does not belong to the selected patient.')
            prior=c.execute('SELECT data FROM feedback WHERE operation=?',(note['operation_id'],)).fetchone()
            if prior:
                existing=json.loads(prior[0])
                if any(existing.get(k)!=v for k,v in note.items()):raise ValueError('This feedback request has already been used.')
                return existing
            result={**note,'recorded_at':datetime.now(timezone.utc).isoformat(),'gold_changed':False}
            c.execute('INSERT INTO feedback VALUES (?,?,?,?,?)',(note['operation_id'],note['report_id'],note['patient_id'],result['recorded_at'],json.dumps(result,allow_nan=False)))
            return result

def assess_diary(patient):
    """Reuse calculation tools; only explicitly completed days enter averages."""
    days=[];display=[]
    for d in patient['days']:
        if not d['foods']:
            display.append({'day':d['day'],'date':d['date'],'complete':False,'totals':{},'empty':True});continue
        foods=[dict(f,line=i+1) for i,f in enumerate(d['foods'])]
        day={'source_case_id':f"diary-day-{d['day']}",'day':d['day'],'observed_hours':24,'complete':d['complete'],'foods':foods}
        days.append(day)
        totals=calculate_totals(day)
        display.append({'day':d['day'],'date':d['date'],'complete':d['complete'],**totals})
    intake={k:patient.get(k) for k in ('age_years','sex_source_code','measured_weight_kg','requires_special_diet')}
    intake['recorded_days']=days
    result=assess(intake)
    if result['status']=='partial_assessment_needs_information':
        # Known values for one nutrient need not disappear because another is unknown.
        complete=[d for d in display if d.get('complete') and not d.get('empty')]
        means={};coverage={}
        for nutrient in UNITS:
            values=[d['totals'][nutrient] for d in complete if d['totals'].get(nutrient) is not None]
            means[nutrient]=sum(values)/len(values) if values else None
            coverage[nutrient]=len(values)
        result['mean_food_totals']=means
        result['nutrient_day_coverage']=coverage
        result.pop('days_in_average',None)
        result['confirmed_complete_days']=len(complete)
        result['daily_food_totals']=[{'case_id':f"diary-day-{d['day']}",**d,
            'included_nutrients':[k for k in UNITS if d.get('complete') and d.get('totals',{}).get(k) is not None]} for d in display]
        result['assessment_basis']='Each nutrient uses confirmed complete diary days with known values for every food; coverage may differ by nutrient.'
        result['missing_fields']=[x for x in result['missing_fields'] if x not in ('at least one complete recorded day','clarification of incomplete recorded days')]
        if not complete:result['missing_fields'].append('at least one confirmed complete recorded day')
        if len(complete)<len(display):result['missing_fields'].append('clarification of incomplete recorded days')
        if any(d.get('status')=='needs_input' for d in display):result['missing_fields'].append('source composition for foods with unknown nutrient values')
        daily=[{'case_id':f"diary-day-{d['day']}",'totals':d['totals'],'included_in_average':d.get('complete',False)} for d in display if d.get('totals')]
        derived=derive_comparisons(patient['age_years'],patient['sex_source_code'],means,daily)
        macro_days=[d for d in complete if all(d['totals'].get(k) is not None for k in ('KCAL','PROT','CARB','TFAT'))]
        macro_means={k:sum(d['totals'][k] for d in macro_days)/len(macro_days) if macro_days else None for k in ('KCAL','PROT','CARB','TFAT')}
        derived['macro_balance']=derive_comparisons(patient['age_years'],patient['sex_source_code'],macro_means,daily)['macro_balance']
        derived['macro_balance']['days_in_average']=len(macro_days)
        result.update(derived)
        comparisons=[]
        for ref in references(patient['age_years'],patient['sex_source_code']):
            if ref['nutrient'] not in NUTRIENTS:continue
            key=NUTRIENTS[ref['nutrient']];value=means[key]
            comparisons.append({'nutrient':key,'mean_food_intake':value,'reference':ref['value'],
                'unit':ref['unit'],'food_only_shortfall':None if value is None else max(0,ref['value']-value),
                'days_in_average':coverage[key],'source_url':ref['source_url']})
        result['reference_comparisons']=comparisons
    return {'days':display,'assessment':result}
