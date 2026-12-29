"""Exercise all three jobs offline on a miniature directory and check the real data format."""
import json
import os
import unittest
import tempfile
from pathlib import Path
from datetime import date
from unittest.mock import patch
from collections import Counter
import check
from cadence import due, START
from datetime import timedelta
from directory import Directory, json_line, EXTRA, ORG
from test_policy import profile, evidence, KEY, STAFF, MAIL
from reader import safe_url


def fixture():
    return '\n'.join([
        'Last updated <time datetime="2023-01-01">1 January 2023</time>',
        'const data='+json_line([dict(profile(),id='fictional')])+';',
        'const register={"people":[{"name":"Another Person","slug":"another"}]};',
        ' const students=[{"id":"student","name":"Student Example"}];',
        "const points={'India':[1,2]};"])


class JobTests(unittest.TestCase):
    def test_schedule(self):
        dates=[START+timedelta(days=i) for i in range(-1,92)]
        visits=[]
        for day in dates:
            if due(day,visits[-1] if visits else None):
                visits.append(day)
        self.assertTrue(due(START+timedelta(days=2)))
        self.assertFalse(due(START+timedelta(days=3)))
        self.assertFalse(due(START+timedelta(days=2),START))
        self.assertEqual([str(d) for d in visits],
                         ['2026-12-31','2027-01-30','2027-03-01','2027-03-31'])
        self.assertFalse(due(START,START))
        self.assertTrue(due(date(2027,1,30),START))
        self.assertTrue(all(due(START+timedelta(days=i*30)) for i in range(200)))

    def test_real_directory(self):
        raw=(Path(__file__).resolve().parents[2]/'index.html').read_text(encoding='utf-8')
        d=Directory(raw)
        self.assertEqual(d.render(),raw)
        self.assertLessEqual(set(EXTRA['profiles'])|set(EXTRA['review_only']),set(d.people))
        self.assertIn('India',d.countries)
        self.assertTrue(all(safe_url(v['home']) and v['home'].startswith('https://') for v in ORG.values()))
        for k,batch in check.inputs(d,d.people).items():
            self.assertIsInstance(batch,dict)
            self.assertIn(k,d.people)

    def test_full_pipeline(self):
        d=Directory(fixture())
        empty={k:[] for k in d.people}
        audit=({**empty,KEY:evidence()},Counter(ok=2),0)
        confirm=({KEY:evidence()},Counter(ok=2),0)
        with tempfile.TemporaryDirectory() as tmp:
            site=Path(tmp)/'index.html'
            log=Path(tmp)/'changes.jsonl'
            site.write_text(fixture())
            result={}
            with patch.multiple(check,SITE=site,LOG=log,REPORT=Path(tmp)), \
                    patch.object(check,'collect',side_effect=[audit,confirm]), \
                    patch.object(check,'outputs',side_effect=lambda **kv:result.update(kv)), \
                    patch.dict(os.environ,{'GITHUB_RUN_ID':'1','GITHUB_STEP_SUMMARY':''}), \
                    patch('builtins.print'):
                check.audit(d)
                self.assertEqual(site.read_text(),fixture())
                self.assertNotIn(MAIL,(Path(tmp)/'profiles.csv').read_text())
                os.environ.update(CANDIDATE_KEYS=result['keys'],EXPECTED_DIGEST=result['digest'])
                check.reproduce(d)
                self.assertFalse(log.exists())
                os.environ['CONFIRMED_PROOF']=result['proof']
                check.prepare(d)
                after=Directory(site.read_text())
                self.assertEqual(after.people[KEY]['last'],'Ashoka University')
                self.assertEqual(after.people[KEY]['email'],MAIL)
                self.assertEqual(after.people[KEY]['staffPage'],STAFF)
                self.assertNotIn(MAIL,log.read_text())
                self.assertIn(STAFF,log.read_text())
                for k in set(d.people)-{KEY}:
                    self.assertEqual(after.people[k],Directory(fixture()).people[k])

    def test_refuse_changed_evidence_and_wrong_fields(self):
        directory=Directory(fixture())
        with patch.dict(os.environ,{'EXPECTED_DIGEST':'other'}):
            with self.assertRaises(ValueError):
                check.verify(directory,[KEY],{KEY:{'fields':{'email':MAIL}}})
        for field in ['name','year','thesis','supervisor','photo','career','slug','rank']:
            with self.assertRaises(ValueError):
                check.render(directory,{KEY:{'fields':{field:'replacement'}}},date.today())
        self.assertEqual(directory.render(),fixture())

    def test_disputed_group_does_not_block_another(self):
        d=Directory(fixture())
        original={KEY:{'fields':{'role':'Professor'}},
                  'mphil:student':{'fields':{'role':'Economist'}}}
        expected=check.approvals(d,original)
        self.assertEqual(check.unchanged_groups(d,original,expected),sorted(original))
        original[KEY]['fields']['role']='Lecturer'
        self.assertEqual(check.unchanged_groups(d,original,expected),['mphil:student'])
        del original[KEY]
        self.assertEqual(check.unchanged_groups(d,original,expected),['mphil:student'])

    def test_credible_lead_is_visible_without_contact_data(self):
        d=Directory(fixture())
        facts={k:[] for k in d.people}
        facts[KEY]=[evidence()[1]]
        decisions,changes=check.decide(d,facts)
        self.assertFalse(changes)
        with tempfile.TemporaryDirectory() as tmp, patch.object(check,'REPORT',Path(tmp)):
            self.assertEqual(check.write_queue(d,facts,decisions),1)
            text=(Path(tmp)/'review.csv').read_text()
            self.assertIn('institution',text)
            self.assertIn('work email',text)
            self.assertNotIn(MAIL,text)
            self.assertNotIn(STAFF,text)

    def test_report_cell(self):
        self.assertEqual(check.safe_cell(' =1+1'),"'=1+1")
        self.assertEqual(check.safe_cell(' a\nb '),'a b')
