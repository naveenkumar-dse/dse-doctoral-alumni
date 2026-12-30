"""Use the public Wikidata register for discovery only. Send public names, never contact details."""
from collections import defaultdict
from contextlib import closing
import http.client
import json
import re
import threading
import time
from urllib.parse import urlencode, urlsplit

from directory import protected, tidy
import reader

_HOST = 'query.wikidata.org'
_AGENT = 'DSEAffiliationChecker/1.0 (https://github.com/naveenkumar-dse/dse-doctoral-alumni)'
_BATCH = 32
_MAX_REQUESTS = 28
_SECONDS = 90
_MAX_ROWS = 1000


def _labels(person):
    aliases = person.get('aliases') or person.get('alias') or []
    if isinstance(aliases, str):
        aliases = re.split(r'[·|]', aliases)
    names = set()
    for label in [person['name'], *aliases]:
        if not isinstance(label, str):
            continue
        label = ' '.join(label.split())
        # Translate a library heading such as DAS (Anaya) into a plain name.
        catalogue = re.fullmatch(r'([A-Z][A-Z -]+) \(([A-Za-z .-]+)\)', label)
        if catalogue:
            label = catalogue[2] + ' ' + catalogue[1].title()
        if (len(label) <= 90 and (len(label.split()) >= 2 or label == person['name'] and label.isalpha() and len(label) >= 4)
                and re.fullmatch(r"[A-Za-z][A-Za-z ’'.-]*", label)):
            names.add(label)
    return names


def _path(labels,expanded=False):
    # Include humans with no links, otherwise a second namesake would be invisible.
    terms = ' '.join(json.dumps(name) + '@en' for name in labels)
    predicate = '(rdfs:label|skos:altLabel)' if expanded else 'rdfs:label'
    query = ('SELECT ?name ?person ?website ?linkedin WHERE { VALUES ?name { ' + terms +
             ' } ?person '+predicate+' ?name ; wdt:P31 wd:Q5 . '
             'OPTIONAL { ?person wdt:P856 ?website } OPTIONAL { ?person wdt:P6634 ?linkedin } '
             '} LIMIT ' + str(_MAX_ROWS + 1))
    return '/sparql?' + urlencode({'format':'json', 'query':query})


def _request(path, end):
    # Fixed endpoint, public addresses and verified TLS only. No redirects or credentials.
    with closing(http.client.HTTPSConnection(_HOST)) as conn:
        conn.auto_open = False
        conn.sock = reader._connect(_HOST, end)
        conn.request('GET', path, headers={'User-Agent':_AGENT, 'Accept-Encoding':'identity',
                                          'Accept':'application/sparql-results+json'})
        with conn.getresponse() as response:
            if response.status != 200:
                return response.status, []
            if (response.headers.get_content_type() not in ('application/sparql-results+json','application/json')
                    or response.getheader('Content-Encoding','identity').lower() != 'identity'
                    or int(response.getheader('Content-Length','0')) > reader._LIMIT):
                return 0, []
            payload = response.read(reader._LIMIT + 1)
            if len(payload) > reader._LIMIT:
                return 0, []
            bindings = json.loads(payload)['results']['bindings']
            if not isinstance(bindings, list) or len(bindings) > _MAX_ROWS:
                return 0, []
            return 200, bindings


def _lookup(labels, deadline, expanded=False):
    end = min(deadline, time.monotonic() + reader._TIMEOUT)
    result = []

    def run():
        try:
            result.append(_request(_path(labels,expanded), end))
        except Exception:
            # DNS, TLS, network and malformed service responses leave this batch unresolved.
            result.append((0, []))

    task = threading.Thread(target=run, daemon=True)
    task.start()
    task.join(max(0, end - time.monotonic()))
    return result[0] if result else (-1, [])


