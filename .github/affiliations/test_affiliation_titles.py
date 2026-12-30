"""Synthetic pages for two appointments whose wording must remain intact."""
import json
import unittest

from directory import ORG
from evidence import Page, analyse
from policy import pair, edit

NAME = 'Anaya Example'
PERSONAL = 'https://anaya-example.github.io/about/'
VISITING = 'Visiting Professor'
REGIONAL = 'Regional Researcher, Economics and Impact Assessment'
TEAM = ('<h2>Regional Researcher</h2><h2>Research team</h2>'
        '<p>Water, growth and inclusion &gt; Economics and impact assessment</p>')


def profile(host, role):
    return dict(name=NAME, current=ORG[host]['name'], role=role, home=ORG[host]['home'])


def read(p, body, host='', name=NAME):
    kind = 'official' if host else 'personal'
    url = f'https://{host}/people/anaya-example/' if host else PERSONAL
    page = Page(f'<h1>Ms. {name}</h1>{body}')
    data = analyse(p, kind, url, page, {'url':url})
    return dict(data, status='identified' if data['match'] else 'name_unconfirmed',
                anchor=kind=='personal')


class TitleTests(unittest.TestCase):
    def test_visiting_label_confirms_only_the_same_appointment(self):
        for p in [profile('icrier.org', VISITING), profile('icrier.org', 'Professor'),
                  profile('ashoka.edu.in', VISITING), dict(profile('icrier.org', VISITING), serving=True)]:
            a = read(p, '<p>I am currently a Visiting Professor at ICRIER.</p>')
            b = read(p, '<p>Professor (Visiting)</p>', 'icrier.org')
            self.assertEqual(b['role'], VISITING)
            self.assertIsNone(pair(p, [b])[1])
            if p == profile('icrier.org', VISITING):
                self.assertEqual(pair(p, [a,b])[0], 'two sources agree')
                result, _ = edit('mphil:synthetic', p, [a,b], {'India'})
                self.assertEqual(result['role'], VISITING)
            else:
                self.assertIsNone(pair(p, [a,b])[1])

    def test_complete_research_title_or_exact_team_only(self):
        p = profile('iwmi.org', REGIONAL)
        a = read(p, f'<p>I am a {REGIONAL} at IWMI.</p>')
        for body in [TEAM, f'<p>{REGIONAL}</p>']:
            b = read(p, body, 'iwmi.org')
            self.assertEqual((b['org'], b['role']), ('iwmi.org', REGIONAL))
            self.assertEqual(pair(p, [a,b])[0], 'two sources agree')
            self.assertIsNone(pair(p, [b])[1])
            self.assertIsNone(pair(p, [a,dict(b,kind='roster')])[1])
            self.assertIsNone(pair(p, [a,read(p, body, 'iwmi.org', 'Another Example')])[1])
        for body in ['<h2>Regional Researcher</h2>', TEAM.replace('Research team','Research interests'),
                     TEAM.replace('inclusion', 'management'), TEAM.replace('assessment','modelling'),
                     f'<p>{REGIONAL} and Senior Fellow</p>']:
            self.assertFalse(read(p, body, 'iwmi.org')['role'])
        self.assertFalse(read(p, TEAM, 'icrier.org')['role'])

    def test_history_and_simultaneous_posts_require_review(self):
        p = profile('icrier.org', VISITING)
        official = read(p, '<p>Professor (Visiting)</p>', 'icrier.org')
        for text in ['Former Visiting Professor at ICRIER', 'I was a Visiting Professor at ICRIER',
                     'I am a Visiting Professor at ICRIER',
                     'I am currently a Visiting Professor at ICRIER until 2027',
                     'I am currently a Visiting Professor at ICRIER and Professor at Ashoka University']:
            self.assertFalse(read(p, f'<p>{text}</p>')['role'])
        for extra in ['On leave', 'Professor', 'Director of a centre', '2018 – 2021',
                      'I am a Professor at Ashoka University.', 'Visiting Professor at another university']:
            a = read(p, f'<p>Current appointment: Visiting Professor at ICRIER.</p><p>{extra}</p>')
            self.assertIsNone(pair(p, [a,official])[1], extra)
        self.assertTrue(read(p, '<p>Professor</p>', 'icrier.org')['concern'])

    def test_offline_proof_cannot_replace_or_simplify_specialised_roles(self):
        p = profile('icrier.org', 'Professor')
        proof = [read(p, '<p>I am currently a Visiting Professor at ICRIER.</p>'),
                 read(p, '<p>Professor (Visiting)</p>', 'icrier.org')]
        self.assertIsNone(edit('mphil:synthetic', p, proof, {'India'})[0])
        for host, role in [('icrier.org', VISITING), ('iwmi.org', REGIONAL)]:
            p = profile(host, role)
            proof = [read(p, f'<p>I am an Economist at {p["current"]}.</p>'),
                     read(p, '<p>Economist</p>', host)]
            self.assertEqual(edit('mphil:synthetic', p, proof, {'India'})[1],
                             'preserve detailed job title')

    def test_structured_evidence_must_be_unambiguous(self):
        p = profile('iwmi.org', REGIONAL)
        data = {'@type':'Person', 'name':NAME, 'worksFor':{'name':p['current']}, 'jobTitle':REGIONAL}
        def structured(item):
            return read(p, f'<script type="application/ld+json">{json.dumps(item)}</script>', 'iwmi.org')
        b = structured(data)
        self.assertEqual(b['role'], REGIONAL)
        self.assertFalse(b['concern'])
        self.assertFalse(structured(dict(data,jobTitle='Regional Researcher'))['org'])
        self.assertTrue(structured(dict(data,worksFor=[p['current'], 'Other institution']))['concern'])
        self.assertTrue(structured(dict(data,worksFor='Ashoka University'))['concern'])


if __name__ == '__main__':
    unittest.main()
