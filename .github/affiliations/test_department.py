"""Offline tests for Economics viva notices. The examples are synthetic."""
import json
import unittest
from unittest.mock import patch

from department import ROOT, MEDIA, LISTS, discover_dse

BASE = ROOT + 'wp-content/uploads/'
PH = BASE + 'Ph.D.-Viva-Notice.pdf'
MP = BASE + 'M.Phil-viva-voce-Exam.pdf'
NOTICE = '''DEPARTMENT OF ECONOMICS
DELHI SCHOOL OF ECONOMICS UNIVERSITY OF DELHI
No. Econ./25/2026 Dated: 20.03.2026 NOTICE
The Ph.D. viva-voce examination of Ms. Example Kumar on Topic
“Trade and Development: A Study of Agriculture” is scheduled on 27.03.2026
at 2.00 p.m. in room No. 206. (Another Person) Professor & Head'''
MASTERS = NOTICE.replace('Ph.D.', 'M.Phil.').replace('Ms. Example Kumar', 'Mr Sample Prasad').replace(
    'Trade and Development: A Study of Agriculture', 'Competition in Online Markets').replace(
    'is scheduled', 'will be conducted online')


def anchor(url, text='Ph.D. viva voce'):
    return f'<a href="{url}"><span>{text}</span></a>'


class DepartmentTests(unittest.TestCase):
    def setUp(self):
        self.docs = {ROOT: anchor(PH), MEDIA: '[]', LISTS[2]: anchor(PH), PH: NOTICE, MP: MASTERS}
        mock = patch('department.department_fetch', side_effect=self.get)
        self.addCleanup(mock.stop)
        self.fetch = mock.start()

    def get(self, url):
        value = self.docs[url]  # No other URLs should ever be requested.
        if not value:
            return {'url': url, 'status': 'unavailable'}
        field = 'html' if url in LISTS else 'pdf_text'
        return {'url': url, 'status': 'ok', field: value}

    def test_three_sources_and_dates(self):
        self.docs[MEDIA] = json.dumps([{'source_url': MP, 'title': {'rendered': 'M.Phil. viva'}}])
        alternate = BASE + 'Scholar.pdf'
        self.docs[LISTS[2]] += anchor('/wp-content/uploads/Scholar.pdf')
        self.docs[alternate] = NOTICE
        rows, notes = discover_dse()
        self.assertEqual(rows, [
            {'degree': 'phd', 'name': 'Example Kumar', 'thesis': 'Trade and Development: A Study of Agriculture',
             'date': '2026-03-27', 'dse_url': PH, 'listings': 2},
            {'degree': 'mphil', 'name': 'Sample Prasad', 'thesis': 'Competition in Online Markets',
             'date': '2026-03-27', 'dse_url': MP, 'listings': 1},
        ])
        self.assertEqual(self.fetch.call_count, 6)
        self.assertNotRegex(str(notes), r'Example|Prasad|Person|Trade|Online|http')

    def test_repeated_links_are_one_listing(self):
        self.docs[LISTS[2]] = ''
        self.docs[ROOT] = anchor(PH) * 4
        self.assertEqual(discover_dse()[0][0]['listings'], 1)
        self.docs[MEDIA] = json.dumps([{'source_url': PH, 'title': {'rendered': 'Ph.D. viva'}}] * 2)
        self.assertEqual(discover_dse()[0][0]['listings'], 2)

    def test_ambiguous_or_incomplete(self):
        for bad in [NOTICE.replace('ECONOMICS', 'SOCIOLOGY', 1), NOTICE.replace('Ph.D.', 'M.Phil.'),
                    NOTICE.replace('27.03', '31.02'), NOTICE.replace('is scheduled', 'has been postponed'),
                    NOTICE.replace('on Topic', 'with'), NOTICE + NOTICE, NOTICE + ' cancelled', '']:
            with self.subTest(case=bad[:22]):
                self.docs[PH] = bad
                rows, notes = discover_dse()
                self.assertEqual(rows, [])
                self.assertNotRegex(str(notes), r'Example|Trade|Kumar|http')

    def test_untrusted_links_and_broken_feed(self):
        self.docs[MEDIA] = 'not json'
        self.docs[LISTS[2]] = ''.join(anchor(url) for url in [
            'http://other.example/viva.pdf', PH+'?token=a', PH+'#section', PH+'.zip',
            'http://econdse.org.evil.example/wp-content/uploads/viva.pdf', 'http://[invalid',
            ROOT+'unknown/viva.pdf']) + anchor(BASE+'pre-phd.pdf', 'Pre-Ph.D seminar')
        rows, _ = discover_dse()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.fetch.call_count, 4)

    def test_hold_conflicting_dates(self):
        other = BASE + 'notice.pdf'
        self.docs[LISTS[2]] = anchor(other)
        self.docs[other] = NOTICE.replace('27.03', '28.03')
        self.assertEqual(discover_dse()[0], [])

    def test_pdf_budget(self):
        self.docs[LISTS[2]] = ''
        for i in range(25):
            url = BASE + str(i) + '.pdf'
            self.docs[url] = NOTICE
            self.docs[LISTS[2]] += anchor(url)
        self.assertEqual(len(discover_dse()[0]), 1)
        self.assertEqual(self.fetch.call_count, 3 + 14)


if __name__ == '__main__':
    unittest.main()
