from unittest import TestCase
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from archive import step,queue

class Archive(TestCase):
    def test_bound(self):
        with TemporaryDirectory() as d:
            f=Path(d)/'archive.json'
            values=list(queue())[:3]
            def get(row):
                return {'detail':'provisional','joint':True,'units':1000,'primaryTransactions':[[0]]}
            step(f,values,get,lambda _:None,limit=2)
            state=json.loads(f.read_text())
            self.assertEqual(len(state['reports']),2)
            self.assertNotIn('primaryTransactions',state['reports'][values[0][0]])
            step(f,values,get,lambda _:None)
            self.assertEqual(len(json.loads(f.read_text())['reports']),3)
    def test_throttle(self):
        with TemporaryDirectory() as d:
            f=Path(d)/'archive.json'
            step(f,list(queue())[:5],lambda row:{'detail':'rate_limit'},lambda _:None)
            self.assertFalse(json.loads(f.read_text())['reports'])
            self.assertFalse(json.loads(f.read_text())['review'])

