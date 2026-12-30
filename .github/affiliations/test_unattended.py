"""Exercise the scheduled path with local source pages, simulated dates and no write credentials."""
import base64
from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import cadence
import check
import deployment
from directory import Directory, EXTRA, ORG
from evidence import Page
from policy import decide, edit
import scan
from test_check import fixture
from test_policy import KEY, PERSONAL, STAFF, OLD, NAME, ROLE, MAIL, evidence, profile


LIST='https://www.ashoka.edu.in/department/department-of-economics/'
MOVED='https://www.ashoka.edu.in/people/old-profile/'

def item(current=False):
    d=Directory(fixture())
    if current:
        d.people[KEY].update(home=ORG['ashoka.edu.in']['home'], last='Ashoka University',
                             role=ROLE,email=MAIL,staffPage=MOVED,profile=['Faculty',MOVED])
    return Directory(d.render())


def collect(d, removal='http_404', second_mail=MAIL, title=ROLE, replay=False):
    pages={
        PERSONAL:f'<h1>{NAME}</h1><p>I am an {ROLE} at Ashoka University.</p><p>{MAIL}</p>',
        LIST:f'<a href="{STAFF}">{NAME}</a>',
        STAFF:f'<h1>{NAME}</h1><p>{title}</p><p>Sonipat, India</p><p>{second_mail}</p>'}
    def result(url):
        status='ok' if url in pages else removal
        return Page(pages.get(url,'')),dict(url=url,status=status,permanent=False)
    with patch.dict(EXTRA,{'rosters':[LIST]}),patch.object(scan,'get',side_effect=result),patch.object(scan,'sleep'):
        return scan.collect(d,[KEY],replay=replay)[0]


class UnattendedTests(unittest.TestCase):
    def test_staff_discovery_needs_an_independent_job_and_address(self):
        d=item()
        for options in ({'title':'Professor'},{'second_mail':''},{'second_mail':'another@ashoka.edu.in'}):
            self.assertFalse(decide(d,collect(d,**options))[1])
        approved=decide(d,collect(d))[1]
        self.assertEqual(approved[KEY]['fields']['staffPage'],STAFF)
        self.assertEqual(approved,decide(d,collect(d,replay=True))[1])
        del d.people[KEY]['academicSite']
        self.assertFalse(decide(d,collect(d))[1])

    def test_dead_staff_link_repaired_only_on_removal(self):
        d=item(current=True)
        for status in ('timeout','network','http_403','robots','ok'):
            self.assertFalse(decide(d,collect(d,status))[1],status)
        for status in ('http_404','http_410'):
            rows=collect(d,status)
            changes=decide(d,rows)[1]
            self.assertEqual(changes[KEY]['fields']['staffPage'],STAFF)
            self.assertEqual(changes[KEY]['fields']['profile'][1],STAFF)
            result={}
            with patch.dict(os.environ,{'EXPECTED_DIGEST':json.dumps(check.approvals(d,changes)),
                                        'CANDIDATE_KEYS':json.dumps([KEY])}), \
                 patch.object(check,'outputs',side_effect=lambda **vals:result.update(vals)), \
                 patch.object(check,'collect',return_value=(rows,{},1)),patch('builtins.print'):
                check.reproduce(d)
                proof=json.loads(base64.b64decode(result['proof']))
                self.assertEqual(check.verified_proof(d,[KEY],proof),changes)
                proof[KEY][-1]['status']='timeout'
                with self.assertRaises(ValueError):
                    check.verified_proof(d,[KEY],proof)

    def test_new_personal_site_needs_stored_address_and_same_job(self):
        p=item(current=True).people[KEY]
        del p['academicSite']
        p['staffPage']=STAFF
        personal,office=evidence()
        personal['anchor']=False
        office['anchor']=True
        self.assertEqual(edit(KEY,p,(personal,office),{'India'})[0]['academicSite'],PERSONAL)
        for changed in (dict(email=''),dict(role='Assistant Professor'),dict(website=OLD)):
            out,_=edit(KEY,dict(p,**changed),(personal,office),{'India'})
            self.assertNotIn('academicSite',out or {})

    def test_missed_dates_and_follow_up_limit(self):
        env=dict(GITHUB_EVENT_NAME='schedule',GITHUB_RUN_ID='105',PUBLISHED='false',RETRY='true',
                 PROFILES='459',WITH_LINKS='300',MATCHES='130',CANDIDATES='0')
        with TemporaryDirectory() as tmp,patch.object(cadence,'STATE',Path(tmp)/'receipt.json'), \
             patch.dict(os.environ,env),patch.object(cadence,'today_ist') as day:
            for offset in [8,9,10]:
                day.return_value=cadence.START+timedelta(days=offset)
                self.assertTrue(cadence.should_run())
                cadence.record()
                self.assertFalse(cadence.should_run())
            self.assertEqual(cadence.previous()['follow_ups'],2)
            day.return_value=cadence.START+timedelta(days=11)
            self.assertFalse(cadence.should_run())
            day.return_value=cadence.START+timedelta(days=30)
            self.assertTrue(cadence.should_run())
            os.environ['RETRY']='false'
            cadence.record()
            self.assertEqual(cadence.previous()['follow_ups'],0)
            day.return_value+=timedelta(days=1)
            self.assertFalse(cadence.should_run())
            os.environ['GITHUB_EVENT_NAME']='workflow_dispatch'
            self.assertTrue(cadence.should_run())
            with self.assertRaises(ValueError):
                cadence.record()

    def test_rebuild_requires_failed_live_checks_and_exact_bot_commit(self):
        day=cadence.START+timedelta(days=1)
        receipt=dict(checked_on=cadence.START.isoformat(),published=True)
        self.assertFalse(deployment.eligible(dict(receipt,published=False),day))
        self.assertFalse(deployment.eligible(receipt,day+timedelta(days=29)))
        env=dict(GITHUB_EVENT_NAME='schedule',GITHUB_REF='refs/heads/main',GITHUB_SHA='abc',
                 GITHUB_REPOSITORY=deployment.REPO)
        msg='abc\n41898282+github-actions[bot]@users.noreply.github.com\nUpdate verified DSE directory records\n'
        with patch.dict(os.environ,env),patch.object(deployment,'previous',return_value=receipt), \
             patch.object(deployment,'today_ist',return_value=day),patch.object(deployment.time,'sleep'), \
             patch.object(deployment.subprocess,'check_output',return_value=msg) as git, \
             patch.object(deployment,'matches',side_effect=[True,False,True,False,False]):
            self.assertFalse(deployment.pending())
            self.assertFalse(deployment.pending())
            self.assertTrue(deployment.pending())
            git.return_value=msg.replace('abc','def')
            self.assertFalse(deployment.pending())
            os.environ['GITHUB_EVENT_NAME']='workflow_dispatch'
            self.assertFalse(deployment.pending())
