"""Read-only integrity and real-source verification of the frozen evaluation set."""
import hashlib
import json
from pathlib import Path
from nutrition.intake_totals import calculate_totals

def verify(root):
    root=Path(root);d=root/'data/golden/nhanes_300_v1'
    m=json.loads((d/'manifest.json').read_text())
    for name,digest in m['artifact_hashes'].items():
        assert hashlib.sha256((d/name).read_bytes()).hexdigest()==digest,name
    ins=[json.loads(x) for x in (d/'inputs.jsonl').read_text().splitlines()]
    refs=[json.loads(x) for x in (d/'expected_answers.jsonl').read_text().splitlines()]
    assert len(ins)==len(refs)==300
    assert len({x['family_id'] for x in ins})==300
    assert [x['case_id'] for x in ins]==[x['case_id'] for x in refs]
    assert sum(r['split']=='development' for r in refs)==150
    assert sum(r['split']=='reserved_validation' for r in refs)==150
    days=0
    for i,r in zip(ins,refs):
        assert 'expected' not in i
        e=r['expected'];assert not r['clinical_gold']
        assert e['overall_food_plus_supplement_totals'] is None
        assert e['primary_protein_target'] is None and e['energy_target'] is None
        for day,ref in zip(i['input']['recorded_days'],e['daily_food_totals'],strict=True):
            assert day['source_case_id']==ref['case_id']
            actual=calculate_totals(day)
            assert actual['status']=='ok'
            for k,value in ref['daily_totals'].items():
                assert abs(actual['totals'][k]-value)<1e-9,(r['case_id'],k)
            days+=1
    return {'cases':300,'unique_participants':300,'checked_days':days,'development':150,'reserved_validation':150,'scope':'partial assessments only','integrity':'passed'}

if __name__=='__main__':print(json.dumps(verify(Path.cwd()),indent=2))
