"""Exercise the publication boundary with synthetic data and altered templates."""
from copy import deepcopy
import unittest
from check import render
from cohort import prepare
from directory import Directory
from safety import coverage, validate
from test_check import fixture
from test_cohort import NOTICE, DAY, AWARD
from test_policy import profile, simulate, KEY
from pathlib import Path
from unittest.mock import patch

class SafetyTests(unittest.TestCase):
    def test_outage(self):
        s=dict(sections=dict(phd=250,faculty=99,mphil=110),with_links=296,
               unique_urls=377,url_results={'ok':219},name_matches_including_cvs=124)
        self.assertEqual(coverage(s),[])
        for change in [dict(sections={}),dict(with_links=130),dict(unique_urls=99),
                       dict(url_results={'ok':90}),dict(name_matches_including_cvs=0)]:
            self.assertTrue(coverage(dict(s,**change)))

    def test_clean_update_and_rejections(self):
        original=fixture()
        changes=simulate({KEY:profile()})[1]
        proposed=render(Directory(original),changes,DAY)
        self.assertIn(KEY,validate(original,proposed,DAY))
        for tampered in [proposed+'x',proposed.replace('Another Person','Changed Person'),
                         proposed.replace('anaya.example@ashoka.edu.in','nobody@gmail.com')]:
            with self.assertRaises(ValueError):
                validate(original,tampered,DAY)
        with self.assertRaises(ValueError):
            validate(original,original,DAY)

    def test_education_template(self):
        original=(Path(__file__).resolve().parents[2]/'index.html').read_text()
        with patch('cohort.START',DAY):
            waiting=prepare(original,[[NOTICE,None]],DAY)
            awarded=prepare(waiting,[[NOTICE,AWARD]],DAY)
            self.assertFalse(validate(original,waiting,DAY))
            self.assertFalse(validate(waiting,awarded,DAY))
            with self.assertRaises(ValueError):
                validate(waiting,awarded.replace('class="eyebrow"','class="alien"'),DAY)
            with self.assertRaises(ValueError):
                validate(waiting,original,DAY)
