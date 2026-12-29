"""Identify DSE Economics viva notices. A scheduled viva is not a degree award."""
from collections import Counter, defaultdict
from datetime import date
import json
import re
from urllib.parse import urljoin, urlsplit

from evidence import Page
from reader import department_fetch, department_url

ROOT = 'http://econdse.org/'
MEDIA = ROOT + 'wp-json/wp/v2/media?search=viva&per_page=20'
LISTS = (ROOT, MEDIA, ROOT + 'dept-notices/')
LIMIT = 14
_UPLOAD = re.compile(r'/wp-content/uploads/(?:[0-9]{4}/[0-9]{2}/)?[a-zA-Z0-9][a-zA-Z0-9_.()-]{0,150}\.pdf', re.I)
_DEGREE = re.compile(r'\b(?:ph\s*\.?\s*d|m\s*\.?\s*phil)\b\.?', re.I)
_VIVA = re.compile(r'\b(ph\s*\.?\s*d|m\s*\.?\s*phil)\b\.?\s+viva[-‐‑– ]+voce\s+'
                   r'exam(?:ination)?\.?\s+of\s+', re.I)
_DETAILS = re.compile(
    r'(?:(?:mr|ms|mrs|miss|shri|smt|dr)\.?\s+)?'
    r'(?P<name>[A-Za-zÀ-ž][A-Za-zÀ-ž .’\'-]{1,96}?)\s+'
    r'(?:on\s+)?(?:the\s+)?(?:topic|title)\s*:?\s*'
    r'["“](?P<title>[^"“”<>\\{}]{5,480})["”][,.]?\s+'
    r'(?:is scheduled|will be (?:conducted|held))(?: online)? (?:for|on) '
    r'(?P<day>\d{1,2})[./-](?P<month>\d{1,2})[./-](?P<year>20\d{2})\b', re.I)


def _kind(label):
    return 'phd' if label.lower().startswith('p') else 'mphil'


def _parse(text, url, hints):
    text = ' '.join(text.split())
    starts = list(_VIVA.finditer(text))
    if len(starts) != 1 or re.search(r'\b(?:postpon\w*|cancel\w*|reschedul\w*|corrigendum|withdrawn)\b', text, re.I):
        return None
    start = starts[0]
    heading = text[:start.start()].lower()
    if (len(heading) > 600 or not all(s in heading for s in
            ('department of economics', 'delhi school of economics', 'university of delhi'))
            or re.search(r'\b(?:sociology|geography|commerce|business economics|pre[- ]?ph\.?d)\b', heading)):
        return None
    degree = _kind(start[1])
    if hints and hints != {degree}:
        return None
    found = _DETAILS.match(text, start.end())
    if not found:
        return None
    name, thesis = found['name'].strip(), found['title'].strip()
    words = re.findall(r'[A-Za-zÀ-ž]+', name)
    if (not 2 <= len(words) <= 9 or max(map(len, words)) < 3 or
            re.search(r'\b(and|or|mr|mrs|ms|dr|prof|topic|candidate)\b', name, re.I)
            or len(thesis.split()) < 2 or re.search(r'[\x00-\x1f\ufffd_]|https?:|@', thesis, re.I)):
        return None
    try:
        scheduled = date(int(found['year']), int(found['month']), int(found['day']))
    except ValueError:
        return None
    return dict(degree=degree, name=name, thesis=thesis, date=scheduled.isoformat(), dse_url=url)


def _links(base, html):
    if base != MEDIA:
        return Page(html).links
    items = json.loads(html)
    if not isinstance(items, list):
        raise ValueError('Invalid media listing')
    links = []
    for item in items[:20]:
        if not isinstance(item, dict):
            continue
        title = item.get('title')
        label = title.get('rendered') if isinstance(title, dict) else ''
        links.append((item.get('source_url'), label))
    return links


def _fetch(url, field):
    try:
        response = department_fetch(url)
        if response.get('status') == 'ok' and response.get('url', url) == url:
            value = response.get(field)
            if isinstance(value, str):
                return value
    except (OSError, ValueError, TimeoutError):
        pass
    return ''


def discover_dse():
    """Return candidate notices and aggregate diagnostics without names or document text."""
    targets = {}
    listings = defaultdict(set)
    failed = 0
    for base in LISTS:
        body = _fetch(base, 'html')
        if not body:
            failed += 1
            continue
        try:
            links = _links(base, body)
        except (ValueError, RecursionError, AssertionError):
            failed += 1
            continue
        for href, label in links:
            if not isinstance(href, str) or not isinstance(label, str):
                continue
            try:
                parts = urlsplit(urljoin(base, href))
            except ValueError:
                continue
            if (not department_url(parts.geturl()) or parts.query
                    or parts.fragment or not _UPLOAD.fullmatch(parts.path)):
                continue
            hint = label + ' ' + parts.path.rsplit('/', 1)[1].replace('_', ' ')
            if not re.search(r'\bviva\b', hint, re.I) or re.search(r'\b(?:pre[- ]?ph\.?d|admission)\b', hint, re.I):
                continue
            listings[parts.geturl()].add(base)
            targets.setdefault(parts.geturl(), set()).update(_kind(m[0]) for m in _DEGREE.finditer(hint))

    # Duplicate links and repeated PDFs are common. Hold conflicting dates or titles.
    people = defaultdict(dict)
    held = 0
    for url, hints in list(targets.items())[:LIMIT]:
        notice = _parse(_fetch(url, 'pdf_text'), url, hints)
        if not notice:
            held += 1
            continue
        name, thesis = (re.sub(r'\W+', '', notice[k].casefold()) for k in ('name', 'thesis'))
        # Count distinct listing URLs for this exact PDF. Multiple anchors on
        # one page and equivalent notices under other names do not add votes.
        notice['listings'] = len(listings[url])
        group = people[notice['degree'], name]
        key = (thesis, notice['date'])
        if key not in group or group[key]['listings'] < notice['listings']:
            group[key] = notice
    titles = Counter(title for group in people.values() for title, _ in group)
    candidates = []
    for group in people.values():
        title = next(iter(group))[0]
        if len(group) != 1 or titles[title] > 1:
            held += len(group)
        else:
            candidates.extend(group.values())
    notes = [f'DSE listing failures {failed}', f'DSE PDFs checked {min(len(targets), LIMIT)}',
             f'DSE notices held {held}', f'DSE PDFs beyond limit {max(0, len(targets) - LIMIT)}']
    return candidates, notes
