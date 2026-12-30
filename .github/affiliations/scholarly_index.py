"""Look for author names in OpenAlex. A publication cannot establish a current post."""
from collections import defaultdict, deque
from contextlib import closing
import http.client
import json
import re
import threading
import time
from urllib.parse import urlencode

from directory import ORG, employer, norm, protected
import reader

_HOST = 'api.openalex.org'
_AGENT = 'DSEAffiliationChecker/1.0 (https://github.com/naveenkumar-dse/dse-doctoral-alumni)'
_BATCH = 12
_PAGE = 200
_MAX_REQUESTS = 80
_SECONDS = 540
_DELAY = 1.1


def _path(names):
    # The quoted phrases limit false positives in a batch. The reader checks
    # complete names again locally, as the search service may return variants.
    terms = '|'.join('"' + name + '"' for name in names)
    return '/authors?' + urlencode({'filter':'display_name.search:' + terms,
                                   'select':'id,display_name,affiliations', 'per_page':_PAGE})


def _request(path, end):
    # Fixed endpoint, no credentials, no redirects. The remaining public budget
    # belongs to the network and can be exhausted by another client.
    with closing(http.client.HTTPSConnection(_HOST)) as conn:
        conn.auto_open = False
        conn.sock = reader._connect(_HOST, end)
        conn.request('GET', path, headers={'User-Agent':_AGENT, 'Accept':'application/json',
                                          'Accept-Encoding':'identity'})
        with conn.getresponse() as response:
            if response.status != 200:
                return response.status, None, False
            if (response.headers.get_content_type() != 'application/json'
                    or response.getheader('Content-Encoding','identity').lower() != 'identity'
                    or int(response.getheader('Content-Length','0')) > reader._LIMIT):
                return 0, None, False
            body = response.read(reader._LIMIT + 1)
            if len(body) > reader._LIMIT:
                return 0, None, False
            remaining = float(response.getheader('X-RateLimit-Remaining-USD','1'))
            cost = float(response.getheader('X-RateLimit-Cost-USD','0.001'))
            return 200, json.loads(body), remaining < cost


def _lookup(names, deadline):
    end = min(deadline, time.monotonic() + reader._TIMEOUT)
    answer = []

    def run():
        try:
            answer.append(_request(_path(names), end))
        except Exception:
            # A transport failure or invalid API response proves nothing about an author.
            answer.append((0, None, False))

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(max(0, end - time.monotonic()))
    return answer[0] if answer else (-1, None, False)


def _institutions(person):
    current = norm(employer(person))
    if not current:
        return set()
    names = {current}
    for meta in ORG.values():
        variants = {norm(x) for x in [meta['name'], *meta.get('aliases', [])]}
        if current in variants:
            names.update(variants)
    return {x for x in names if len(x.split()) > 1}


def _parse(data, wanted):
    count, rows = data['meta']['count'], data['results']
    if (type(count) is not int or count < 0 or not isinstance(rows,list)
            or len(rows) != min(count, _PAGE)):
        raise ValueError('Incomplete author response')
    by_name = defaultdict(set)
    organisations = defaultdict(set)
    for row in rows:
        key, name = row['id'], row['display_name']
        if (not isinstance(name, str) or not re.fullmatch(r'https://openalex\.org/A[1-9][0-9]*', key)):
            raise ValueError('Invalid author record')
        name = norm(name)
        if name not in wanted:
            continue
        by_name[name].add(key)
        for item in row.get('affiliations') or []:
            label = (item.get('institution') or {}).get('display_name')
            if isinstance(label, str):
                organisations[key].add(norm(label))
    return by_name, organisations, count > _PAGE


def discover(people):
    """Return labels only. The result never enters the appointment decision."""
    deadline = time.monotonic() + _SECONDS
    eligible = {k:p for k,p in people.items() if not protected(p)}
    names, entries = {}, defaultdict(list)
    results = {k:{'index unavailable'} for k in eligible}
    for key, person in eligible.items():
        name = ' '.join(person['name'].split())
        if re.fullmatch(r"[A-Za-z][A-Za-z ’'.-]{1,89}", name):
            label = norm(name)
            names.setdefault(label, name)
            entries[label].append(key)
    labels = sorted(names)
    queue = deque(labels[i:i+_BATCH] for i in range(0,len(labels),_BATCH))
    stats = dict(requests=0, eligible=len(eligible), labels=len(labels), checked=0,
                 matched=0, with_institution=0, ambiguous=0, errors=0, rate_limited=0,
                 timed_out=0, truncated=0, unavailable=0)
    failures = 0
    while queue and stats['requests'] < _MAX_REQUESTS:
        if time.monotonic() + _DELAY >= deadline:
            stats['timed_out'] = 1
            break
        if stats['requests']:
            time.sleep(_DELAY)
        batch = queue.popleft()
        stats['requests'] += 1
        status, data, depleted = _lookup([names[n] for n in batch], deadline)
        if status in (401, 403, 429, 503, -1) or 300 <= status < 400:
            stats['rate_limited'] = int(status == 429)
            stats['timed_out'] = int(status == -1)
            stats['errors'] += 1
            break
        try:
            if status != 200:
                raise ValueError('No author data')
            authors, organisations, truncated = _parse(data,batch)
        except (KeyError, TypeError, AttributeError, ValueError):
            stats['errors'] += 1
            failures += 1
            if depleted or failures >= 3:
                break
            continue
        failures = 0
        # A common name can fill the first page. Retain evident collisions
        # and queue the other names in smaller groups after the first pass.
        pending = []
        stats['truncated'] += int(truncated)
        for name in batch:
            ids = authors[name]
            ambiguous = len(ids)>1 or (bool(ids) and len(name.split())<2)
            if truncated and not ambiguous:
                if len(batch)>1:
                    pending.append(name)
                    continue
                # We cannot rule out namesakes on subsequent pages.
                ambiguous = True
            for key in entries[name]:
                stats['checked'] += 1
                if ambiguous:
                    results[key] = {'ambiguous author'}
                    stats['ambiguous'] += 1
                elif ids:
                    results[key] = {'author name'}
                    stats['matched'] += 1
                    if _institutions(eligible[key]) & organisations[next(iter(ids))]:
                        results[key].add('author and institution')
                        stats['with_institution'] += 1
                else:
                    results[key] = {'no author match'}
        if depleted:
            stats['rate_limited'] = 1
            break
        if pending:
            size = (len(pending)+1)//2 if len(pending)==len(batch) else len(pending)
            queue.extend(pending[i:i+size] for i in range(0,len(pending),size))
    stats['unavailable'] = stats['eligible'] - stats['checked']
    return results, stats
