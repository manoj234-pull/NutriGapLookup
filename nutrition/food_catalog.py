"""Pinned public-domain USDA food composition; amounts are per 100 g."""
import csv
import hashlib
import io
import json
import re
import zipfile
from functools import lru_cache
from pathlib import Path
from nutrition.intake_totals import valid_amount

ROOT=Path(__file__).resolve().parents[1]
IDS={'KCAL':(1008,2048,2047),'PROT':(1003,), 'CARB':(1005,), 'TFAT':(1004,),
     'IRON':(1089,), 'FDFE':(1190,), 'VB12':(1178,)}

def load_legacy_foods():
    """Stream the small compressed archive; never extract the 54 MB tables."""
    folder=ROOT/'data/sources/usda_sr_legacy_2018'
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    path=folder/manifest['archive']
    if hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['sha256']:
        raise ValueError('SR Legacy food source integrity check failed.')
    result={};wanted={i for ids in IDS.values() for i in ids}
    with zipfile.ZipFile(path) as archive:
        def rows(name):
            member=next(n for n in archive.namelist() if n.endswith('/'+name))
            with archive.open(member) as stream:
                yield from csv.DictReader(io.TextIOWrapper(stream,encoding='utf-8-sig'))
        nutrient_units={int(r['id']):r['unit_name'].lower().replace('µ','u').replace('μ','u') for r in rows('nutrient.csv')}
        measures={r['id']:r['name'] for r in rows('measure_unit.csv')}
        for row in rows('food.csv'):
            ident=row['fdc_id']
            if row['data_type']!='sr_legacy_food' or ident in result:
                raise ValueError('Unexpected SR Legacy food type or duplicate source ID.')
            result[ident]={'fdc_id':ident,'description':row['description'],'per_100g':dict.fromkeys(IDS),
                'portions':[],'source_url':f'https://fdc.nal.usda.gov/food-details/{ident}/nutrients',
                'source_type':'SR Legacy','source_release':manifest['release'],'publication_date':row['publication_date']}
        values={}
        for row in rows('food_nutrient.csv'):
            nutrient_id=int(row['nutrient_id'])
            if nutrient_id not in wanted or not row['amount']:continue
            value=float(row['amount'])
            if not valid_amount(value):continue
            key=(row['fdc_id'],nutrient_id)
            if key in values and values[key]!=value:raise ValueError('Conflicting source nutrient values.')
            values[key]=value
        for ident,food in result.items():
            for key,ids in IDS.items():
                expected='kcal' if key=='KCAL' else 'mg' if key=='IRON' else 'ug' if key in ('FDFE','VB12') else 'g'
                food['per_100g'][key]=next((values[ident,i] for i in ids if (ident,i) in values and nutrient_units.get(i)==expected),None)
        for row in rows('food_portion.csv'):
            if row['fdc_id'] not in result or not row['amount'] or not row['gram_weight']:continue
            amount,grams=float(row['amount']),float(row['gram_weight'])
            description=row['portion_description'] or row['modifier'] or measures.get(row['measure_unit_id'])
            if description and description!='undetermined' and valid_amount(amount) and amount>0 and valid_amount(grams) and grams>0:
                result[row['fdc_id']]['portions'].append({'id':'sr-'+row['id'],'description':description,'amount':amount,'grams':grams})
    return result

def load_survey_foods():
    """Use official FDC IDs and cycle-specific food codes, never name guesses."""
    folder=ROOT/'data/sources/usda_fndds_2017_2018'
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    archive=folder/manifest['archive']
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=manifest['sha256']:
        raise ValueError('FNDDS food source integrity check failed.')
    with zipfile.ZipFile(archive) as z:
        records=json.loads(z.read(manifest['member']))['SurveyFoods']
    result={};codes=set()
    for f in records:
        ident=str(f['fdcId']);code=int(f['foodCode'])
        if (ident in result or code in codes or f['dataType']!='Survey (FNDDS)'
                or f['startDate']!=manifest['cycle_start'] or f['endDate']!=manifest['cycle_end']):
            raise ValueError('Unexpected or duplicate FNDDS food/cycle.')
        codes.add(code)
        values={n['nutrient']['id']:n for n in f['foodNutrients']}
        amounts={}
        for key,ids in IDS.items():
            unit='kcal' if key=='KCAL' else 'mg' if key=='IRON' else 'ug' if key in ('FDFE','VB12') else 'g'
            amounts[key]=next((values[i]['amount'] for i in ids if i in values
                and valid_amount(values[i].get('amount'))
                and values[i]['nutrient']['unitName'].lower().replace('µ','u').replace('μ','u')==unit),None)
        # FNDDS gramWeight describes the entire labelled portion (e.g. "1 cup").
        # Unspecified/guideline amounts are not a caregiver-selected measurement.
        portions=[{'id':f"survey-{p['id']}", 'description':p['portionDescription'],
                   'amount':1, 'grams':p['gramWeight']} for p in f.get('foodPortions',[])
                  if p.get('portionDescription') and valid_amount(p.get('gramWeight')) and p['gramWeight']>0
                  and not any(s in p['portionDescription'].lower() for s in ('not specified','guideline'))]
        result[ident]={'fdc_id':ident,'survey_food_code':code,'description':f['description'],
            'per_100g':amounts,'portions':portions,'source_type':'FNDDS 2017-2018',
            'source_release':manifest['release'],'publication_date':f['publicationDate'],
            'source_url':f'https://fdc.nal.usda.gov/food-details/{ident}/nutrients'}
    return result


