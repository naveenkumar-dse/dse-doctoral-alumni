"""Test dated archive evidence with synthetic pages and no network access."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

import archive_profiles as archive
import reader
from test_reader import MISSING, reply


PROFILE='https://www.ashoka.edu.in/faculty/anaya-example/'
STAMP='20200229103000'
WEB='https://web.archive.org/web/'
LIST='http://www.econdse.org:80/phds.htm'
CITATION=WEB+'20110424063505/'+LIST
LABEL='Department of Economics, PhD awardees, 1950s, no. 8'
PERSON=dict(name='Anaya Example',aliases=['A. Example'],decade=1950,sources=[[LABEL,CITATION]])


def awards():
    html='<h1>Department of Economics</h1>'
    for i,total in enumerate((8,31,45,46,30,16)):
        html+=f'<a name="{1950+10*i}"></a><ol>'
        html+='<li>Other Person</li>'*(total-1)
        html+='<li><b>A. Example</b>&nbsp;<a href="#top">TOP</a></li></ol>'
    return html


def snapshot(**changes):
    closest=dict(available=True,status='200',timestamp=STAMP)
    closest.update(changes)
    closest.setdefault('url',WEB+str(closest['timestamp'])+'/'+PROFILE)
    return json.dumps({'archived_snapshots':{'closest':closest}}).encode()


class Awards(TestCase):
    def test_register_needs_all_decades_in_order_and_the_expected_counts(self):
        html=awards()
        register=archive.records(html)
        self.assertEqual(len(register),176)
        self.assertEqual(register[1950,8],'aexample')
        self.assertEqual(register[2000,16],'aexample')
        for bad in ('',html.replace('Economics','History'),html.replace('1950','1960'),
                    html.replace('<li>Other Person</li>','',1),html+html):
            self.assertFalse(archive.records(bad))

    def test_award_needs_name_decade_position_and_archive_citation(self):
        register=archive.records(awards())
        self.assertTrue(archive.award_match(PERSON,register))
        for person in (dict(PERSON,decade=1960),dict(PERSON,aliases=[]),
                       dict(PERSON,name='A. Exampleson',aliases=[])):
            self.assertFalse(archive.award_match(person,register))
        for row in (None,[],[LABEL],[None,CITATION],[LABEL,None],
                    [LABEL.replace('8','7'),CITATION],[LABEL.replace('1950','1960'),CITATION],
                    [LABEL,CITATION.replace('web.archive.org','example.org')],
                    [LABEL,CITATION.replace('20110424063505','invalid')],
                    [LABEL,CITATION.replace('phds.htm','other.htm')]):
            with self.subTest(row=row):
                self.assertFalse(archive.award_match(dict(PERSON,sources=[row]),register))


class ArchiveTests(TestCase):
    def setUp(self):
        self.patch_reader('socket.getaddrinfo',side_effect=AssertionError('Unexpected DNS'))
        self.patch_reader('_DELAY',0)
        self.request=self.patch_reader('_request',side_effect=AssertionError('Unexpected HTTP'))
        self.client=archive.Archive()

    def patch_reader(self,name,*args,**kwargs):
        p=patch('reader.'+name,*args,**kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def test_only_recognised_public_academic_profile_paths(self):
        self.assertTrue(archive.permitted(PROFILE))
        for url in (None,42,'','https://[','https://localhost/a','https://127.0.0.1/a',
                    'https://unknown.edu/staff/a','https://www.ashoka.edu.in.evil.edu/a',
                    'https://www.ashoka.edu.in/','https://user@www.ashoka.edu.in/staff/a',
                    PROFILE.replace('https:','http:'),PROFILE+'?id=12',PROFILE+'#details',
                    PROFILE+'../../page',PROFILE+'a//b',PROFILE+'%2Fadmin',PROFILE+'Login/',
                    PROFILE+'API/data',PROFILE+'cv.PDF',PROFILE+'a'*360):
            with self.subTest(url=url):
                self.assertFalse(archive.permitted(url))
                self.assertFalse(self.client.lookup(url))
                self.assertFalse(self.client.capture(url,STAMP))
        self.assertFalse(self.client.capture(LIST,STAMP))
        self.assertFalse(self.client.read('example.org','/web/foo',{'text/html'}))
        self.assertFalse(self.client.read('archive.org','/other',{'text/html'}))
        self.request.assert_not_called()

    def test_lookup_rejects_bad_data_and_substituted_destinations(self):
        for body in (b'{',b'null',b'{}',b'{"archived_snapshots":{}}',
                     snapshot(available=1),snapshot(status='302'),snapshot(status=200),
                     snapshot(url=WEB+STAMP+'/'+PROFILE+'other/'),
                     snapshot(url=WEB+'20010501000000/'+PROFILE),
                     snapshot(url='https://example.org/web/'+STAMP+'/'+PROFILE)):
            with self.subTest(body=body),patch.object(self.client,'read',return_value=body.decode()):
                self.assertFalse(self.client.lookup(PROFILE))
        self.request.assert_not_called()

    def test_timestamp_must_be_a_real_past_utc_date(self):
        for stamp in (None,20200101000000,'','20191001','20200229103000/','20190229000000',
                      '20200001000000','20200431240000','20200101235960','20991231235959'):
            with self.subTest(stamp=stamp):
                with patch.object(self.client,'read',return_value=snapshot(timestamp=stamp).decode()):
                    self.assertFalse(self.client.lookup(PROFILE))
                self.assertFalse(self.client.capture(PROFILE,stamp))
        self.request.assert_not_called()

    def test_replay_uses_fixed_https_hosts_and_checks_robots(self):
        self.request.side_effect=[MISSING,reply(200,snapshot(url='http://web.archive.org/web/'+STAMP+'/'+PROFILE),
                                                'application/json'),
                                  reply(200,b'User-agent: *\nDisallow: /web/\n','text/plain')]
        stamp=self.client.lookup(PROFILE)
        self.assertEqual(stamp,STAMP)
        self.assertFalse(self.client.capture(PROFILE,stamp))
        self.assertEqual([call.args[0] for call in self.request.call_args_list],[
            'https://archive.org/robots.txt',
            'https://archive.org/wayback/available?'+urlencode({'url':PROFILE}),
            'https://web.archive.org/robots.txt'])

    def test_reject_redirects_wrong_mime_and_network_failures(self):
        failures=[reply(code,location='https://web.archive.org/web/other') for code in (301,302,303,307,308)]
        failures.extend([reply(200,b'{}','application/json'),OSError(),reader._Stop('oversize')])
        self.request.side_effect=[MISSING,*failures]
        for _ in failures:
            self.assertFalse(self.client.capture(PROFILE,STAMP))
        self.assertEqual(self.request.call_count,len(failures)+1)
        self.assertEqual(self.client.stats['errors'],len(failures))
        for call in self.request.call_args_list[1:]:
            self.assertEqual(call.args[0],WEB+STAMP+'id_/'+PROFILE)

    def test_rate_limit_and_deadline_stop_both_hosts(self):
        self.request.side_effect=[MISSING,reply(429)]
        self.assertFalse(self.client.lookup(PROFILE))
        self.assertTrue(self.client.stats['rate_limit'])
        self.assertFalse(self.client.capture(LIST,archive._DATES[0]))
        with patch.object(archive,'MAX_SECONDS',0):
            self.assertFalse(archive.Archive().lookup(PROFILE))
        self.assertEqual(self.request.call_count,2)

    def test_only_dated_signals_with_one_lookup_per_profile(self):
        people={'phd:a':deepcopy(PERSON),'mphil:a':deepcopy(PERSON),
                'faculty:b':dict(name='Other Person')}
        before=deepcopy(people)
        links={k:['https://example.org/login',PROFILE,PROFILE+'backup/'] for k in people}
        page=b'<h1>Anaya Example</h1><p>Other Person</p><a href="/next">CV</a>'
        self.request.side_effect=[MISSING,reply(200,b'incomplete'),reply(200,awards().encode()),
                                  MISSING,reply(200,snapshot(),'application/json'),reply(200,page)]
        hits,stats=archive.discover(people,links)
        self.assertEqual(hits,{'phd:a':{'DSE award list 2004','Archived staff profile 2020'},
                               'mphil:a':{'Archived staff profile 2020'}})
        self.assertEqual(people,before)
        self.assertEqual((stats['award_rows'],stats['eligible_pages'],stats['profiles_read'],
                          stats['matched'],stats['requests']),(176,1,1,2,4))
        self.assertEqual(self.request.call_args.args[0],WEB+STAMP+'id_/'+PROFILE)

    def test_lookup_limit_applies_across_the_directory(self):
        people={f'faculty:{i}':PERSON for i in range(7)}
        links={k:[PROFILE+str(i)] for i,k in enumerate(people)}
        with patch.object(archive,'MAX_LOOKUPS',2),patch.object(archive.Archive,'capture',return_value=''), \
             patch.object(archive.Archive,'lookup',return_value='') as lookup:
            hits,stats=archive.discover(people,links)
        self.assertFalse(hits)
        self.assertEqual((stats['eligible_pages'],lookup.call_count),(7,2))
