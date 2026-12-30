"""Offline exercises for unresolved entries and dated records."""
import csv
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

from directory import Directory
import followup as f
from test_check import fixture
from test_policy import STAFF, ROLE, NAME, KEY, PERSONAL
from test_public_register import row
from test_search_profiles import SOCIAL

P=dict(name=NAME,current='Ashoka University',role=ROLE)


class FollowupTests(TestCase):
    def test_expanded_register_keeps_ambiguous_identities_out(self):
        with patch.object(f.public_register,'_request',return_value=(200,[row(),row(item='Q110')])) as req:
            hits,stats=f.public_register.discover({KEY:P},expanded=True)
        self.assertFalse(hits)
        self.assertEqual(stats['ambiguous'],1)
        self.assertIn('skos:altLabel',parse_qs(urlsplit(req.call_args.args[0]).query)['query'][0])

    def test_compare_only_after_name_match(self):
        page=f'<h1>{NAME}</h1><p>{ROLE}</p><a href="/resume.pdf">CV</a><a href="{SOCIAL}">LinkedIn</a>'
        signals,links,ids=f.classify(P,dict(url=STAFF,html=page))
        self.assertIn('Appointment wording agrees',signals)
        self.assertEqual(ids,{'anaya-example'})
        self.assertEqual(links,['https://www.ashoka.edu.in/resume.pdf'])
        signals,links,ids=f.classify(P,dict(url=STAFF,html=page.replace(NAME,'Second Scholar')))
        self.assertFalse(links or ids or signals)

    def test_do_not_follow_social_or_external_cv(self):
        page=f'<h1>{NAME}</h1><a href="https://other.edu/a.pdf">CV</a><a href="{SOCIAL}">Profile</a>'
        _,links,_=f.classify(P,dict(url=STAFF,html=page))
        self.assertFalse(links)
        self.assertEqual(f.sources(KEY,P,[SOCIAL,'https://example.com/login',STAFF,STAFF]),[STAFF])

    def test_cv_headers_not_supervision_lists(self):
        text=f'Curriculum Vitae\nDr. {NAME}\n{SOCIAL}\n{ROLE}\nAshoka University'
        flags,links,ids=f.classify(P,dict(url=STAFF+'cv.pdf',pdf_text=text))
        self.assertIn('CV heading',flags)
        self.assertIn('Title mentioned',flags)
        self.assertNotIn('Appointment wording agrees',flags)
        self.assertEqual(ids,{'anaya-example'})
        self.assertFalse(links)
        text='Conference programme\nSpeakers\n'+NAME
        self.assertEqual(f.classify(P,dict(url=STAFF,pdf_text=text))[0],{'Document or staff listing'})

    def test_two_different_references(self):
        labels=f.references_seen(KEY,P,[SOCIAL],{'somebody-else'})
        self.assertIn('References differ',labels)
        self.assertNotIn('Reference agrees',labels)
        self.assertEqual(f.category(labels),'No new documentary match')

    def test_search_is_bounded_and_uses_existing_sources_during_registry_failure(self):
        self.assertEqual(set(f.queue({'a':['a','b'],'c':['c','d']},2)),{'a','c'})
        page=f'<h1>{NAME}</h1><a href="/cv.pdf">CV</a><a href="{SOCIAL}">Social</a>'
        def fetch(url):
            return dict(status='ok',url=url,html=page)
        with patch.object(f.public_register,'discover',side_effect=OSError),patch.object(f,'fetch',side_effect=fetch) as mock:
            flags,stats=f.search({KEY:P},{KEY:[STAFF]},{KEY:{}})
        self.assertEqual(stats['requests'],2)
        self.assertEqual(stats['followed'],1)
        self.assertNotIn(SOCIAL,[c.args[0] for c in mock.call_args_list])
        self.assertIn('Public LinkedIn reference',flags[KEY])

    def test_extra_records_follow_the_baseline_and_cannot_edit_the_site(self):
        d=Directory(fixture())
        original=d.render()
        new='mphil:student'
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with (root/'deeper-search.csv').open('w') as file:
                w=csv.writer(file)
                w.writerow(['Directory ID','Coverage','Publication decision'])
                for k in d.people:w.writerow([k,'No further name match' if k==new else 'Staff list','held'])
            with patch.object(f,'references',side_effect=lambda k,p:{'name':NAME} if k==KEY else {}),\
                 patch.object(f.archive_profiles,'discover',return_value=({KEY:{'DSE award list 2011'}},{})),\
                 patch.object(f.du_roll,'discover',side_effect=OSError),\
                 patch.object(f,'search',return_value=({},{})),patch.dict(f.os.environ,{'GITHUB_STEP_SUMMARY':''}):
                stats=f.report(d,root)
            self.assertEqual((stats['previous_group'],stats['checked'],stats['newly_unmatched']),(1,2,1))
            self.assertEqual(stats['categories']['DSE award list'],1)
            self.assertEqual(stats['services']['roll']['error'],1)
            self.assertFalse(stats['publication_authority'])
            self.assertEqual(d.render(),original)
            self.assertNotIn('@',(root/'followup.csv').read_text())

    def test_baseline_references_bind_id_and_name(self):
        root=Path(__file__).parent
        entries=json.loads((root/'followup_sources.json').read_text())
        self.assertEqual(len(entries),63)
        self.assertFalse(f.references(next(iter(entries)),{'name':'A different person'}))
        for entry in entries.values():
            self.assertTrue(all(f.safe_url(u) and not f.linkedin(u) for u in entry.get('links',[])))