@lru_cache(maxsize=1)
def load_foods():
    folder=ROOT/'data/sources/usda_foundation_2026_10'
    manifest=json.loads((folder/'json_manifest.json').read_text())
    raw=(folder/'foundation_foods_json.zip').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=manifest['sha256']: raise ValueError('Food source integrity check failed.')
    with zipfile.ZipFile(folder/'foundation_foods_json.zip') as z:
        foods=json.loads(z.read(manifest['member']))['FoundationFoods']
    result={}
    for f in foods:
        values={n['nutrient']['id']:n.get('amount') for n in f['foodNutrients']}
        units={n['nutrient']['id']:n['nutrient']['unitName'].lower().replace('µ','u').replace('μ','u') for n in f['foodNutrients']}
        amounts={}
        for key,ids in IDS.items():
            expected='kcal' if key=='KCAL' else 'mg' if key=='IRON' else 'ug' if key in ('FDFE','VB12') else 'g'
            amounts[key]=next((values[i] for i in ids if valid_amount(values.get(i)) and units.get(i)==expected),None)
        portions=[{'id':f"foundation-{f['fdcId']}-{p.get('id',i)}",
                   'description':p.get('portionDescription') or p.get('modifier') or p.get('measureUnit',{}).get('name','portion'),
                   'amount':p['amount'], 'grams':p['gramWeight']} for i,p in enumerate(f.get('foodPortions',[]))
                  if valid_amount(p.get('gramWeight')) and p['gramWeight']>0 and valid_amount(p.get('amount')) and p['amount']>0]
        result[str(f['fdcId'])]={'fdc_id':str(f['fdcId']),'description':f['description'],'per_100g':amounts,
            'portions':portions,'source_url':f"https://fdc.nal.usda.gov/food-details/{f['fdcId']}/nutrients",
            'source_type':'Foundation','source_release':manifest['release']}
    legacy=load_legacy_foods()
    if result.keys() & legacy.keys():raise ValueError('Food IDs overlap across pinned sources.')
    result.update(legacy)
    survey=load_survey_foods()
    if result.keys() & survey.keys():raise ValueError('Food IDs overlap across pinned sources.')
    result.update(survey)
    return result

class FoodCatalog:
    def search(self,query):
        # Search text can include a portion before the food name.
        # Remove only an explicit leading quantity/unit, never preparation or brand qualifiers.
        query=re.sub(r'^\s*\d+(?:\.\d+)?\s*(?:kilograms?|kg|grams?|g|milliliters?|ml|cups?|ounces?|oz)\b\s*(?:of\s+)?','',str(query),flags=re.I)
        words=re.findall(r'[a-z0-9]+',query.lower())
        if not words: return []
        matches=[f for f in load_foods().values() if all(w in f['description'].lower() for w in words)]
        # Keep existing everyday choices first; historical survey foods extend
        # coverage without displacing the familiar Foundation/SR selections.
        return sorted(matches,key=lambda f:(f['source_type']=='FNDDS 2017-2018',
                                            not f['description'].lower().startswith(query.strip().lower()),
                                            f['source_type']!='Foundation',len(f['description']),f['fdc_id']))[:20]

    def get(self,food_id):
        if str(food_id) not in load_foods(): raise ValueError('Choose a food from the source matches.')
        return load_foods()[str(food_id)]

    def resolve_amount(self,food_id,quantity,unit):
        food=self.get(food_id)
        if unit in ('g','kg'):
            factor=1 if unit=='g' else 1000
            label=unit
        else:
            portion=next((p for p in food['portions'] if unit=='portion:'+p['id']),None)
            if portion is None:raise ValueError('Choose a portion listed for this exact food, or enter grams.')
            factor=portion['grams']/portion['amount'];label=portion['description']
        if quantity is not None and (not valid_amount(quantity) or quantity<=0 or quantity*factor>20000):
            raise ValueError('Enter a positive amount equivalent to no more than 20,000 grams.')
        return (None if quantity is None else quantity*factor,
                {'quantity':quantity,'unit':unit,'label':label,'grams_per_unit':factor})

    def contribution(self,food_id,grams):
        if not valid_amount(grams) or not 0<grams<=20000: raise ValueError('Enter a positive amount in grams, up to 20,000 g.')
        f=self.get(food_id)
        return {'food_code':f['fdc_id'],'description':f['description'],'grams':grams,
                'source_url':f['source_url'],'composition_basis':f"USDA {f['source_type']} ({f['source_release']}) per 100 g",
                'nutrient_contributions':{k:None if v is None else v*grams/100 for k,v in f['per_100g'].items()}}

def search_foods(query): return FoodCatalog().search(query)
