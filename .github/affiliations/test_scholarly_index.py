"""Use synthetic OpenAlex responses only."""
from email.message import Message
import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import scholarly_index as si


NAME = 'Anaya Example'
PERSON = dict(name=NAME, current=True, last='IIT Bombay')


def author(name=NAME, number=1, institution='Indian Institute of Technology Bombay'):
    return {'id':'https://openalex.org/A'+str(number), 'display_name':name,
            'affiliations':[{'institution':{'display_name':institution},'years':[1998]}]}


def reply(*authors, total=None, depleted=False):
    count = len(authors) if total is None else total
    return 200, {'meta':{'count':count}, 'results':list(authors)}, depleted


class ScholarlyTests(unittest.TestCase):
    def simulate(self, people, *responses):
        with patch.object(si,'_lookup',side_effect=responses) as read, patch.object(si.time,'sleep'):
            results, stats = si.discover(people)
        self.assertEqual(stats['requests'],read.call_count)
        self.assertEqual(stats['eligible'],stats['checked']+stats['unavailable'])
        return results,stats

    def test_query_contains_only_public_names(self):
        person = dict(PERSON,email='private@example.in',home='https://example.in',aliases=['Secret Name'])
        people = {'first':person,'again':dict(name=NAME,current='Other University'),
                  'retained':dict(name='In Memoriam',memorial=True),'bad':dict(name='Bad | Label')}
        with patch.object(si,'_request',return_value=reply(author())) as read:
            results,stats=si.discover(people)
        self.assertEqual(stats['eligible'],3)
        self.assertEqual(stats['labels'],1)
        path=urlsplit(read.call_args.args[0])
        self.assertEqual(path.path,'/authors')
        self.assertEqual(parse_qs(path.query),{'filter':['display_name.search:"Anaya Example"'],
                         'select':['id,display_name,affiliations'],'per_page':['200']})
        self.assertEqual(results,{'first':{'author name','author and institution'},
                                  'again':{'author name'},'bad':{'index unavailable'}})
        self.assertEqual((stats['matched'],stats['with_institution']),(2,1))

    def test_namesakes_include_even_the_person_with_a_different_affiliation(self):
        results,stats=self.simulate({'a':PERSON},reply(author(),author(number=2,institution='Unknown')))
        self.assertEqual(results['a'],{'ambiguous author'})
        self.assertEqual((stats['ambiguous'],stats['matched'],stats['with_institution']),(1,0,0))

    def test_no_surname_substring_or_employer_substring_match(self):
        for candidate in ('Other Example', 'Anaya Example Singh', 'A. Example', 'AnayaExample'):
            results,_=self.simulate({'a':PERSON},reply(author(name=candidate)))
            self.assertEqual(results['a'],{'no author match'})
        results,_=self.simulate({'a':PERSON},reply(author(institution='IIT Bombay Alumni Association')))
        self.assertEqual(results['a'],{'author name'})
        results,_=self.simulate({'a':dict(name='Fictional')},reply(author('Fictional')))
        self.assertEqual(results['a'],{'ambiguous author'})

    def test_truncated_results_are_split_before_accepting_any_match(self):
        other = dict(name='Other Person')
        with patch.object(si,'_PAGE',2):
            people = {'a':PERSON, 'b':other}
            result,stats=self.simulate(people,reply(author(),author(number=2),total=32),
                                      reply(author('Other Person',3)))
            self.assertEqual(result,{'a':{'ambiguous author'},'b':{'author name'}})
            self.assertEqual(stats['requests'],2)
            result,_=self.simulate({'a':PERSON},reply(author(),author('Other Example',2),total=95))
            self.assertEqual(result['a'],{'ambiguous author'})
            result,stats=self.simulate(people,reply(author(),author('Other Person',2),total=95),
                                       reply(author()),reply(author('Other Person',2)))
            self.assertEqual(stats['requests'],3)
            self.assertEqual(stats['matched'],2)

    def test_errors_and_caps_leave_an_explicit_gap(self):
        people = {'a':PERSON,'b':{'name':'Other Person'}}
        with patch.object(si,'_BATCH',1):
            for status in (-1,302,401,403,429,503):
                result,stats=self.simulate(people,(status,None,False))
                self.assertEqual(stats['requests'],1)
                self.assertEqual(stats['unavailable'],2)
                self.assertEqual(stats['rate_limited'],int(status==429))
            _,stats=self.simulate(people,reply(author(),depleted=True))
            self.assertEqual((stats['requests'],stats['rate_limited']),(1,1))
            with patch.object(si,'_MAX_REQUESTS',1):
                _,stats=self.simulate(people,reply())
                self.assertEqual(stats['unavailable'],1)
            with patch.object(si,'_SECONDS',0):
                _,stats=self.simulate(people)
                self.assertEqual((stats['requests'],stats['timed_out']),(0,1))
        for bad in (reply(total=42),reply({}),reply(dict(author(),id='file:///a'))):
            _,stats=self.simulate(people,bad)
            self.assertEqual((stats['errors'],stats['checked']),(1,0))
        with patch.object(si,'_request',side_effect=OSError):
            result,stats=si.discover(people)
            self.assertEqual(stats['errors'],1)
            self.assertTrue(all(v=={'index unavailable'} for v in result.values()))

    def test_transport_has_a_fixed_host_and_never_follows_external_urls(self):
        headers=Message()
        headers['Content-Type']='application/json'
        connection=MagicMock()
        response=connection.getresponse.return_value.__enter__.return_value
        response.headers=headers
        response.getheader.side_effect=lambda key,default: default
        response.status=200
        response.read.return_value=json.dumps(reply()[1]).encode()
        with patch.object(si.reader,'_connect') as secure, \
             patch.object(si.http.client,'HTTPSConnection',return_value=connection):
            self.assertEqual(si._request('/authors',123),reply())
            secure.assert_called_once_with('api.openalex.org',123)
            response.status=302
            self.assertEqual(si._request('/authors',123),(302,None,False))
            response.status=200
            with patch.object(si.reader,'_LIMIT',5):
                self.assertEqual(si._request('/authors',123),(0,None,False))
        self.assertEqual(connection.request.call_count,3)
