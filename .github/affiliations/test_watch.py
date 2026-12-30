"""Regression tests for missed moves, concurrent posts and inaccessible sources."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import check
from types import SimpleNamespace
import unittest
from directory import EXTRA, institution
from evidence import Page, source_links
from policy import pair
import watch


class WatchTests(unittest.TestCase):
    def test_visiting_post_with_different_staff_page(self):
        p = dict(name='Test Person', current='Old college', role='Associate Professor',
                 home='https://www.pgdavcollege.in/', staffPage='https://icrier.org/people/example/')
        page = Page('<h1>Ms. Test Person</h1><p>Professor (Visiting)</p>')
        self.assertTrue(watch.title_differs(p, page))
        self.assertIn('staff page at another institution', watch.alerts(p, [], set()))
        p.update(role='Visiting Professor', home='https://icrier.org/')
        self.assertFalse(watch.title_differs(p, page))
        self.assertNotIn('staff page at another institution', watch.alerts(p, [], set()))

    def test_absent_link_and_no_authority_from_roster(self):
        url='https://icrier.org/researchers/'
        people={'a':dict(name='A. B. Person', aliases=['Other Person']),
                'b':dict(name='B. Person'), 'c':dict(name='Memorial Person',deceased=True)}
        page=Page('<a href="/people/example/">Dr AB Person</a><p>Memorial Person</p>')
        data=SimpleNamespace(people=people)
        for dest,expected in [(url,{'a':{'icrier.org'}}),('https://ashoka.edu.in/',{})]:
            facts=watch.AuditFacts()
            watch.compare(facts,data,people,[url],{url:(page,dict(status='ok',url=dest))})
            self.assertEqual(facts.lists,expected)
        self.assertEqual(pair(people['a'],[dict(kind='roster',status='identified')]),('lead only',None))
        self.assertFalse(watch.alerts(people['c'],[],{'icrier.org'}))
        self.assertEqual(watch.names(people['a']),{'abperson','otherperson'})
        self.assertFalse(watch.name_key('Surname'))

    def test_old_official_page_does_not_prove_a_job(self):
        url='https://iegindia.org/researchers/'
        people={n:dict(name=n+' Person', home='https://iegindia.org/', current=True)
                for n in ['First','Second','Third','Missing']}
        data=SimpleNamespace(people=people)
        for n,expected in [(1,set()),(3,{'Missing'})]:
            page=Page(''.join('<h2>'+p['name']+'</h2>' for p in list(people.values())[:n]))
            facts=watch.AuditFacts()
            watch.compare(facts,data,people,[url],{url:(page,dict(status='ok',url=url))})
            self.assertEqual(facts.check_listing,expected)
            self.assertTrue(people['Missing']['current'])
        facts=watch.AuditFacts()
        watch.compare(facts,data,people,[url],{url:(Page(),dict(status='timeout'))})
        self.assertEqual(facts.check_listing,set())

    def test_review_distinguishes_ranks_and_roles(self):
        p=dict(name='New Person',current=True,role='Professor',home='https://www.ashoka.edu.in/')
        for role,different in [('Associate Professor',True),('Professor of Economics',False),
                               ('Emeritus Professor',True),('Professor Emeritus',True),
                               ('Former Professor',False), ('Professor since 2001',False)]:
            self.assertEqual(watch.title_differs(p,Page('<h1>New Person</h1><p>'+role+'</p>')),different)
        other=dict(kind='official',status='identified',url='https://www.iwmi.org/people/example/')
        self.assertIn('named page at another institution', watch.alerts(p,[other],set()))
        self.assertNotIn('named page at another institution', watch.alerts(p,[dict(other,status='name_unconfirmed')],set()))

    def test_roster_links_require_full_name_and_same_institution(self):
        page = Page('<a href="/people/other/">Other Person</a>'
                    '<a href="/people/right/">Dr First Person</a>'
                    '<a href="https://www.iwmi.org/people/another/">First Person</a>')
        self.assertEqual(source_links(page, 'https://icrier.org/researchers/', 'First Person', 'roster'),
                         {'https://icrier.org/people/right/':'roster'})

    def test_roster_catalogue(self):
        self.assertEqual(len(EXTRA['rosters']),len(set(EXTRA['rosters'])))
        for url in EXTRA['rosters']:
            self.assertTrue(watch.roster_org(url),url)
        self.assertEqual(institution('https://www.iwmi.org/people/example/'),'iwmi.org')
        self.assertNotEqual(institution('https://www.cgiar.org/'),'iwmi.org')

    def test_leads_and_missing_evidence_reach_review(self):
        old = dict(name='First Person', current='Old college', home='https://www.pgdavcollege.in/',
                   staffPage='https://icrier.org/people/example/')
        fixed = dict(old, current='ICRIER', home='https://icrier.org/')
        directory = SimpleNamespace(people={'a':old, 'b':fixed, 'c':fixed, 'd':fixed})
        facts = watch.AuditFacts()
        facts.update({key:[] for key in directory.people})
        facts.lists['d'].add('iwmi.org')
        decisions = dict(a='appointment needs review', b='no linked person source',
                         c='two sources match', d='two sources match')
        with TemporaryDirectory() as folder, patch.object(check, 'REPORT', Path(folder)):
            self.assertEqual(check.write_queue(directory, facts, decisions), 3)
            with (Path(folder)/'review.csv').open(encoding='utf-8-sig') as f:
                rows = {row['Directory ID']:row for row in csv.DictReader(f)}
        self.assertEqual(rows['a']['Priority'], '1')
        self.assertEqual(rows['b']['Priority'], '3')
        self.assertNotIn('c', rows)
        self.assertEqual(rows['d']['Check these fields'], 'other staff list')

if __name__=='__main__':
    unittest.main()