def _homepage(value):
    try:
        url = tidy(value)
        if (url.startswith('https://') and len(url) <= 500 and reader.safe_url(url)
                and not urlsplit(url).query and not re.search(r'[<>"`{}]|\.(?:pdf|docx?)/?$', url, re.I)):
            return url
    except (UnicodeError, ValueError):
        pass
    return ''


def _parse(rows, labels):
    entities = defaultdict(set)
    links = defaultdict(set)
    handles = defaultdict(set)
    for row in rows:
        name, entity = row['name'], row['person']
        label, uri = name['value'], entity['value']
        if (name.get('type') != 'literal' or name.get('xml:lang') != 'en' or label not in labels
                or entity.get('type') != 'uri'
                or not re.fullmatch(r'https?://www\.wikidata\.org/entity/Q[1-9]\d*',uri)):
            raise ValueError('Unexpected Wikidata result')
        qid = uri.rsplit('/',1)[-1]
        entities[label].add(qid)
        website = row.get('website',{})
        if website.get('type') == 'uri':
            url = _homepage(website.get('value'))
            if url:
                links[qid].add(url)
        linkedin = row.get('linkedin',{})
        slug = linkedin.get('value','')
        if linkedin.get('type') == 'literal' and re.fullmatch(r'[a-zA-Z0-9_-]{3,100}', slug):
            handles[qid].add(slug.lower())
    return entities, links, handles


def discover(people, expanded=False):
    """Each lead must still pass independent identity and appointment checks downstream."""
    start = time.monotonic()
    deadline = start + _SECONDS
    names = {k:_labels(p) for k,p in people.items() if not protected(p)}
    if expanded:
        for variants in names.values():
            for name in tuple(variants):
                # Only vary punctuation. Never guess the words behind initials.
                variants.add(name.replace('.',''))
                variants.add(re.sub(r'(?<=\.) (?=[A-Z]\.)','',name))
    labels = sorted(set().union(*names.values()))
    stats = dict(requests=0, eligible=len(names), labels=len(labels), checked=0, matched=0,
                 ambiguous=0, errors=0, rate_limited=0, timed_out=0,
                 entries_with_links=0, entries_with_ids=0)
    checked = set()
    entities, links, handles = defaultdict(set), defaultdict(set), defaultdict(set)
    failures = 0
    for i in range(0, min(len(labels), _MAX_REQUESTS * _BATCH), _BATCH):
        if time.monotonic() + 1 >= deadline:
            stats['timed_out'] = 1
            break
        if i:
            time.sleep(1)
        batch = labels[i:i+_BATCH]
        stats['requests'] += 1
        status, rows = _lookup(batch, deadline, True) if expanded else _lookup(batch, deadline)
        if status in (401, 403, 429, 503) or status == -1 or 300 <= status < 400:
            stats['rate_limited'] = int(status == 429)
            stats['timed_out'] = int(status == -1)
            stats['errors'] += 1
            break
        try:
            if status != 200:
                raise ValueError('Unusable response')
            parsed = _parse(rows, batch)
        except (AttributeError, TypeError, KeyError, ValueError):
            stats['errors'] += 1
            failures += 1
            if failures >= 2:
                break
            continue
        failures = 0
        checked.update(batch)
        for total, partial in zip((entities, links, handles), parsed):
            for key, values in partial.items():
                total[key].update(values)

    results = {}
    for key, variants in names.items():
        if not variants or not variants <= checked:
            continue
        stats['checked'] += 1
        ids = set().union(*(entities[v] for v in variants))
        if len(ids) != 1:
            stats['ambiguous'] += int(bool(ids))
            continue
        stats['matched'] += 1
        qid = ids.pop()
        urls = sorted(links[qid])[:3]
        social = sorted(handles[qid]) if len(handles[qid]) == 1 else []
        if urls or social:
            results[key] = {'urls':urls, 'linkedin':social}
            stats['entries_with_links'] += int(bool(urls))
            stats['entries_with_ids'] += int(bool(social))
    return results, stats
