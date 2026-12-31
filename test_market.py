import copy
import unittest
from datetime import datetime
from market import parse_html, refresh, change, completed, check_interval, TOKYO, BASE, UNITS

DAY = "2026-12-30"
NEXT = "2027-01-04"
NOW = datetime(2026,12,30,18,17,tzinfo=TOKYO)
OLD = dict(schema=1,base=BASE,days=[])
CODES = ['000'+str(i) for i in range(5)]
def run(hist=OLD,now=NOW,bad=(),gap=False):
    def read(s,d,alt=False):
        if s[:4] in bad:
            raise ValueError('missing')
        rows={BASE:(96,100),DAY:(101,102)}
        if d>=NEXT:
            rows[NEXT]=(99.5,101)
        if gap: rows.pop(BASE)
        return rows,{}
    return refresh(hist,CODES,now,read,lambda _:None)

class Market(unittest.TestCase):
    def test_completed_and_holidays(self):
        self.assertEqual(completed(NOW.replace(hour=15,minute=29)),BASE)
        self.assertEqual(completed(NOW.replace(day=31)),DAY)
        self.assertEqual(completed(datetime(2027,1,4,6,17,tzinfo=TOKYO)),DAY)
        self.assertEqual(completed(datetime(2027,1,4,18,17,tzinfo=TOKYO)),NEXT)
        for day in (1,2,3):
            self.assertEqual(completed(datetime(2027,1,day,18,17,tzinfo=TOKYO)),DAY)
        self.assertEqual(completed(datetime(2027,1,11,18,17,tzinfo=TOKYO)),'2027-01-08')
        self.assertEqual(completed(datetime(2027,5,6,6,17,tzinfo=TOKYO)),'2027-04-30')

    def test_session_continuity(self):
        check_interval(DAY,NEXT)
        check_interval('2027-01-08','2027-01-12')
        check_interval('2027-04-30','2027-05-06')
        check_interval('2027-12-30','2028-01-04')
        for day in ['2026-12-31','2027-01-01','2027-01-03','2027-01-05']:
            with self.assertRaises(ValueError):
                check_interval(DAY,day)

    def test_missing_first_session_and_recovery(self):
        old = run()
        previous = copy.deepcopy(old)
        when = datetime(2027,1,5,18,17,tzinfo=TOKYO)
        def quote(*args):
            return {BASE:(99,100),DAY:(101,102),'2027-01-05':(103,105)},{}
        with self.assertRaisesRegex(ValueError, '2027-01-04'):
            refresh(old,CODES,when,quote,lambda _:None)
        self.assertEqual(old,previous)
        def backfill(*args):
            return {**quote()[0],NEXT:(104,101)},{}
        fixed = refresh(old,CODES,when,backfill,lambda _:None)
        self.assertEqual([d['d'] for d in fixed['days']],[DAY,NEXT,'2027-01-05'])
        self.assertEqual(fixed['days'][0],previous['days'][0])
        self.assertEqual(fixed['days'][1]['ix'],change((101,102),(104,101)))
        self.assertEqual(fixed['days'][2]['ix'],change((104,101),(103,105)))
    def test_split_guard(self):
        self.assertEqual(change((100,100),(50,51),2),[0,UNITS//50,2])
        self.assertIsNone(change((100,100),(50,51)))
        self.assertIsNone(change((100,100),None))
    def test_html(self):
        h='<table><tr><th>2026/12/30</th><td><span>1,134.5</span></td><td>1,200</td><td>1,099</td><td>1,171.5</td></tr></table>'
        self.assertEqual(parse_html(h,DAY)[0][DAY],(1134.5,1171.5))
        self.assertFalse(parse_html(h,BASE)[0])
        self.assertFalse(parse_html(h.replace('1,200','1,100'),DAY)[0])
    def test_rollover_and_retry(self):
        hist = run(bad=CODES[:1])
        self.assertNotIn(CODES[0],hist['days'][0]['s'])
        patched=run(hist,now=NOW.replace(day=31,hour=6))
        self.assertEqual(len(patched['days'][0]['s']),5)
        self.assertEqual(run(patched),patched)
        self.assertEqual(run(patched,datetime(2027,1,4,18,17,tzinfo=TOKYO))['days'][-1]['prev'],DAY)
    def test_no_advance_when_unverified(self):
        old=copy.deepcopy(OLD)
        with self.assertRaises(ValueError):run(old,bad=CODES[:2])
        with self.assertRaises(ValueError):run(old,gap=True)
        self.assertEqual(old,OLD)

    def test_halt_and_recovery(self):
        hist = run(bad=CODES[:1])
        def gap(symbol,end,*args):
            bars={BASE:(96,100),NEXT:(101,105)}
            if not symbol.startswith(CODES[0]):
                bars[DAY]=(100,102)
            return bars,{}
        days=refresh(hist,CODES,datetime(2027,1,4,18,17,tzinfo=TOKYO),gap,lambda _:None)['days']
        self.assertNotIn(CODES[0], days[0]['s'])
        self.assertEqual(days[1]['ref'][CODES[0]],BASE)
        self.assertEqual(days[1]['s'][CODES[0]],[UNITS//100,UNITS//20])

    def test_partial_refresh_cannot_pass_as_live(self):
        hist=run()
        with self.assertRaises(ValueError):
            run(hist,now=NOW.replace(day=31,hour=6),bad=CODES[:2])

    def test_short_history_dates(self):
        h='<table><tr><th>12/30</th><td>1,699.5</td><td>1,699.5</td><td>1,667.0</td><td>1,681.0</td></tr></table>'
        self.assertFalse(parse_html(h,NEXT)[0])
        self.assertEqual(parse_html(h,NEXT,True)[0][DAY],(1699.5,1681.0))
        self.assertFalse(parse_html(h,'2027-10-01',True)[0])

    def test_overlap_rejects_different_price_basis(self):
        from market import acquire
        def source(symbol,end,fallback=0):
            bars={BASE:(100,100)}
            if fallback==2:
                bars={BASE:(50,50),DAY:(51,53)}
            if fallback==1:
                bars[DAY]=(102,106)
            return bars,{}
        bars,_=acquire('1234.T',DAY,{BASE,DAY},source)
        self.assertEqual(bars[DAY][1],106)
