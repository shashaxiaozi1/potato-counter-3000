import copy
import unittest
from datetime import datetime
from market import parse_html, refresh, change, completed, TOKYO, BASE, UNITS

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
