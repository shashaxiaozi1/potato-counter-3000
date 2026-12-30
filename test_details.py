import json
from unittest import TestCase
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime
from test_collect import DAY,body,filing
from collect import collect,JST
from details import read_fields,read_pdf
HEAD="""提出書類(E00001)
【報告義務発生日】 令和8年11月19日
証券コード 123A
保有株券等の数（総数）
   AB   1,000
上記提出者の株券等保有割合（％）
    5.10
直前の報告書に記載された
  4.09
株券等保有割合（％）
最近60日間
2026年11月10日 普通株式 2,100 0.02 市場内 取得
2026年11月18日 株券 560 0.01 市場外 処分 2,980
"""
class Validation(TestCase):
    def test_primary(self):
        r=read_fields(HEAD,'E00001')
        self.assertEqual((r['ratio'],r['units'],r['previous']),(5.1,1000,4.09))
        self.assertEqual((r['code'],r['duty']),('123A','2026-11-19'))
        self.assertEqual(r['primaryTransactions'][-1],['2026-11-18',-560,'外',2980])
    def test_reject_wrong(self):
        self.assertNotIn('ratio',read_fields(HEAD,'E00002'))
        self.assertNotIn('ratio',read_pdf(b'error','E00001'))
    def test_joint_incomplete(self):
        self.assertNotIn('ratio',read_fields(HEAD+'共同保有における','E00001'))
    def test_joint(self):
        r=read_fields(HEAD+"""共同保有者の株券
保有株券等の数（総数） AB 2,100
上記提出者の株券等保有割合（％） 10.71
共同保有における
合計 2,100 10.71
""",'E00001')
        self.assertEqual([r['primaryRatio'],r['ratio'],r['units']],[5.1,10.71,2100])
    def test_feed(self):
        with TemporaryDirectory() as td:
            now=datetime(2026,12,29,19,tzinfo=JST)
            def run(d):
                collect(now,Path(td),lambda day:body(day,d),lambda _:None,lambda r:dict(ratio=5.1))
                return json.loads((Path(td)/'feed.json').read_text())
            data=run(filing())
            self.assertEqual(data['items'][0]['ratio'],5.1)
            data=run(filing(withdrawalStatus='2'))
            self.assertTrue(data['items'][0]['status'])
            self.assertNotIn('ratio',data['items'][0])

    def test_busy_and_closed_dates(self):
        with TemporaryDirectory() as td:
            collect(datetime(2027,1,4,20,tzinfo=JST),Path(td),body,lambda _:None)
            r=json.loads((Path(td)/'feed.json').read_text())
            self.assertEqual(r['checks'],['2027-01-04'])
            self.assertEqual(len(r['closed']),6)
    def test_even_rare_publications_on_closed_dates_retained(self):
        with TemporaryDirectory() as td:
            collect(datetime(2026,12,29,20,tzinfo=JST),Path(td),lambda d:body(d,filing()),lambda _:None)
            r=json.loads((Path(td)/'feed.json').read_text())
            self.assertEqual(len(r['items']),1)
            self.assertFalse(r['closed'])
