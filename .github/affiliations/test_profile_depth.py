"""The extra search must account for every row without changing publication decisions."""
from copy import deepcopy
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from evidence import Page
import profile_depth as depth
import record_evidence as records
from test_policy import KEY, NAME, STAFF, PERSONAL, MAIL
from test_reader import reply, MISSING
import reader

PAPER='Land markets and agricultural production in Orissa'
PERSON=dict(name=NAME,thesis=PAPER,aliases='EXAMPLE (Anaya) · A. Example')
SOURCE='https://www.ashoka.edu.in/faculty/anaya-example/'
SAMPLE='EXAMPLE (Anaya).\nLand markets and agricultural production\nin Orissa. 2005. Delhi\n00888888\n'


def entry(k,match=False):
    return {'Directory ID':k,'Name':NAME,'Name matches on HTML':str(int(match)),
            'CV name matches':'0','Staff lists with matching names':'',
            'Public profile search':'','Source results':'unknown','Decision':'No change'}


class MoreRecords(TestCase):
    def test_catalogue_separates_title_and_namesakes(self):
        index=records.catalogue_index(SAMPLE+'SECOND (Asha)\nDifferent title and university\n00000004\n')
        self.assertEqual(records.in_catalogue(PERSON,[index]),{'Library author and title'})
        self.assertEqual(records.in_catalogue(dict(PERSON,thesis='Different title and university'),[index]),
                         {'Library author only'})
        self.assertFalse(records.in_catalogue({'name':'Anita Example','thesis':'Different title and university'},[index]))
        other=records.catalogue_index('EXAMPLE\n'+PAPER+'\n00888888')
        self.assertEqual(records.in_catalogue(PERSON,[other]),{'Library title with variant author'})
        self.assertFalse(records.in_catalogue({'name':'Anita Example'},[other]))

    def test_profile_headings_need_the_complete_recorded_name(self):
        for label in ('Profile | Dr Anaya Example','Example, Anaya','A. Example'):
            self.assertEqual(records.page_evidence(PERSON,Page(f'<h1>{label}</h1>')),{'Additional profile heading'})
        for label in ('Anaya Example Gupta','Example','A B Example','Anaya'):
            self.assertFalse(records.page_evidence(PERSON,Page(f'<h1>{label}</h1>')))
        self.assertFalse(records.page_evidence(PERSON,Page(f'<div>Thanks to {NAME}</div>')))
        self.assertTrue(records.named_reference(PERSON,'I would like to thank '+NAME+'.'))
        self.assertFalse(records.named_reference(PERSON,'Professor Anaya Exampleson'))

    def test_cv_heading_not_later_mention(self):
        page=Page()
        page.lines=['Curriculum vitae','Name: Anaya Example']
        self.assertEqual(records.page_evidence(PERSON,page,True),{'Additional CV heading'})
        page.lines=['Curriculum vitae']+['Details']*15+[NAME]
        self.assertFalse(records.page_evidence(PERSON,page,True))

    def test_catalogue_extraction_scope(self):
        for url,cap in ((records.CATALOGUES[0],300),('https://crl.du.ac.in/rtl/CV.pdf',20)):
            reader._hosts.clear()
            with patch.object(reader,'_request',side_effect=[MISSING,reply(200,b'%PDF-document','application/pdf')]), \
                 patch.object(reader,'_pdf',return_value='Record') as extract,patch.object(reader,'_DELAY',0):
                self.assertEqual(reader.fetch(url)['status'],'ok')
                self.assertEqual(extract.call_args.args[2],cap)

    def test_public_sources_and_contact_exclusions(self):
        addresses=[SOURCE,SOURCE+'#section','https://www.linkedin.com/in/anaya-example',
                   'http://invalid.host/test','https://example.org/?token=not-public','https://localhost/page',
                   'https://university.edu/','https://example.org/login',records.CATALOGUES[0]]
        p=dict(PERSON,sources=[['Source',s] for s in addresses],contact=PERSONAL,email=MAIL)
        self.assertEqual(list(records.citation_urls(p)),[SOURCE])
        self.assertFalse(depth.queue_sources({KEY:p},{KEY:{SOURCE:'official'}}))

    def test_citation_search_one_hop(self):
        def read(url):
            links=(f'<a href="{PERSONAL}">Personal homepage</a>' if url==STAFF else
                   '<a href="https://anaya-example.github.io/second">Personal website</a>')
            return dict(status='ok',url=url,html=f'<h1>{NAME}</h1>'+links)
        p=dict(PERSON,sources=[['Lecturer',STAFF]])
        with patch.object(depth,'fetch',side_effect=read):
            hits,stats=depth.search_citations({KEY:p},{KEY:{}})
        self.assertEqual(stats['requests'],2)
        self.assertIn('Institutional biography heading',hits[KEY])
        self.assertIn('Linked profile heading',hits[KEY])

    def test_union_no_double_counting_and_no_mutation(self):
        data={'phd:1':PERSON,'faculty:2':dict(PERSON,memorial=True),'phd:3':PERSON,'mphil:4':PERSON}
        d=SimpleNamespace(people=data)
        rows={k:entry(k,k=='phd:1') for k in data}
        rows['phd:3']['Staff lists with matching names']='university.example'
        rows['phd:3']['Public profile search']='RePEc author profile, RePEc institution matches'
        expected=deepcopy((data,rows))
        queries=[]
        def search(people):
            queries.append(set(people))
            return {'phd:3':{'Library author only','author name'},'mphil:4':{'ambiguous author'}},{}
        outcome,hits,stats=depth.audit(d,rows,{'test':search,'outage':lambda p:1/0})
        self.assertEqual(queries,[{'phd:3','mphil:4'}])
        self.assertEqual(stats['services']['outage'],{'error':1})
        self.assertEqual(stats['additional_person_pages'],1)
        self.assertEqual(stats['targeted'],2)
        self.assertEqual(stats['remaining'],1)
        self.assertEqual(sum(stats['outcomes'].values()),4)
        self.assertEqual(stats['additional_names'],1)
        self.assertFalse(stats['publication_authority'])
        self.assertEqual(expected,(data,rows))

    def test_output_only_contains_fixed_labels_and_existing_public_fields(self):
        d=SimpleNamespace(people={KEY:dict(PERSON,email=MAIL)})
        with TemporaryDirectory() as path:
            folder=Path(path)
            row=entry(KEY)
            with (folder/'profiles.csv').open('w') as f:
                w=csv.DictWriter(f,fieldnames=row)
                w.writeheader()
                w.writerow(row)
            with patch.object(depth,'inputs',return_value={KEY:{}}), \
                 patch.object(depth,'search_catalogues',return_value=({KEY:{'Library author only'}},{})), \
                 patch.object(depth,'search_citations',return_value=({},{})), \
                 patch.object(depth.du_directory,'discover',return_value=({},{})), \
                 patch.object(depth.scholarly_index,'discover',return_value=({},{})), \
                 patch.dict('os.environ',GITHUB_STEP_SUMMARY=str(folder/'summary.md')):
                summary=depth.write(d,folder)
            self.assertEqual(summary['outcomes'],{'Library catalogue':1})
            for name in ('coverage.json','deeper-search.csv','summary.md'):
                text=(folder/name).read_text()
                self.assertNotIn(MAIL,text)
                self.assertNotIn(PAPER,text)
