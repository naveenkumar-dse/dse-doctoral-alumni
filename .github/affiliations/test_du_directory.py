"""Synthetic DU and DSE roster checks. Tests must never reach the network."""
from unittest import TestCase
from unittest.mock import patch
import du_directory as du

PERSON=dict(name="Anita Example",current="Aryabhatta College",home="https://aryabhattacollege.ac.in/",
            role="Associate Professor of Economics")
ENTRY=dict(name="Anita Example",serving=True,rank="Senior Professor")
POINTER='<a href="http://econdse.org/">Department Website</a>'
COLLEGE=du._COLLEGES[0]
RANK='<p>Designation :Associate Professor</p>'
CARD='<p>Name : Dr. Anita Example</p>'+RANK
PERSON_URL="https://aryabhattacollege.ac.in/FacultyDetail.aspx?id=6"
LEGACY=('<h1>Department of Economics, DSE</h1>'
        '<p><a href="http://econdse.org/anita/">Example, Anita</a></p><p>Professor</p>')
DU=('<h1>Department of Economics</h1><p>Prof. Anita Example</p>'
    '<p>Designation &gt; Senior Professor</p>')


class DuDirectoryTests(TestCase):
    def check(self,people,pages,legacy=''):
        def read(url):
            self.assertIn(url,pages)
            return dict(status='ok',url=url,html=pages[url])
        with patch.object(du,'fetch',side_effect=read) as safe, \
                patch.object(du,'department_fetch',return_value=dict(
                    status='ok',url=du._FACULTY,html=legacy)) as old:
            result,stats=du.discover(people)
            if legacy:
                old.assert_called_once_with(du._FACULTY)
            else:
                old.assert_not_called()
            self.assertEqual(stats['requests'],safe.call_count+old.call_count)
            self.assertFalse(stats['errors'])
            return result

    def test_exact_name_and_rank_at_the_same_college(self):
        roster='<h1>Department of Economics</h1>'+CARD+'<a href="FacultyDetail.aspx?id=6">View More</a>'
        page='<h2>FACULTY DETAILS</h2><p>Dr. Anita Example</p>'+RANK
        found=self.check({'a':PERSON,'b':dict(PERSON,name='Anita'),
                          'c':dict(PERSON,home='https://example.edu/'),
                          'd':dict(PERSON,memorial=True)}, {COLLEGE:roster,PERSON_URL:page})
        self.assertEqual(found,{'a':{'DU college staff list','DU college profile link',
                                     'DU college staff page','DU college rank agrees'}})

    def test_optional_profile_links_require_an_individual_html_page(self):
        roster='<h1>Economics</h1>'+CARD+'<a href="FacultyDetail.aspx?id=6">View More</a>'
        page='<h1>Dr. Anita Example</h1>'+RANK
        for response,expected in (
                (dict(status='ok',url=PERSON_URL,html=page),{'a':{PERSON_URL}}),
                (dict(status='ok',url=PERSON_URL,html=page+'<h2>Other Name</h2>'+RANK),{}),
                (dict(status='ok',url=PERSON_URL,pdf_text='Anita Example\nEconomics'),{}),
                (dict(status='ok',url=COLLEGE,html=page),{}),
                (dict(status='timeout'),{})):
            links={}
            with patch.object(du,'fetch',side_effect=[dict(status='ok',url=COLLEGE,html=roster),response]):
                result,stats=du.discover({'a':PERSON},profile_links=links)
            self.assertEqual(links,expected)
            self.assertEqual(stats['requests'],2)
            self.assertNotIn('http',str(result))

    def test_public_profile_cannot_be_inferred_from_roster(self):
        roster='<h1>Economics</h1>'+CARD+'<a href="FacultyDetail.aspx?id=6">View More</a>'
        page='<h1>Other Person</h1><p>Anita Example</p>'
        found=self.check({'a':PERSON},{COLLEGE:roster,PERSON_URL:page})
        self.assertNotIn('DU college staff page',found['a'])
        self.assertNotIn('http',str(found))

    def test_cross_host_links_and_conflicting_rows(self):
        for link in ('https://other.example.edu/faculty/anita','https://linkedin.com/in/anita',
                     'http://aryabhattacollege.ac.in/FacultyDetail.aspx?id=6','javascript:open()'):
            roster='<p>Economics</p>'+CARD+f'<a href="{link}">View More</a>'
            found=self.check({'a':PERSON},{COLLEGE:roster})
            self.assertNotIn('DU college profile link',found['a'])
        conflict='<p>Economics</p>'+CARD+CARD.replace('Associate','Assistant')
        self.assertFalse(self.check({'a':PERSON},{COLLEGE:conflict}))

    def test_dse_legacy_profile_links_are_never_opened(self):
        found=self.check({'a':ENTRY},{du._POINTER:POINTER,du.DU_ECONOMICS:DU},LEGACY)
        self.assertEqual(found,{'a':{'DSE profile link','DSE staff list','DSE rank differs',
                                     'DU staff list','DU rank agrees'}})

    def test_no_legacy_read_without_du_pointer(self):
        self.assertFalse(self.check({'a':ENTRY},{du._POINTER:'No link',du.DU_ECONOMICS:'Unrelated'}))
        self.assertFalse(self.check({'a':dict(ENTRY,deceased=True)},{}))

    def test_do_not_report_a_guest_or_wrong_name(self):
        for content in ('<h1>Guest Faculty</h1>'+CARD,
                        CARD.replace('Anita','Another'),CARD.replace('Associate','Visiting')):
            self.assertFalse(self.check({'a':PERSON},{COLLEGE:'<p>Economics</p>'+content}))
