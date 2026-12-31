"""Public security and benchmark changes. No accounts, alerts, raw bars or holdings."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
import time
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
TOKYO = ZoneInfo("Asia/Tokyo")
BASE = "2026-12-29"
INDEX = "998405.T"
UNITS = 10**10

# JPX cash-equity calendar. Dec 31 and Jan 1–3 are annual closures.
# https://www.jpx.co.jp/corporate/about-jpx/calendar/index.html
JPX_HOLIDAYS = {
    date(2027, m, d) for m, d in (
        (1,11),(2,11),(2,23),(3,21),(3,22),(4,29),(5,3),(5,4),(5,5),
        (7,19),(8,11),(9,20),(9,23),(10,11),(11,3),(11,23)
    )
}


def is_session(d):
    return (d.weekday() < 5 and (d.month, d.day) not in {(12,31),(1,1),(1,2),(1,3)}
            and d not in JPX_HOLIDAYS)


def check_interval(previous, current):
    a, b = date.fromisoformat(previous), date.fromisoformat(current)
    if b <= a or not is_session(a) or not is_session(b):
        raise ValueError('invalid TOPIX trading date')
    # A missing benchmark session would collapse two returns and hide drawdown.
    # Only enforce the complete sequence inside the published calendar.
    if a >= date.fromisoformat(BASE) and a.year <= 2027:
        expected = a + timedelta(days=1)
        while not is_session(expected):
            expected += timedelta(days=1)
        if b != expected:
            raise ValueError('missing TOPIX trading date ' + expected.isoformat())


def completed(now):
    d = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    while not is_session(d):
        d -= timedelta(days=1)
    return d.isoformat()


class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.field = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        if self.row is not None and tag in ('td','th'):
            self.field = ''

    def handle_data(self, data):
        if self.field is not None:
            self.field += data.strip()

    def handle_endtag(self, tag):
        if tag in ('td','th') and self.row is not None and self.field is not None:
            self.row.append(self.field)
            self.field = None
        if tag == 'tr' and self.row:
            self.rows.append(self.row)
            self.row = None


def parse_html(text, end, short_dates=False):
    table = Table()
    table.feed(text)
    out, actions = {}, {}
    for row in table.rows:
        dt = re.fullmatch(r'(20\d\d)[年/.-](\d{1,2})[月/.-](\d{1,2})日?', row[0].strip())
        if dt:
            d = date(*map(int, dt.groups())).isoformat()
        elif short_dates and re.fullmatch(r'[0-9]{1,2}/[0-9]{1,2}',row[0].strip()):
            # Date-only rows within a daily history, including the December-January boundary.
            month,day=map(int,row[0].split('/'))
            anchor=date.fromisoformat(end)
            y=anchor.year-int((month,day)>(anchor.month,anchor.day))
            d=date(y,month,day).isoformat()
            if (anchor-date.fromisoformat(d)).days>60:
                continue
        else:
            continue
        if d > end or d < BASE:
            continue
        a = ' '.join(row[1:])
        if '分割' in a or '併合' in a:
            m = re.search(r'([0-9.]+)\s*(?:株)?\s*(?:→|->|：|:|につき)\s*([0-9.]+)', a)
            actions[d] = float(m[2])/float(m[1]) if m else None
            continue
        if len(row) < 5:
            continue
        try:
            op, high, low, close = [float(x.replace(',','')) for x in row[1:5]]
        except ValueError:
            continue
        if not (0 < low <= min(op,close) <= max(op,close) <= high < 1e8):
            continue
        if d in out and out[d] != (op,close):
            raise ValueError('conflicting dates')
        out[d] = (op,close)
    return out, actions


def source(symbol, end, fallback=False):
    code = symbol.split('.')[0]
    if not re.fullmatch(r'(?:[0-9]{3}[A-Z0-9]|998405)', code):
        raise ValueError('symbol')
    if fallback == 2:
        url = 'https://s.kabutan.jp/stocks/'+code+'/historical_prices/daily/'
    elif fallback:
        url = 'https://minkabu.jp/stock/'+code+'/daily_bar'
    else:
        url = 'https://finance.yahoo.co.jp/quote/'+symbol+'/history'
    req = Request(url, headers={'Accept':'text/html', 'User-Agent':'DailyReturns/1.0'})
    with urlopen(req,timeout=7) as r:
        doc = r.read(2750000).decode('utf8','replace')
    if code not in doc or (symbol == INDEX and 'TOPIX' not in doc):
        raise ValueError('wrong security')
    return parse_html(doc, end, short_dates=(fallback == 2))


def change(before, bar, split=1):
    if not before or not bar or not split or not 0.001 <= split <= 1000:
        return None
    moves = [p * split / before[1] for p in bar]
    if not all(math.isfinite(t) and .66 <= t <= 1.45 for t in moves):
        # An unverified split must not appear as an investment gain or loss.
        return None
    return [round((r-1)*UNITS) for r in moves] + ([split] if split != 1 else [])


def acquire(symbol, end, required, read=source):
    try:
        bars, splits = read(symbol,end)
    except Exception:
        bars, splits = {}, {}
    for provider in (2, 1):
        if symbol==INDEX or required.issubset(bars):
            break
        try:
            more, events = read(symbol,end,provider)
            if not more or any(abs(bars[d][1]-more[d][1])>.001 for d in required & bars.keys() & more.keys()):
                continue
            for d, bar in more.items():
                if d not in bars:
                    bars[d] = bar
            splits.update(events)
        except Exception:
            pass
    return bars, splits


def refresh(old, codes, now, read=source, pause=time.sleep, budget=600):
    if old.get('base') != BASE or old.get('schema') != 1:
        raise ValueError('wrong series')
    end = completed(now)
    lookup = {a['d']:a for a in json.loads(json.dumps(old['days']))}
    prev = max(lookup,default=BASE)
    if end < prev:
        raise ValueError('clock moved backwards')
    if end == prev and not lookup:
        return old
    if end == prev and len(lookup[prev]['s']) == len(codes) and (now.hour >= 16 or (now.date()-date.fromisoformat(prev)).days>1):
        return old
    bench, _ = acquire(INDEX, end, set(), read)
    if not bench or max(bench)<prev or prev not in bench:
        raise ValueError('no overlapping TOPIX observation')
    ordered = sorted(bench)
    # Recheck recent sessions for corrections and partial responses.
    sessions = [(a,b) for a,b in zip(ordered,ordered[1:])
                if b>=prev or b in sorted(lookup)[-4:]]
    if not sessions:
        return old
    for a,b in sessions:
        check_interval(a,b)
        v = change(bench[a],bench[b])
        if not v or max(map(abs,v))>UNITS*.22:
            raise ValueError('index range')
        if b in lookup and lookup[b]['prev']!=a:
            raise ValueError('inconsistent trading calendar')
        lookup.setdefault(b,{'prev':a,'d':b,'s':{}})['ix']=v
    needed = {d for pair in sessions for d in pair}
    fresh = 0
    start = time.monotonic()
    # Keep requests bounded, limited to the codes in the public research universe.
    def fetch_one(c):
        if time.monotonic()-start>=budget:
            return c,{},{}
        pause(1.15)
        sym=c+('.N' if c=='9357' else '.T')
        bars,splits=acquire(sym,end,needed,read)
        return c,bars,splits
    order=sorted(codes,key=lambda c:(c in lookup[sessions[-1][1]]['s'],c))
    with ThreadPoolExecutor(max_workers=3) as workers:
        observations=list(workers.map(fetch_one,order))
    missing=[]
    for c,bars,splits in observations:
        verified=False
        for a,b in sessions:
            # Resume from the last verified quote after a halt or a missing day.
            # Leave the missing day itself blank. Do not infer an unconfirmed split.
            ref = a
            if a != BASE and c not in lookup[a]['s']:
                ref = max((d for d,r in lookup.items() if d<a and c in r['s']),default=BASE)
            f = math.prod((factor or 0) for dt,factor in splits.items() if ref<dt<=b)
            vals = change(bars.get(ref),bars.get(b),f)
            dest = lookup[b]
            if vals is not None:
                if c in dest['s'] and dest['s'][c]!=vals and dest.get('ref',{}).get(c,a)==ref:
                    # Do not replace a verified observation with a conflicting fallback.
                    if b==sessions[-1][1]:
                        print('::warning::Recheck daily differences',c,b)
                    continue
                dest['s'][c] = vals
                if ref!=a:
                    dest.setdefault('ref',{})[c]=ref
                elif c in dest.get('ref',{}):
                    dest['ref'].pop(c)
                    if not dest['ref']:
                        del dest['ref']
                if b==sessions[-1][1]:
                    fresh+=1
                    verified=True
        if not verified:
            missing.append(c)
    if missing:
        print('::warning::No independent quote for',','.join(missing))
    print('Verified directly this run',sessions[-1][1],fresh,'/',len(codes))
    if fresh < .8*len(codes):
        raise ValueError('insufficient independent price checks')
    days = []
    for d, day in sorted(lookup.items()):
        if day['prev']!=(days[-1]['d'] if days else BASE):
            raise ValueError('gap in market sessions')
        if len(day['s']) < len(codes)*.8 and d>prev:
            print('::warning::Low coverage, keeping previous close',d,len(day['s']))
            break
        days.append(day)
    if not days or (max(bench)>prev and days[-1]['d']==prev):
        raise ValueError('insufficient end-of-day coverage')
    print('Daily changes through',days[-1]['d'],len(days[-1]['s']),'/',len(codes))
    return dict(schema=1, base=BASE, scale=UNITS, days=days)


def main():
    file=ROOT/'data'/'market.json'
    codes=set((ROOT/'lookup'/'market-codes.txt').read_text().split())
    if len(codes)<100 or any(not re.fullmatch(r'[0-9]{3}[A-Z0-9]',c) for c in codes):
        raise ValueError('incomplete code list')
    prev=json.loads(file.read_text()) if file.exists() else dict(schema=1,base=BASE,days=[])
    out=refresh(prev,codes,datetime.now(TOKYO))
    if out['days'] and out!=prev:
        tmp=file.with_suffix('.tmp')
        tmp.write_text(json.dumps(out,separators=(',',':'),sort_keys=True)+'\n')
        tmp.replace(file)


if __name__=='__main__':
    main()
