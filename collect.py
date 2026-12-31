"""Daily EDINET v2 index. Public metadata and selected numeric report fields only."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener
import json, os, re, sys, time, unicodedata

JST = ZoneInfo('Asia/Tokyo')
ROOT = Path(__file__).resolve().parent
WATCH = json.loads((ROOT / 'watch.json').read_text())
BEGIN = date(2026,12,29)
STEP = timedelta(days=1)
SOURCE = 'https://disclosure2.edinet-fsa.go.jp/'
LABEL = 'Edited by the repository maintainer using EDINET (Financial Services Agency, Japan).'
# Also flag possible filing-name changes. Never assign a stage from a fuzzy match.
ALIASES = {
 'orbisinvestmentmanagement':'Orbis','オービスインベストメントマネジメント':'Orbis',
 'zennorassetmanagement':'Zennor','ゼナーアセットマネジメント':'Zennor',
 'granthammayovanotterloo':'GMO','グランサムマヨヴァンオッテルロー':'GMO',
 'cityindexeleventh':'City Index Eleventh',
 'nationalindemnity':'Berkshire','ナショナルインデムニティー':'Berkshire',
 'wellingtonmanagement':'Wellington','ウエリントンマネージメント':'Wellington',
 'ウェリントンマネージメント':'Wellington','ウェリントンマネジメント':'Wellington',
 'swissasia':'Swiss-Asia', 'スイスアジア':'Swiss-Asia',
 'ugsassetmanagement':'UGS', 'ユージーエスアセット':'UGS',
 'globalalphacapitalmanagement':'Global Alpha','グローバルアルファキャピタル':'Global Alpha',
 '3dinvestmentpartners':'3D', 'nipponactivevaluefund':'NAVF',
 'ニッポンアクティブバリューファンド':'NAVF','ありあけキャピタル':'Ariake',
 'ひびきパース':'Hibiki','silchester':'Silchester','シルチェスター':'Silchester',
 'oasisinvestments':'Oasis','オアシス':'Oasis','assetvalueinvestors':'AVI',
 'アセットバリューインベスターズ':'AVI','ストラテジックキャピタル':'Strategic Capital',
 'daltoninvestments':'Dalton','ダルトン':'Dalton','effissimocapital':'Effissimo',
 'エフィッシモ':'Effissimo','elliott':'Elliott','エリオット':'Elliott',
 'valueact':'ValueAct','バリューアクト':'ValueAct','シティインデックスイレブンス':'City Index Eleventh',
 'symphonyfinancial':'Symphony','シンフォニー':'Symphony','oldpeak':'Old Peak','オールドピーク':'Old Peak',
 'farallon':'Farallon','ファラロン':'Farallon','kanamecapital':'Kaname','カナメキャピタル':'Kaname',
 'miricapital':'Miri','ミリキャピタル':'Miri','fundnote':'fundnote','ファンドノート':'fundnote',
 'silvercape':'Silver Cape','シルバーケープ':'Silver Cape','axium':'Axium','アクシアム':'Axium',
}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def fetch(day):
    key=os.environ.get('EDINET_API_KEY','').strip()
    if not key: raise ValueError('key not configured')
    target='https://api.edinet-fsa.go.jp/api/v2/documents.json?' + urlencode(
        {'date':day.isoformat(),'type':2,'Subscription-Key':key})
    for delay in [0,3,10]:
        time.sleep(delay)
        try:
            with build_opener(NoRedirect()).open(target,timeout=40) as r:
                if r.status!=200: raise ValueError('HTTP error')
                return json.loads(r.read().decode('utf-8-sig'))
        except HTTPError as e:
            if e.code!=429 and e.code<500: raise RuntimeError('HTTP '+str(e.code)) from None
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    # Do not log raw HTTP errors, bodies, headers, URLs or keys.
    raise RuntimeError('EDINET unavailable')

def edicode(code):
    return code if isinstance(code,str) and re.fullmatch('E[0-9]{5}',code) else None

def docid(raw):
    return raw if isinstance(raw,str) and re.fullmatch('S[0-9A-Z]{7}',raw) else None

def normalize(day,body):
    meta=body['metadata']
    docs=body['results']
    if (str(meta['status'])!='200' or meta['parameter']['date']!=day.isoformat()
            or not isinstance(docs,list) or int(meta['resultset']['count'])!=len(docs)):
        raise ValueError('wrong date, status, or count')
    refs, other, withdrawn, seen = [], [], [], set()
    for d in docs:
        num=docid(d['docID'])
        if not num or num in seen: raise ValueError('bad or duplicate ID')
        seen.add(num)
        parent=docid(d.get('parentDocID'))
        withdrawal=str(d['withdrawalStatus'])
        disclosure=str(d['disclosureStatus'])
        if withdrawal!='0' or disclosure not in ('0','3') or str(d.get('legalStatus','1'))=='0':
            # Withdrawals may no longer have a document type or filer. Keep IDs for reconciliation.
            withdrawn.append({'id':num,'parent':parent,'status':'withdrawn' if withdrawal!='0' else 'check_visibility'})
            continue
        desc=d.get('docDescription') or ''
        kind=str(d.get('docTypeCode') or '')
        if not (kind in ('350','360') or d.get('ordinanceCode')=='060' or '大量保有' in desc):
            continue
        eid=edicode(d.get('edinetCode'))
        name=re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',d.get('filerName') or '').lower())
        group=WATCH.get(eid) or next((org for s,org in ALIASES.items() if s in name),None)
        ts=d.get('submitDateTime') or ''
        item={'docID':num,'parentDocID':parent,'submitted':ts if re.fullmatch(r'\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?',ts) else None,
              'filer':eid,'issuer':edicode(d.get('issuerEdinetCode')),
              'form':'correction' if kind=='360' or '訂正' in desc else 'change' if '変更' in desc else 'initial' if '大量保有' in desc else 'review'}
        if group:
            item.update(institution=group,match='code' if eid in WATCH else 'name-review',
                pdf='https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/'+num+'.pdf' if str(d.get('pdfFlag'))=='1' else None)
            refs.append(item)
        else:
            # Other filers may mention a monitored name as a joint holder.
            other.append(item)
    return {'date':day.isoformat(),'source':SOURCE,'attribution':LABEL,'documentCount':len(docs),
            'largeReportCount':len(refs)+len(other),'candidates':refs,'otherFilers':other,
            'visibilityChecks':withdrawn,'indexValidated':True}

def save(path,obj):
    blob=json.dumps(obj,sort_keys=True,ensure_ascii=False,indent=1)+'\n'
    key=os.environ.get('EDINET_API_KEY','').strip()
    if key and key in blob: raise ValueError('unexpected secret')
    tmp=path.with_suffix('.tmp')
    tmp.write_text(blob,encoding='utf8')
    tmp.replace(path)

def expected_closed(d):
    # Japanese government offices close from Dec 29 through Jan 3.
    # Still query each day. Keep other zero-volume weekdays under review.
    return d.weekday()>=5 or (d.month==12 and d.day>=29) or (d.month==1 and d.day<=3)

def build_feed(root,end,records):
    watched={}
    first=BEGIN
    bydate={r['date']:r for r in records}
    notes=[]; closed=[]
    while first<=end:
        ds=first.isoformat()
        row=bydate.get(ds)
        if row is None:
            row=json.loads((root/'days'/(ds+'.json')).read_text())
        if row.get('date')!=ds or not row.get('indexValidated'):
            raise ValueError('index discontinuity')
        for item in row['candidates']:
            if item['docID'] in watched:raise ValueError('repeated document')
            watched[item['docID']]=dict(item,date=ds)
        for item in row['visibilityChecks']:
            for target in (item.get('id'),item.get('parent')):
                if target in watched:watched[target].update(status=item['status'])
        if row['documentCount']==0:
            (closed if expected_closed(first) else notes).append(ds)
        first+=STEP
    old=root/'feed.json'
    if old.exists():
        for item in json.loads(old.read_text())['items']:
            num=item['docID']
            if num not in watched:
                watched[num]={k:item[k]for k in ['date','docID','filer','issuer','form']if k in item}
                watched[num]['status']='recheck_removed'
    return {'schema':1,'from':BEGIN.isoformat(),'through':end.isoformat(),'source':SOURCE,
        'attribution':LABEL,'items':sorted(watched.values(),key=lambda x:(x['date'],x.get('submitted') or '',x['docID'])),
        'checks':notes,'closed':closed}

def collect(now,root,request=fetch,pause=time.sleep,details=None):
    end=now.date() if now.hour>=18 else now.date()-STEP
    state=root/'latest.json'
    (root/'days').mkdir(parents=True,exist_ok=True)
    first=BEGIN
    if state.exists():
        last=date.fromisoformat(json.loads(state.read_text())['through'])
        if last>end: raise ValueError('time reversal')
        first=max(BEGIN,min(end-6*STEP,last-STEP))
    if end<first: raise ValueError('outside coverage')
    records=[]; seen=set(); alerts=[]
    for k in range((end-first).days+1):
        d=first+STEP*k
        if k: pause(1.1)
        row=normalize(d,request(d))
        f=root/'days'/(d.isoformat()+'.json')
        cached={x['docID']:x for x in json.loads(f.read_text())['candidates']} if f.is_file() else {}
        for item in row['candidates']:
            if item['docID'] in seen: raise ValueError('cross-day duplicate')
            seen.add(item['docID'])
            if details:
                old=cached.get(item['docID'],{})
                if old.get('detail')=='provisional' and all(old.get(k)==v for k,v in item.items()):
                    item.update(old)
                else:
                    pause(1.1)
                    item.update(details(item))
        if not expected_closed(d) and row['documentCount']==0:
            alerts.append('Check holiday or empty filing day '+d.isoformat())
        row['expectedClosed']=expected_closed(d)
        records.append(row)
    feed=build_feed(root,end,records)
    # On installation, cross-check the last historical day with known statements.
    # This file is not part of the notification window or the forward feed.
    if details and os.environ.get('CHECK_HISTORY')=='1':
        pause(1.1)
        day=BEGIN-STEP
        control=normalize(day,request(day))
        if control['documentCount']==0 or not control['candidates']:
            raise ValueError('empty reference index')
        for candidate in control['candidates']:
            pause(1.1)
            candidate.update(details(candidate))
        print('Reference day verified. Matched reports:',len(control['candidates']))
        save(root/'days'/(day.isoformat()+'.json'),control)
    save(root/'feed.json',feed)
    for row in records:
        save(root/'days'/(row['date']+'.json'),row)
    save(state,{'through':end.isoformat(),'checkedAt':now.isoformat(timespec='seconds'),
        'firstRefreshed':first.isoformat(),'source':SOURCE,'attribution':LABEL,'checks':alerts,'closed':[r['date'] for r in records if r['expectedClosed'] and r['documentCount']==0],
        'days':[{'date':x['date'],'count':x['documentCount'],'large':x['largeReportCount'],
                'watched':x['candidates'],'visibilityChanges':len(x['visibilityChecks'])} for x in records]})
    print('EDINET index validated through',end,'| dates checked',len(records),'| matched',len(seen))

if __name__=='__main__':
    from details import get_details
    try: collect(datetime.now(JST),ROOT/'data',details=get_details)
    except Exception as exc:
        print('Collection incomplete. Check key, EDINET availability and file counts. Error class:',type(exc).__name__,file=sys.stderr)
        sys.exit(1)
