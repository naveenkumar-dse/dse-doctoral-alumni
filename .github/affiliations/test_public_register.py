"""Public registry discovery must never turn a possible identity into a verified appointment."""
from email.message import Message
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
import public_register as pr

NAME='Anaya Example'
HOME='https://example.edu/people/anaya'
USER='anaya-example-123'
PERSON={'name':NAME}


def row(name=NAME, item='Q100', website=HOME, handle=USER):
    entry={'name':{'value':name, 'xml:lang':'en','type':'literal'},
           'person':{'type':'uri','value':'http://www.wikidata.org/entity/'+item}}
    if website:
        entry['website']={'type':'uri','value':website}
    if handle:
        entry['linkedin']={'type':'literal','value':handle}
    return entry


class RegisterTests(unittest.TestCase):
    def run_scan(self,people,rows,status=200):
        with patch.object(pr,'_lookup',return_value=(status,rows)) as request, patch.object(pr.time,'sleep'):
            links,stats=pr.discover(people)
        self.assertEqual(request.call_count,stats['requests'])
        return links,stats

    def test_registry_search_uses_only_names_and_no_contact_data(self):
        p=dict(PERSON, email='never@example.edu',home=HOME,aliases=['EXAMPLE (Anaya)', 'Unsafe " query'])
        people={'p':p,'again':PERSON, 'm':dict(name='In Memorial',deceased=True)}
        with patch.object(pr,'_request',return_value=(200,[row()])) as request:
            links,stats=pr.discover(people)
        self.assertEqual(links,{'p':dict(urls=[HOME],linkedin=[USER]),'again':dict(urls=[HOME],linkedin=[USER])})
        self.assertEqual((stats['requests'],stats['eligible'],stats['labels']), (1,2,1))
        self.assertEqual(stats['entries_with_ids'],2)
        self.assertEqual(stats['entries_with_links'],2)
        path=urlsplit(request.call_args.args[0])
        self.assertEqual(path.path,'/sparql')
        query=parse_qs(path.query)['query'][0]
        self.assertIn('wdt:P31 wd:Q5',query)
        self.assertEqual(query.count('"Anaya Example"@en'),1)
        for secret in ['In Memorial','Unsafe',HOME,p['email']]:
            self.assertNotIn(secret,query)

    def test_namesakes_with_and_without_links_are_excluded(self):
        a=dict(PERSON, aliases='Another Name · Last Alias')
        for other in (row(item='Q123',website='',handle=''),row('Another Name','Q123')):
            links,stats=self.run_scan({'a':a},[row(),other])
            self.assertFalse(links)
            self.assertEqual(stats['ambiguous'],1)
        links,stats=self.run_scan({'a':a},[row(),row('Another Name',handle='secondperson')])
        self.assertEqual(links['a']['linkedin'],[])
        self.assertEqual(links['a']['urls'],[HOME])

    def test_no_redirects_or_automated_access_to_social_destinations(self):
        for url in ('https://www.linkedin.com/in/user','https://internal.local/','file:///x','https://127.0.0.1/',
                    'https://example.com/?token=bad','https://foo.example/unsafe.pdf','https://a@foo.example'):
            links,stats=self.run_scan({'p':PERSON},[row(website=url,handle='../../unexpected')])
            self.assertFalse(links)
            self.assertEqual(stats['entries_with_ids'],0)
        for status in (302,403,429,503,-1):
            with patch.object(pr,'_BATCH',1):
                _,stats=self.run_scan({'p':PERSON,'b':dict(name='Second Person')},[],status)
                self.assertEqual(stats['requests'],1)
                self.assertEqual(stats['rate_limited'],int(status==429))
                self.assertEqual(stats['timed_out'],int(status==-1))

    def test_unexpected_api_data_fails_closed(self):
        for bad in (row('Unexpected Name'),row(item='not-human'),{'person':{}},None):
            links,stats=self.run_scan({'a':PERSON},[row(),bad])
            self.assertFalse(links)
            self.assertEqual(stats['errors'],1)
        with patch.object(pr,'_request',side_effect=OSError('unavailable')):
            links,stats=pr.discover({'a':PERSON})
        self.assertFalse(links)
        self.assertEqual(stats['errors'],1)

    def test_limits_and_incomplete_alias_query(self):
        people={str(i):dict(name='Person '+chr(i//26+65)+chr(i%26+65)) for i in range(60)}
        with patch.object(pr,'_BATCH',2):
            _,stats=self.run_scan(people,[])
        self.assertEqual(stats['requests'],28)
        self.assertEqual(stats['checked'],56)
        with patch.object(pr,'_SECONDS',0):
            _,stats=self.run_scan(people,[])
        self.assertEqual(stats['requests'],0)
        with patch.object(pr,'_BATCH',1),patch.object(pr,'_MAX_REQUESTS',1):
            links,stats=self.run_scan({'a':dict(PERSON,aliases=['Other Person'])},[row()])
            self.assertFalse(links)
            self.assertEqual(stats['checked'],0)

    def test_fixed_host_and_oversize_response(self):
        with patch.object(pr.reader,'_connect'),patch.object(pr.http.client,'HTTPSConnection') as https:
            conn=https.return_value
            response=MagicMock(status=200)
            response.headers=Message()
            response.headers['content-type']='application/sparql-results+json'
            response.getheader.side_effect=lambda k,default: str(pr.reader._LIMIT+1) if k=='Content-Length' else default
            conn.getresponse.return_value.__enter__.return_value=response
            self.assertEqual(pr._request(pr._path([NAME]),12),(0,[]))
            https.assert_called_once_with('query.wikidata.org')
            self.assertIn('github.com/naveenkumar-dse/',conn.request.call_args.kwargs['headers']['User-Agent'])
            response.read.assert_not_called()
