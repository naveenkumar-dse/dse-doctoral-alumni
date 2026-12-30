"""Offline checks for the fixed 2026 DU record citations."""
from email.message import Message
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import du_roll as roll


KEY = 'mphil:pooja-khanna'
PERSON = dict(name='Pooja Khanna', current='Daulat Ram College', role='Associate Professor')
COLLEGE = '12. Name of the Institution: DAULAT RAM COLLEGE'
ITEM = '998. Ms. Pooja Khanna     Associate Professor    Economics'


def pages():
    data = [''] * 445
    data[0] = 'ELECTORAL ROLL'
    data[6] = '2. Name of the Institution: Aditi Mahavidyalaya\n114. Prof. Pooja Khanna Professor English Department'
    data[44] = COLLEGE
    data[48] = ITEM
    return data


class RollTests(TestCase):
    def test_only_exact_dated_entry(self):
        with patch.object(roll, '_read', return_value=pages()):
            matches, stats = roll.discover({KEY: PERSON, 'unrelated': PERSON})
        self.assertEqual(matches, {KEY: {'DU 2026 staff roll'}})
        self.assertEqual(stats, dict(requests=1, errors=0, matched=1))
        self.assertNotIn('Pooja', str(matches))

    def test_different_name_college_or_post_skips_request(self):
        for changed in (dict(name='Pooja Khana'), dict(current='Aditi Mahavidyalaya'),
                        dict(role='Professor'), dict(role='Associate Professor of English'),
                        dict(deceased=True)):
            with patch.object(roll, '_read') as read:
                matches, stats = roll.discover({KEY: dict(PERSON, **changed)})
                self.assertFalse(matches)
                self.assertEqual(stats['requests'], 0)
                read.assert_not_called()

    def test_no_substring_cross_row_ambiguous_or_moved_matches(self):
        for row in [ITEM.replace('998', '999'), ITEM.replace('Economics', 'English'),
                    ITEM.replace('Pooja', 'Pooja K'), ITEM.replace('Associate', 'Assistant'),
                    ITEM.replace('Associate', '\nAssociate'), ITEM + '\n' + ITEM,
                    ITEM + ' (Retired)', ITEM + '\n998. Dr. Another Person Professor Physics']:
            data = pages()
            data[48] = row
            self.assertFalse(roll._match({KEY: roll._RECORDS[KEY]}, data))
        for pos, value in [(44, '12. Name of the Institution: Another College'),
                           (45, '13. Name of the Institution: Wrong Section'), (49, ITEM)]:
            data = pages()
            data[pos] = value
            if pos == 49:
                data[48] = ''
            self.assertFalse(roll._match({KEY: roll._RECORDS[KEY]}, data))

    def test_all_ten_with_layout_and_ampersand(self):
        data = pages()
        for start, no, page, serial, name, college, rank, subject in roll._RECORDS.values():
            data[start - 1] = f'{no}. Name of the Institution: {college.replace(" and ", " & ")}'
            if start != page and page != 49:
                data[page - 1] = ''
            data[page - 1] += f'\n{serial}. {name.upper()}     {rank}    {subject}'
        data[48] = '997. Dr. Malini Sharma Associate Professor Economics\n' + ITEM
        self.assertEqual(set(roll._match(roll._RECORDS, data)), set(roll._RECORDS))

    def test_reject_redirects_bad_mime_and_reader_errors(self):
        good = Message()
        good['Content-Type'] = 'application/pdf'
        for response in [(302, good, b'%PDF-', 0), (200, Message(), b'%PDF-', 0),
                         (200, good, b'bad', 0), (403, good, b'', 0)]:
            with patch.object(roll.reader._Host, 'read', return_value=response) as read, \
                    patch.object(roll, '_pages') as extract:
                matches, stats = roll.discover({KEY: PERSON})
                self.assertFalse(matches)
                self.assertEqual(stats['errors'], 1)
                self.assertEqual(read.call_args.args[0], roll.URL)
                extract.assert_not_called()
        with patch.object(roll, '_read', side_effect=TimeoutError):
            self.assertEqual(roll.discover({KEY: PERSON})[1]['errors'], 1)

    def test_preserve_physical_pages_and_require_edition(self):
        output = pages()
        output[-1] = 'End'

        def fake(args, **kwargs):
            self.assertIn('-layout', args)
            kwargs['stdout'].write(('\f'.join(output) + '\f').encode())
            return SimpleNamespace(returncode=0)

        with patch.object(roll.shutil, 'which', return_value='pdftotext'), \
                patch.object(roll.subprocess, 'run', side_effect=fake):
            self.assertEqual(roll._pages(b'fake', monotonic() + 5), output)
            output.pop()
            with self.assertRaises(ValueError):
                roll._pages(b'fake', monotonic() + 5)
