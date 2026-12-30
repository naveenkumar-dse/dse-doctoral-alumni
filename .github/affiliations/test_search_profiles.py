"""Exercise profile discovery with synthetic data only."""
from unittest import TestCase
from unittest.mock import patch
from evidence import Page
import institution_index as index
from policy import decide
import reader
import search_profiles as search
from test_policy import KEY, NAME, STAFF, PERSONAL, ROLE, MAIL, evidence
from test_reader import MISSING, reply
from test_unattended import item
from watch import AuditFacts


ROOT='https://www.ashoka.edu.in/sitemap.xml'
CHILD='https://www.ashoka.edu.in/people.xml'
SOCIAL='https://in.linkedin.com/in/anaya-example/'


def observed(html,url):
    return Page(html),dict(status='ok',url=url,permanent=False)


class PublicSearch(TestCase):
    def setUp(self):
        self.d=item(current=True)
        self.p=self.d.people[KEY]
        self.p.pop('academicSite',None)
        self.p['staffPage']=STAFF
        self.rows=[dict(evidence()[1],anchor=True)]
        self.personal=f'<h1>{NAME}</h1><p>I am an {ROLE} at Ashoka University.</p><p>{MAIL}</p>'
        self.staff=f'<h1>{NAME}</h1><a href="{PERSONAL}">Personal website</a>'
        self.cache={STAFF:observed(self.staff,STAFF),PERSONAL:observed(self.personal,PERSONAL)}

    def test_staff_link_can_support_a_move_only_with_matching_details(self):
        from collections import defaultdict
        d=item()
        p=d.people[KEY]
        urls={KEY:{PERSONAL:'personal'}}
        def discover(people,profile_links):
            profile_links[KEY]={STAFF}
            return {},{'requests':3}
        leads=defaultdict(dict)
        with patch.object(search.du_directory,'discover',side_effect=discover):
            self.assertEqual(search.staff_leads({KEY:p},urls,leads,59,{}),3)
        self.assertEqual(leads[KEY],{STAFF:'official'})
        html=f'<h1>{NAME}</h1><p>{ROLE}</p><p>Sonipat, India</p><p>{MAIL}</p>'
        for example in [html,html.replace(MAIL,'another@ashoka.edu.in'),html.replace(NAME,'Another Name'),
                        html.replace(ROLE,'Professor'),html.replace(MAIL,'')]:
            rows=evidence()[:1]
            cache={STAFF:observed(example,STAFF)}
            search.investigate(p,leads[KEY],cache,rows)
            changes=decide(d,{KEY:rows})[1]
            if example==html:
                self.assertEqual(changes[KEY]['fields']['last'],'Ashoka University')
                self.assertFalse(rows[-1]['anchor'])
            else:
                self.assertFalse(changes)
        rows=[]
        search.investigate(p,leads[KEY],{STAFF:observed(html,STAFF)},rows)
        self.assertFalse(rows)

    def test_references_skip_pdfs_social_sites_and_rosters(self):
        from collections import defaultdict
        leads=defaultdict(dict)
        refs=[STAFF,STAFF+'staff.pdf',SOCIAL,'https://bad.example.net/team/example',
              'https://www.ashoka.edu.in/faculty/','https://www.ashoka.edu.in/login/team/example']
        p=dict(self.p,sources=[['Reference',url] for url in refs])
        with patch.object(search.du_directory,'discover') as listing:
            used=search.staff_leads({KEY:p},{KEY:{PERSONAL:'personal'}},leads,58,{})
        listing.assert_not_called()
        self.assertEqual(used,0)
        self.assertEqual(leads[KEY],{STAFF:'official'})

    def test_staff_endorsement_and_independent_email(self):
        status=search.investigate(self.p,{PERSONAL:'personal'},self.cache,self.rows)
        self.assertIn('independent appointment match',status)
        self.assertFalse(self.rows[-1]['anchor'])
        changes=decide(self.d,{KEY:self.rows})[1]
        self.assertEqual(changes[KEY]['fields']['academicSite'],PERSONAL)

    def test_same_name_or_copied_contact_is_insufficient(self):
        for page in (self.personal.replace(MAIL,'other@ashoka.edu.in'),
                     self.personal.replace(NAME,'Other Example'),self.personal.replace(ROLE,'Professor')):
            self.cache[PERSONAL]=observed(page,PERSONAL)
            search.investigate(self.p,{PERSONAL:'personal'},self.cache,self.rows)
            self.assertEqual(len(self.rows),1)
        self.cache[PERSONAL]=observed(self.personal,PERSONAL)
        self.cache[STAFF]=observed(f'<h1>{NAME}</h1>',STAFF)
        search.investigate(self.p,{PERSONAL:'personal'},self.cache,self.rows)
        self.assertEqual(len(self.rows),1)

    def test_social_links_never_requested(self):
        self.assertEqual(search.linkedin(SOCIAL+'?tracking=ad'),'anaya-example')
        self.assertFalse(reader.safe_url(SOCIAL))
        for bad in ('https://linkedin.com/company/example','https://linkedin.com.evil.org/in/example',
                    SOCIAL+'posts/','http://linkedin.com/in/example',None):
            self.assertEqual(search.linkedin(bad),'')
        page=Page(self.staff+f'<a href="{SOCIAL}">Connect</a>')
        self.assertEqual(search.public_ids(page,self.p),{'anaya-example'})
        self.assertEqual(search.extra_links(self.p,page,STAFF),{PERSONAL:'personal'})

    def test_established_identity_conflict_holds_only_this_record(self):
        self.cache[STAFF]=observed(self.staff+f'<a href="{SOCIAL}">LinkedIn</a>',STAFF)
        rows=self.rows+[dict(seed='https://www.linkedin.com/in/other-holder',kind='lead',status='blocked')]
        facts=AuditFacts()
        facts[KEY]=rows
        facts.search_results={KEY:search.investigate(self.p,{PERSONAL:'personal'},self.cache,rows)}
        self.assertEqual(decide(self.d,facts)[0][KEY],'profile identity needs review')

    def test_index_only_follows_same_domain_and_rejects_ambiguous_paths(self):
        documents={ROOT:f'<sitemapindex><loc>{CHILD}</loc><loc>https://evil.org/team.xml</loc></sitemapindex>',
                   CHILD:f'<urlset><loc>{STAFF}</loc><loc>{STAFF.replace("faculty","former/faculty")}</loc></urlset>'}
        def fetch(url):
            return dict(url=url,status='ok',xml=documents[url])
        people={KEY:self.p,'old':dict(self.p,deceased=True)}
        with patch.object(index,'fetch_sitemap',side_effect=fetch) as read:
            hits,stats=index.lookup(people,[ROOT])
            self.assertEqual(read.call_count,2)
            self.assertEqual(hits,{KEY:[STAFF]})
            documents[CHILD]=documents[CHILD].replace('former/faculty','staff')
            hits,stats=index.lookup(people,[ROOT])
            self.assertFalse(hits)
            self.assertEqual(stats['ambiguous'],1)

    def test_bounded_indexes(self):
        with patch.object(index,'lookup') as lookup:
            stats={}
            self.assertFalse(search.read_candidates({}, {}, dict.fromkeys(range(860)),None,set(),stats))
            lookup.assert_not_called()
            self.assertTrue(stats['skipped_for_budget'])

    def test_xml_reader_blocks_redirects_and_entities(self):
        for result,expected in ((reply(200,b'<urlset/>','application/xml'),'ok'),
                                (reply(302,location='https://evil.org/people.xml'),'domain_change'),
                                (reply(200,b'<!ENTITY x "y">','text/xml'),'unsupported')):
            reader._hosts.clear()
            with patch.object(reader,'_request',side_effect=[MISSING,result]),patch.object(reader,'_DELAY',0):
                self.assertEqual(reader.fetch_sitemap(ROOT)['status'],expected)

    def test_existing_digest_and_public_index_agree_without_a_job(self):
        digest=search.sha256(b'anaya-example').hexdigest()
        with patch.dict(search.EXTRA,{'linkedin_reference_digests':{KEY:digest}}):
            rows=[]
            status=search.investigate(self.p,{},self.cache,rows,KEY,{'anaya-example'})
            self.assertIn('public register reference agrees',status)
            self.assertFalse(rows)
            self.cache[STAFF]=observed(self.staff+f'<a href="{SOCIAL}">LinkedIn</a>',STAFF)
            status=search.investigate(self.p,{},self.cache,self.rows,KEY,{'a-namesake'})
            self.assertNotIn('public register reference agrees',status)
            self.assertNotIn('conflicting established profile links',status)
            self.assertIn('LinkedIn reference agrees',status)

    def test_without_stored_links_every_index_is_searched(self):
        names={KEY:self.p}
        registry,stats,cache={},{},{}
        pages={KEY:dict(urls=['https://anaya-example.github.io'],linkedin=['anaya-example'])}
        def read(tasks,cache,retried):
            self.assertEqual(tasks,{'https://anaya-example.github.io/'})
            for url in tasks:cache[url]=observed(self.personal,url)
        with patch.object(index,'lookup',return_value=({},{'requests':1})) as employer, \
             patch.object(search.research_index,'discover',side_effect=OSError), \
             patch.object(search.public_register,'discover',return_value=(pages,{'requests':1})) as public:
            found=search.read_candidates(names,{KEY:{}},cache,read,set(),stats,registry)
        employer.assert_called_once_with(names)
        public.assert_called_once_with(names)
        self.assertEqual(registry,{KEY:{'anaya-example'}})
        self.assertEqual(stats['repec'],{'error':1})
        self.assertEqual(stats['new_page_requests'],1)
        rows=[]
        search.investigate(self.p,found[KEY],cache,rows,KEY,registry[KEY])
        self.assertFalse(rows)
