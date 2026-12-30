"""Dated corroboration from DU's 17 December 2026 staff roll. No publication authority."""
from collections import defaultdict
import re
import shutil
import subprocess
import tempfile
from threading import Thread
from time import monotonic

from directory import employer, norm, protected, title
import reader


URL = ('https://www.du.ac.in/uploads/new-web/'
       '171220206-ELECTORAL%20ROLL%20FOR%20AC%20AND%20EC%202027%2017.12.2026.pdf')
LABEL = 'DU 2026 staff roll'
_MAX_BYTES = 32 * 1024 * 1024
_SECONDS = 55
# One-based college heading page, college number, page of entry and staff serial.
# Match the fields again against the directory and the document on every run.
_RECORDS = {
    'mphil:ankur-bhatnagar': (276, 50, 276, 5969, 'Ankur Bhatnagar',
        'Satyawati College', 'Professor', 'Economics'),
    'mphil:deepika-goel': (11, 3, 12, 210, 'Deepika Goel',
        'Aryabhatta College', 'Professor', 'Economics'),
    'mphil:malini-sharma': (45, 12, 49, 997, 'Malini Sharma',
        'Daulat Ram College', 'Associate Professor', 'Economics'),
    'mphil:pooja-khanna': (45, 12, 49, 998, 'Pooja Khanna',
        'Daulat Ram College', 'Associate Professor', 'Economics'),
    'mphil:renu-bansal': (313, 57, 313, 6752, 'Renu Bansal',
        'Shri Ram College of Commerce', 'Associate Professor', 'Economics'),
    'phd:d24439': (287, 52, 289, 6289, 'Saumya Verma',
        'Shaheed Bhagat Singh College', 'Assistant Professor', 'Economics'),
    'mphil:shalini-prakash': (301, 55, 301, 6537, 'Shalini Prakash',
        'Shaheed Sukhdev College of Business Studies', 'Associate Professor', 'Management Studies'),
    'mphil:shalini-saksena': (64, 14, 65, 1243, 'Shalini Saksena',
        'Delhi College of Arts and Commerce', 'Professor', 'Economics'),
    'mphil:shilpa-chaudhary': (140, 28, 141, 2913, 'Shilpa Chaudhary',
        'Janki Devi Memorial College', 'Professor', 'Economics'),
    'mphil:sonia-goel': (267, 49, 269, 5808, 'Sonia Goel',
        'Ramjas College', 'Professor', 'Economics'),
}


def _eligible(person, record):
    _, _, _, _, name, college, role, department = record
    valid_roles = {norm(role), norm(role + ' of ' + department)}
    if name == 'Saumya Verma':
        valid_roles.add('assistant professor permanent')
    return (not protected(person) and norm(person['name']) == norm(name)
            and norm(employer(person)) == norm(college) and norm(title(person)) in valid_roles)


def _match(records, pages):
    """A row must lie in its verified college section. Never match across rows."""
    serials = {entry[3] for entry in records.values()}
    rows = defaultdict(list)
    heading = None
    for page, text in enumerate(pages, 1):
        for line in text.splitlines():
            label = norm(line.replace('&', ' and '))
            if 'name of the institution' in label:
                heading = (page, label)
                continue
            item = re.fullmatch(r'(\d{1,6})\.?\s+(.+)', line.strip())
            if not item or int(item[1]) not in serials:
                continue
            serial = int(item[1])
            content = re.sub(r'^(?:prof|dr|ms|mrs|mr) ', '', norm(item[2]))
            rows[serial].append((page, heading, content))

    matches = {}
    for key, (start, number, page, serial, name, college, role, subject) in records.items():
        section = (start, norm(f'{number} Name of the Institution {college}'))
        exact = norm(f'{name} {role} {subject}')
        if rows[serial] == [(page, section, exact)]:
            matches[key] = {LABEL}
    return matches


def _pages(data, end):
    # Preserve the original row layout and page boundaries. The normal CV
    # extractor reads only the first few pages and can reorder table columns.
    tool = shutil.which('pdftotext')
    if not tool:
        raise ValueError('PDF extraction unavailable')
    with tempfile.TemporaryFile() as output:
        process = subprocess.run(
            [tool, '-q', '-layout', '-enc', 'UTF-8', '-', '-'], input=data,
            stdout=output, stderr=subprocess.DEVNULL, env={'LANG': 'C'},
            timeout=min(8, reader._remaining(end)))
        output.seek(0)
        raw = output.read(reader._LIMIT + 1)
    if process.returncode or len(raw) > reader._LIMIT:
        raise ValueError('Unusable roll')
    pages = raw.decode('utf-8', 'strict').rstrip('\n\r\f').split('\f')
    if len(pages) != 445 or 'electoral roll' not in norm(pages[0]):
        raise ValueError('Unexpected edition')
    return pages


def _read(end):
    # One fixed HTTPS URL. The shared host enforces robots, throttling and
    # public DNS. Reject redirects and never forward the PDF to a write job.
    with reader._guard:
        host = reader._hosts.setdefault('www.du.ac.in', reader._Host())
    status, headers, data, _ = host.read(URL, end, _MAX_BYTES)
    if (status != 200 or headers.get_content_type() != 'application/pdf'
            or len(data) > _MAX_BYTES or not data.startswith(b'%PDF-')):
        raise ValueError('Unavailable DU roll')
    return _pages(data, end)


def discover(people):
    """Report only verified directory keys and an aggregate for this dated source."""
    stats = dict(requests=0, errors=0, matched=0)
    records = {key: entry for key, entry in _RECORDS.items()
               if key in people and _eligible(people[key], entry)}
    if not records:
        return {}, stats
    end = monotonic() + _SECONDS
    result = []

    def read():
        try:
            result.append(_match(records, _read(end)))
        except Exception:
            # A blocked or unreadable document supplies no evidence.
            return

    stats['requests'] = 1
    task = Thread(target=read, daemon=True)
    task.start()
    task.join(max(0, end - monotonic()))
    if not result:
        stats['errors'] = 1
        return {}, stats
    stats['matched'] = len(result[0])
    return result[0], stats
