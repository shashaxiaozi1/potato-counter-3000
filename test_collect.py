import json
import os
from pathlib import Path
from datetime import date,datetime
from unittest import TestCase, mock
from tempfile import TemporaryDirectory
from collect import collect, normalize, JST, WATCH, ROOT, fetch, save

DAY=date(2026,12,29)
def filing(docID='S100ZDOT', **changes):
    d=dict(docID=docID,docTypeCode='350',edinetCode='E36104',issuerEdinetCode='E03516',
           secCode='99990',withdrawalStatus='0',disclosureStatus='0',pdfFlag='1',
           docDescription='変更報告書',submitDateTime='2026-12-29 15:40')
    d.update(changes)
    return d
def body(d,*docs):
    return {'metadata':{'parameter':{'date':d.isoformat()},'resultset':{'count':len(docs)},
                        'status':'200'},'results':list(docs)}
def run(at,root,request=body):
    return collect(datetime.fromisoformat(at).replace(tzinfo=JST),root,request,lambda _:None)

class Check(TestCase):
    def test_roster(self):
        self.assertEqual(len(set(WATCH.values())),29)
        self.assertEqual(len(WATCH),31)
        self.assertEqual(WATCH['E31250'],'Wellington')
        self.assertEqual(WATCH['E35979'],'Berkshire')
        self.assertEqual(WATCH['E32101'],'UGS')
        self.assertEqual(WATCH['E38649'],'Swiss-Asia')
        self.assertEqual(WATCH['E34576'],'Global Alpha')
        self.assertEqual(WATCH['E41402'],WATCH['E34566'])
        self.assertEqual(WATCH['E39237'],WATCH['E08827'])
    def test_public_identifiers(self):
        filers={'E09662':'Orbis','E39665':'Zennor','E35943':'GMO','E34138':'ValueAct',
                'E35393':'City Index Eleventh','E40155':'fundnote','E40713':'Axium'}
        batch=[filing('S1000%03d'%i,edinetCode=code)for i,code in enumerate(filers)]
        result=normalize(DAY,body(DAY,*batch))
        self.assertEqual({v['filer']:v['institution']for v in result['candidates']},filers)
        self.assertTrue(all(v['match']=='code'for v in result['candidates']))
        candidates=['オービス・インベストメント・マネジメント・リミテッド',
                    'Zennor Asset Management LLP', 'Grantham, Mayo, Van Otterloo & Co. LLC',
                    'GMOインターネットグループ株式会社']
        batch=[filing('S1001%03d'%i,edinetCode='E99999',filerName=n)for i,n in enumerate(candidates)]
        result=normalize(DAY,body(DAY,*batch))
        self.assertEqual([v['institution']for v in result['candidates']],['Orbis','Zennor','GMO'])
        self.assertTrue(all(v['match']=='name-review'for v in result['candidates']))
        self.assertEqual(len(result['otherFilers']),1)
    def test_issuer_not_submitter_and_filter(self):
        r=normalize(DAY,body(DAY,filing(),filing('S1000001',docTypeCode='030',docDescription='有価証券届出書'),
                              filing('S1000002',edinetCode='E00001')))
        self.assertEqual(r['largeReportCount'],2)
        self.assertEqual(len(r['candidates']),1)
        self.assertEqual(r['candidates'][0]['issuer'],'E03516')
        self.assertNotIn('99990',json.dumps(r))
    def test_duplicate_snapshot_is_rejected(self):
        with self.assertRaises(ValueError): normalize(DAY,body(DAY,filing(),filing()))
    def test_wellington_filer_and_name_review(self):
        docs = [filing('S1000001', edinetCode='E31250', docDescription='変更報告書（特例対象株券等）'),
                filing('S1000002', edinetCode='E00000', filerName='ウエリントン・マネージメント・カンパニー'),
                filing('S1000003', edinetCode='E00002', filerName='Wellington Management Company LLP')]
        result = normalize(DAY, body(DAY, *docs))
        self.assertEqual([(v['institution'],v['match']) for v in result['candidates']],
                         [('Wellington','code'),('Wellington','name-review'),('Wellington','name-review')])
    def test_check_name(self):
        x=normalize(DAY,body(DAY,filing(edinetCode='E00000',filerName='３Ｄ　Ｉｎｖｅｓｔｍｅｎｔ　Ｐａｒｔｎｅｒｓ')))
        self.assertEqual(x['candidates'][0]['match'],'name-review')
    def test_corrections_and_withdrawal(self):
        rows=normalize(DAY,body(DAY,filing(withdrawalStatus='2',edinetCode=None,docTypeCode=None),
            filing('S1000002',disclosureStatus='2'),filing('S1000003',parentDocID='S100ZDOT',docTypeCode='360')))
        self.assertEqual(len(rows['visibilityChecks']),2)
        self.assertEqual(rows['candidates'][0]['form'],'correction')
        self.assertEqual(rows['candidates'][0]['parentDocID'],'S100ZDOT')
    def test_delayed_across_year_and_backfill(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            run('2027-01-01T03:00',root)
            a=json.loads((root/'latest.json').read_text())
            self.assertEqual(a['through'],'2026-12-31')
            run('2027-01-08T19:00',root)
            self.assertEqual(len(list((root/'days').glob('*.json'))),11)
    def test_stale_or_truncated(self):
        with self.assertRaises(ValueError):normalize(date(2026,12,30),body(DAY))
        b=body(DAY,filing());b['results']=[]
        with self.assertRaises(ValueError):normalize(DAY,b)
    def test_no_advancement_on_error(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); run('2026-12-29T19:00',root)
            state=(root/'latest.json').read_bytes()
            with self.assertRaises(ValueError):run('2026-12-30T20:00',root,lambda d:body(DAY))
            self.assertEqual(state,(root/'latest.json').read_bytes())
    def test_secret_is_required_and_never_written(self):
        with mock.patch.dict(os.environ,{},clear=True):
            with self.assertRaises(ValueError):fetch(DAY)
            with TemporaryDirectory() as tmp:
                os.environ['EDINET_API_KEY']='synthetic-do-not-store'
                with self.assertRaises(ValueError):save(Path(tmp)/'t.json',{'x':'synthetic-do-not-store'})
                self.assertFalse(list(Path(tmp).iterdir()))
