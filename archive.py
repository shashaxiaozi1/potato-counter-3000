"""Slow, bounded enrichment of previously known public filing IDs. Separate from alerts."""
import csv, json, time
from pathlib import Path
from collect import ROOT, WATCH, docid, save, LABEL, SOURCE
from details import get_details

def queue():
    seen=set()
    for path in sorted((ROOT/'lookup').glob('public-*.csv')):
        with path.open(encoding='utf8') as f:
            for row in csv.DictReader(f):
                num=docid(row['docID'])
                if not num or row['filer'] not in WATCH or num in seen:
                    raise ValueError('Invalid archive lookup')
                seen.add(num)
                yield num,row['filer']

def step(path,items,get=get_details,pause=time.sleep,limit=24):
    state=json.loads(path.read_text()) if path.exists() else {
        'schema':1,'source':SOURCE,'attribution':LABEL,'reports':{},'review':{}}
    if state.get('schema')!=1:raise ValueError('Unexpected index version')
    valid=state['reports'];review=state['review']
    items=list(items)
    due=[(n,h)for n,h in items if n not in valid and n not in review]
    retry=[(n,h)for n,h in items if n in review and review[n]<2]
    count=0;fail=0
    for num,h in (due+retry)[:limit]:
        pause(2.0)
        row=get(dict(docID=num,filer=h,pdf=True,form='review',match='code'))
        count+=1
        if row.get('detail')=='provisional' and row.get('units') is not None:
            # Do not infer transactions of an individual member from a group report.
            if row.get('joint'):
                row.pop('primaryTransactions',None)
            valid[num]=dict(filer=h,**row)
            review.pop(num,None);fail=0
        elif row.get('detail')=='rate_limit':
            break
        else:
            review[num]=review.get(num,0)+1
            fail=fail+1 if row.get('detail')=='unavailable' else 0
            if fail>=2:break
    state['target']=len(items)
    save(path,state)
    print('Archive batch',count,'matched to date',len(valid),'review',len(review))

if __name__=='__main__':
    try:
        step(ROOT/'data'/'archive.json',queue())
    except Exception as err:
        print('Archive batch unavailable:',type(err).__name__)
        raise SystemExit(1)

