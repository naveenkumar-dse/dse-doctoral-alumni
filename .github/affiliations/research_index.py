"""Find public homepage leads in the RePEc author register. No contact details leave the reader."""
from collections import defaultdict
from datetime import date
from html.parser import HTMLParser
import re
from string import ascii_uppercase
from time import monotonic
from urllib.parse import urlsplit

from directory import belongs, domain, institution, norm, protected, tidy
from evidence import Page
from reader import fetch, safe_url

_ROOT = 'https://econpapers.repec.org'
_LETTERS = tuple(_ROOT + ('/RAS/' if c == 'A' else '/RAS/default' + c + '.htm')
                 for c in ascii_uppercase)
_MAX_PROFILES = 100
_SECONDS = 180


def _names(person):
    aliases = person.get('aliases') or person.get('alias') or []
    if isinstance(aliases, str):
        aliases = re.split(r'[·|]', aliases)
    labels = (norm(x) for x in [person['name'], *aliases] if isinstance(x, str))
    return {s for s in labels if len(s) <= 90 and re.fullmatch('[a-z ]+', s)
            and len(s.split()) >= 2 and any(len(w) >= 3 for w in s.split())}


class _Index(HTMLParser):
    """Stream the full surname index. A general profile parser truncates long link lists."""
    def __init__(self, wanted):
        super().__init__()
        self.wanted = wanted
        self.matches = defaultdict(set)
        self.href = ''
        self.label = ''

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            self.href = href if re.fullmatch(r'/RAS/p[a-z]{2}[0-9]{1,7}\.htm', href) else ''
            self.label = ''

    def handle_data(self, data):
        if self.href:
            self.label = (self.label + data)[:180]

    def handle_endtag(self, tag):
        if tag == 'a' and self.href:
            surname, sep, given = self.label.partition(',')
            label = norm(given + ' ' + surname)
            if sep and ',' not in given and label in self.wanted and len(self.matches[label]) < 2:
                self.matches[label].add(_ROOT + self.href)
            self.href = ''


def _homepages(raw, expected):
    # Only accept the labelled homepage cell on the named record. Ignore research
    # citations, department homepages, tracking links and other navigation.
    page = Page(raw)
    if not any(h.startswith('Details about ') and norm(h[14:]) in expected for h in page.heads[:4]):
        return []
    matches = []
    # EconPapers wraps the author's contact table in another table.
    pattern = r'<tr\b[^>]*>\s*<td\b[^>]*>\s*Homepage:\s*</td>\s*<td\b[^>]*>(.*?)</td\s*>'
    for row in re.findall(pattern, raw[:48000], re.I | re.S):
        cell = Page(row)
        for href, label in cell.links:
            try:
                url = tidy(href)
                parts = urlsplit(url)
                if (len(url) > 500 or not url.startswith('https://') or not safe_url(url)
                        or parts.query or parts.fragment or not parts.hostname
                        or belongs(domain(url), 'repec.org') or tidy(label) != url
                        or (institution(url) and parts.path in ('', '/'))
                        or re.search(r'\.(?:pdf|docx?)$', parts.path, re.I)):
                    continue
                if url not in matches:
                    matches.append(url)
                    if len(matches) == 2:
                        return matches
            except (ValueError, UnicodeError):
                continue
    return matches


def discover(people):
    """Compare names locally, with one shared request per index and matched author page."""
    stats = dict(requests=0, eligible=0, indices=0, matched=0, ambiguous=0,
                 profiles=0, entries_with_links=0, errors=0, timed_out=0)
    deadline = monotonic() + _SECONDS
    names = {key: _names(person) for key, person in people.items() if not protected(person)}
    stats['eligible'] = len(names)
    wanted = set().union(*names.values())
    found = {}
    if not wanted:
        return found, stats
    failures = 0

    def read(url):
        nonlocal failures
        stats['requests'] += 1
        try:
            data = fetch(url)
            if data.get('status') == 'http_429':
                failures = 4
            if data.get('status') == 'ok' and data.get('url') == url and data.get('html'):
                failures = 0
                return data['html']
        except (ValueError, TypeError, OSError):
            pass
        failures += 1
        stats['errors'] += 1
        return ''

    def stop():
        if monotonic() >= deadline:
            stats['timed_out'] = 1
        return failures >= 4 or stats['timed_out']

    by_name = defaultdict(set)
    pages = set(_LETTERS)
    for url in _LETTERS:
        if url not in pages:
            continue
        if stop():
            break
        raw = read(url)
        if not raw:
            continue
        try:
            if url == _LETTERS[0]:
                # Some surname initials share a page, e.g. Q and R. Only honour
                # complete navigation and a subset of the fixed index URLs.
                nav = re.findall(r"""<a href=['"](/RAS/(?:default[A-Z]\.htm)?)#([A-Z])['"]>\2</a>""", raw)
                if {c for path, c in nav} == set(ascii_uppercase):
                    pages.intersection_update(_ROOT + path for path, c in nav)
            index = _Index(wanted)
            index.feed(raw)
            index.close()
            for name, links in index.matches.items():
                by_name[name].update(links)
            stats['indices'] += 1
        except (ValueError, AssertionError, RecursionError):
            stats['errors'] += 1
    profiles = defaultdict(list)
    for key, variants in names.items():
        urls = set().union(*(by_name.get(n, set()) for n in variants))
        if len(urls) == 1:
            profiles[urls.pop()].append(key)
            stats['matched'] += 1
        elif urls:
            stats['ambiguous'] += 1
    ordered = sorted(profiles)
    if ordered:
        # Vary the starting record across checks if a slow host exhausts the time budget.
        offset = (date.today().toordinal() // 30 * 37) % len(ordered)
        ordered = ordered[offset:] + ordered[:offset]
    for url in ordered[:_MAX_PROFILES]:
        if stop():
            break
        raw = read(url)
        if not raw:
            continue
        stats['profiles'] += 1
        try:
            for key in profiles[url]:
                links = _homepages(raw, names[key])
                if links:
                    found[key] = links
        except (ValueError, AssertionError, RecursionError, TypeError, IndexError):
            stats['errors'] += 1
    stats['entries_with_links'] = len(found)
    return found, stats
