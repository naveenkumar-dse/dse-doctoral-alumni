"""RePEc homepage discovery using synthetic public author records."""
import unittest
from unittest.mock import patch

import research_index as ri

INDEX = ri._LETTERS[0]
RID = '/RAS/pex123.htm'
AUTHOR = ri._ROOT + RID
HOME = 'https://sites.google.com/view/anaya-example'
NAME = 'Anaya Example'
LABEL = '<a href="' + RID + '">Example, Anaya</a>'


def page(urls, name=NAME):
    anchors = ''.join(f'<a href="{url}">{url}</a>' for url in urls)
    return (f'<table><tr><td><h1>Details about {name}</h1><table><tr><td>Homepage:</td><td>{anchors}</td></tr>'
            '<tr><td>Affiliation:</td><td><a href="https://other.edu/">https://other.edu/</a></td></tr>'
            '</table>')


def data(link, raw):
    return dict(url=link, html=raw, status='ok')


class ResearchIndexTests(unittest.TestCase):
    def search(self, people, listing=LABEL, body=None, evidence=None):
        def fetch(link):
            if link == INDEX:
                return data(link, listing)
            self.assertEqual(link, AUTHOR)
            return data(link, body if body is not None else page([HOME]))
        with patch.object(ri, '_LETTERS', (INDEX,)), patch.object(ri, 'fetch', side_effect=fetch):
            return ri.discover(people, evidence=evidence)

    def test_profile_without_homepage_is_recorded_once_per_entry(self):
        record = page([]).replace('Affiliation:', 'Workplace:').replace(
            '<a href="https://other.edu/">https://other.edu/</a>',
            '<a href="https://example.edu/">Research Centre</a>, Ashoka University, India')
        people = {'phd': dict(name=NAME, current=True, last='Ashoka University'),
                  'mphil': dict(name=NAME, current='Other University'),
                  'faculty': dict(name=NAME, deceased=True)}
        observations = {}
        found, counts = self.search(people, body=record, evidence=observations)
        self.assertFalse(found)
        self.assertEqual(counts['requests'], 2)
        self.assertEqual(counts['entries_with_links'], 0)
        self.assertEqual(counts['entries_with_profiles'], 2)
        self.assertEqual(counts['entries_with_institution'], 1)
        self.assertEqual(observations, {'phd':{'RePEc author profile', 'RePEc institution matches'},
                                        'mphil':{'RePEc author profile'}})

    def test_recorded_initials_do_not_expand_or_trigger_homepage_adoption(self):
        people = {'a': dict(name='Old Surname', aliases=['EXAMPLE (A. K.)']),
                  'b': dict(name='A. K. Example'), 'c': dict(name='Anaya Kiran Example'),
                  'd': dict(name='Old Name', alias='Example, A.K.')}
        observations = {}
        found, counts = self.search(people, LABEL.replace('Anaya', 'AK'), page([HOME], 'Example, A. K.'),
                                    observations)
        self.assertEqual(observations, {k:{'RePEc author profile'} for k in ('a', 'b', 'd')})
        self.assertEqual(counts['requests'], 2)
        self.assertFalse(found)
        # A normal heading should not promote the link either.
        self.assertFalse(self.search(people, LABEL.replace('Anaya', 'AK'), page([HOME], 'AK Example'))[0])

    def test_ambiguous_author_and_wrong_heading_are_inconclusive(self):
        author = {'a':dict(name=NAME)}
        for listing, body in [(LABEL + LABEL.replace('pex123', 'pex124'), page([HOME])),
                              (LABEL, page([], 'Another Example')),
                              (LABEL, page([], 'Anaya K. Example')),
                              (LABEL, page([]) + '<h1>Details about Other Person</h1>')]:
            obs = {}
            _, counts = self.search(author, listing, body, obs)
            self.assertFalse(obs)
            self.assertEqual(counts['entries_with_profiles'], 0)

    def test_employer_cannot_come_from_citation_or_partial_institution(self):
        person = dict(current='Ashoka University')
        self.assertFalse(ri._workplace(page([]) + '<p>Talk at Ashoka University</p>', person))
        for value in ['Formerly, Ashoka University', 'Ashoka University Press',
                      'Other Ashoka University', 'Ashoka University College']:
            raw = page([]).replace('https://other.edu/', value)
            self.assertFalse(ri._workplace(raw, person))
        self.assertFalse(ri._workplace(page([]).replace('https://other.edu/', 'Ashoka University'),
                                       dict(current=False,last='Ashoka University')))

    def test_shared_query_is_local_and_honours_aliases_and_protection(self):
        inputs = {'phd': dict(name=NAME), 'mphil': dict(name='Anaya Changed', aliases=[NAME]),
                  'alias': dict(name='Old Name', aliases='Anaya Example · Another Person'),
                  'short': dict(name='Example'), 'd': dict(name=NAME, deceased=True),
                  'initial': dict(name='A. Example')}
        links, counts = self.search(inputs, '<a href="/RAS/pxx1.htm">Other, Someone</a>'*500 + LABEL)
        self.assertEqual(links, {'phd':[HOME], 'mphil':[HOME], 'alias':[HOME]})
        self.assertEqual(counts['requests'], 2)
        self.assertEqual(counts['eligible'], 5)
        self.assertEqual(counts['matched'], 3)
        self.assertTrue(all(type(value) is int for value in counts.values()))

    def test_no_unique_identity_no_search(self):
        for listing in ('<a href="https://other.example/pex123.htm">Example, Anaya</a>',
                        '<a href="/RAS/../pex123.htm">Example, Anaya</a>',
                        LABEL + LABEL.replace('pex123','pex124')):
            hits, counts = self.search({'a':dict(name=NAME)}, listing)
            self.assertFalse(hits)
            self.assertEqual(counts['requests'], 1)
        hits, _ = self.search({'a':dict(name=NAME)}, body=page([HOME],'Another Person'))
        self.assertFalse(hits)
        self.assertEqual(self.search({'a':dict(name=NAME,memorial=True)})[1]['requests'], 0)

    def test_only_homepage_links_and_no_sensitive_destinations(self):
        blocked = ['https://www.linkedin.com/in/anaya', 'mailto:anaya@example.net',
                   'https://127.0.0.1/private', 'https://example.org/?token=test',
                   'https://example.org/test.pdf', 'https://user@domain.org/page',
                   'https://ideas.repec.org/test', 'https://www.ashoka.edu.in/']
        hits, _ = self.search({'a':dict(name=NAME)}, body=page(blocked+[HOME,HOME]))
        self.assertEqual(hits, {'a':[HOME]})
        self.assertFalse(ri._homepages(page([HOME]).replace('Homepage:', 'Methods:'),{NAME.lower()}))
        self.assertEqual(ri._homepages(page(['http://anaya.example']),{NAME.lower()}),
                         ['https://anaya.example'])

    def test_temporary_outage_or_rate_limit(self):
        for status, count in [('network',4),('http_429',1)]:
            with patch.object(ri,'fetch',return_value={'status':status}):
                result, stats = ri.discover({'a':dict(name=NAME)})
            self.assertFalse(result)
            self.assertEqual(stats['requests'],count)
        with patch.object(ri,'_SECONDS',0), patch.object(ri,'fetch') as get:
            result, stats = ri.discover({'a':dict(name=NAME)})
            get.assert_not_called()
            self.assertEqual(stats['timed_out'],1)
        with patch.object(ri,'fetch',return_value=data(AUTHOR,LABEL)):
            result, stats = ri.discover({'a':dict(name=NAME)})
            self.assertFalse(result)
            self.assertEqual(stats['indices'],0)

    def test_shared_letter_indices_are_loaded_once(self):
        shared = {'R':'Q', 'Y':'X', 'V':'U'}
        links = ''.join(f'<a href="/RAS/{("default"+shared.get(c,c)+".htm") if c!="A" else ""}#{c}">{c}</a>'
                        for c in ri.ascii_uppercase)
        def response(url):
            self.assertFalse(any(url.endswith('default'+c+'.htm') for c in shared))
            return data(url,links)
        with patch.object(ri,'fetch',side_effect=response):
            _, stats = ri.discover({'a':dict(name=NAME)})
        self.assertEqual(stats['requests'],23)

    def test_request_ceiling(self):
        words = [f"Given{chr(97+i//26)}{chr(97+i%26)}" for i in range(120)]
        people = {w: dict(name=w+' Example') for w in words}
        listing = ''.join(f'<a href="/RAS/pex{i}.htm">Example, {w}</a>' for i,w in enumerate(words))
        def fetch(link):
            if link in ri._LETTERS:
                return data(link, listing if link == INDEX else '<p>Other page</p>')
            i = int(link.rsplit('pex',1)[1][:-4])
            return data(link, page([HOME],words[i]+' Example'))
        with patch.object(ri,'fetch',side_effect=fetch):
            links, report = ri.discover(people)
        self.assertEqual(report['requests'],126)
        self.assertEqual(report['matched'],120)
        self.assertEqual(len(links),100)
