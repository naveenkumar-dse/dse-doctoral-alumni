"""Check that a viva is never counted as a degree and a later award removes the notice."""
from datetime import date
from unittest.mock import patch
from pathlib import Path
import unittest
from directory import Directory
from cohort import existing, select, prepare, notice_valid
from reader import department_url

DAY=date(2026,10,31)
NOTICE=dict(degree='phd',name='Anaya Example',thesis='Agricultural credit in a synthetic economy',
            date=DAY.isoformat(),listings=2,dse_url='http://econdse.org/wp-content/uploads/Exam-Example.pdf')
AWARD=dict(degree='phd',name=NOTICE['name'],thesis=NOTICE['thesis'],supervisor='Ram Singh',batch=2026,
           number=103,du_url='https://duls.du.ac.in/duls/sites/default/files/2026/Economics.pdf#page=1')

class CohortTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html=(Path(__file__).resolve().parents[2]/'index.html').read_text()

    def setUp(self):
        first=patch('cohort.START',date(2026,1,1))
        first.start()
        self.addCleanup(first.stop)

    def test_earlier_convocation_cannot_confirm_later_viva(self):
        self.assertFalse(select(Directory(self.html),[NOTICE],[dict(AWARD,number=102)],DAY)[0])

    def test_notice_then_award(self):
        d=Directory(self.html)
        plan,_=select(d,[NOTICE],[],DAY)
        self.assertEqual(plan,[[NOTICE,None]])
        waiting=prepare(self.html,plan,DAY)
        self.assertEqual(Directory(waiting).people,d.people)
        self.assertIn(NOTICE,existing(waiting))
        plan,_=select(Directory(waiting),[],[AWARD],DAY)
        awarded=prepare(waiting,plan,DAY)
        self.assertNotIn(NOTICE,existing(awarded))
        self.assertEqual(len(Directory(awarded).people),len(d.people)+1)
        self.assertFalse(select(Directory(awarded),[NOTICE],[AWARD],DAY)[0])

    def test_single_source_or_disagreement(self):
        self.assertFalse(select(Directory(self.html),[dict(NOTICE,listings=1)],[],DAY)[0])
        for delta in [dict(thesis='A different dissertation'),dict(name='Another Person'),
                      dict(supervisor='Unknown Advisor'),dict(du_url=NOTICE['dse_url'])]:
            self.assertFalse(select(Directory(self.html),[NOTICE],[dict(AWARD,**delta)],DAY)[0])

    def test_no_hidden_markup_or_endpoints(self):
        for url in ['http://localhost/test.pdf','http://econdse.org/admin',
                    'http://econdse.org/wp-content/uploads/../item.pdf',NOTICE['dse_url']+'?id=10']:
            self.assertFalse(department_url(url))
        for delta in [dict(name='<markup>'),dict(thesis='Unsafe </script> value'),dict(date='2026-13-25')]:
            self.assertFalse(notice_valid(dict(NOTICE,**delta),DAY))

    def test_mphil_award_needs_both_sources(self):
        n=dict(NOTICE,degree='mphil')
        a=dict(AWARD,degree='mphil')
        plan,_=select(Directory(self.html),[n],[a],DAY)
        page=prepare(self.html,plan,DAY)
        person=Directory(page).people['mphil:anaya-example']
        self.assertEqual(person['awardLinks'],[n['dse_url'],a['du_url']])
        self.assertIn('p.awardLinks?.[i]',page)
        self.assertFalse(select(Directory(self.html),[n],[AWARD],DAY)[0][0][1])

    def test_mphil_notice_is_separate(self):
        n=dict(NOTICE,degree='mphil')
        page=prepare(self.html,[[n,None]],DAY)
        self.assertIn(n,existing(page))
        self.assertEqual(Directory(page).people,Directory(self.html).people)
