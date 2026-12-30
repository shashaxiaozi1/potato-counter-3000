"""Read selected public numeric fields from Japanese large holding reports. No PDF is saved."""
import re, unicodedata, urllib.error, urllib.parse, urllib.request, os, subprocess
from datetime import date
from decimal import Decimal
from shutil import which

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

DATE=r'(?:(令和|平成)?([0-9]{1,4})年([0-9]{1,2})月([0-9]{1,2})日)'
def as_day(g):
    return date(int(g[1])+{'令和':2018,'平成':1988,None:0}[g[0]],int(g[2]),int(g[3])).isoformat()

def read_fields(text,filer):
    text=unicodedata.normalize('NFKC',text)
    header=text[:1400]
    if not filer or '('+filer+')' not in header:
        return {'detail':'check_filer'}
    code=re.search(r'証券コード\s*([0-9]{3}[0-9A-Z])(?!\w)',text[:6000])
    duty=re.search('報告義務発生日】\\s*'+DATE,header)
    out={'detail':'review'}
    if code:out['code']=code[1]
    if duty:out['duty']=as_day(duty.groups())
    text=re.sub(r'[ \t]+',' ',text)
    totals=list(re.finditer(r'保有株券等の数\(総数\)\s*(?:AB|T)\s+([\d,]+)(?![\d.])',text))
    heads=list(re.finditer(r'(?:上記提出者の|共同保有における)?株券等保有割合\(%\)',text))
    fields=[]
    for m in heads:
        if m[0].startswith('上記提出者の'):
            span=text[m.end():m.end()+115]
            ratio=re.search(r'(?<![\d.])(\d{1,3}\.\d{1,2})(?![\d.])',span.split('直前の報告書')[0].split('【')[0])
            if ratio and 0<=Decimal(ratio[1])<=100:
                fields.append((m.start(),float(ratio[1])))
    joint=('共同保有における' in text or len(fields)>1 or len(totals)>1)
    out['joint']=joint
    if not fields or not code or not duty:return out
    if joint and (len(fields)<2 or '共同保有における' not in text or '共同保有者に関する事項' not in text and '共同保有者の' not in text):
        return out
    if joint:
        # Never label an individual holding as the joint total.
        last_section=text[fields[-1][0]:]
        check=re.search(r'合計\s+([\d,]+)\s+(\d+\.\d{1,2})',last_section)
        if not check or float(check[2])!=fields[-1][1]:return out
        out['units']=int(check[1].replace(',',''))
    elif len(totals)==1:
        out['units']=int(totals[0][1].replace(',',''))
    out.update(ratio=fields[-1][1],detail='provisional')
    if len(totals)==len(fields):
        out['primaryUnits']=int(totals[0][1].replace(',',''))
    out['primaryRatio']=fields[0][1]
    for key,field in [('previous',fields[-1]),('primaryPrevious',fields[0])]:
        part=text[field[0]:field[0]+420].split('直前の報告書',1)
        if len(part)==2:
            old=re.search(r'(?<![\d.])(\d{1,3}\.\d{1,2})(?![\d.])',part[1][:112].split('【')[0])
            if old and 0<=float(old[1])<=100:out[key]=float(old[1])
    # These are partial, primary-filer entries in the recent transaction table only.
    first=re.split(r'\d【提出者\(大量保有者\)/[2-9]】',text,1)[0]
    first=first.split('最近60日間')[-1] if '最近60日間'in first else ''
    transactions=[]
    for m in re.finditer(DATE+r'\s+(?:普通株式|普通|株券\(普通株式\)|株券)\s+([0-9,]+)\s+[\d.]+\s+市場(内|外)\s+(取得|処分)(?: +([\d,]+(?:\.\d+)?))?',first):
        day=as_day(m.groups()[:4]);qty=int(m[5].replace(',',''))
        if 0<qty and day<=out['duty'] and day>='2000-01-01':
            transactions.append([day,qty if m[7]=='取得' else -qty,m[6],float(m[8].replace(',','')) if m[8] else None])
    if transactions:out['primaryTransactions']=transactions[:400]
    return out

def read_pdf(raw,filer):
    if not raw.startswith(b'%PDF-') or len(raw)>16_000_000:return {'detail':'invalid_pdf'}
    tool=which('pdftotext')
    if not tool:return {'detail':'parser_missing'}
    p=subprocess.run([tool,'-layout','-','-'],input=raw,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,timeout=23,check=True,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},cwd='/tmp')
    return read_fields(p.stdout.decode('utf8'),filer)

def get_details(row):
    if row.get('match')!='code' or not row.get('pdf') or row['form']=='correction':
        return {'detail':'review'}
    num=row['docID']
    if not re.fullmatch(r'S[0-9A-Z]{7}',num):raise ValueError('bad document')
    args=urllib.parse.urlencode({'type':2,'Subscription-Key':os.environ['EDINET_API_KEY'].strip()})
    url='https://api.edinet-fsa.go.jp/api/v2/documents/'+num+'?'+args
    try:
        with urllib.request.build_opener(NoRedirect()).open(url,timeout=35) as res:
            raw=res.read(16_000_001)
        return read_pdf(raw,row['filer'])
    except urllib.error.HTTPError as err:
        return {'detail':'rate_limit' if err.code==429 else 'unavailable'}
    except Exception:
        return {'detail':'unavailable'}

