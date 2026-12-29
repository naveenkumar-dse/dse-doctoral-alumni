"""The three directory formats. Read JSON literals, never execute the site."""
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit, urldefrag

HERE = Path(__file__).resolve().parent
ORG = json.loads((HERE/'institutions.json').read_text())
EXTRA = json.loads((HERE/'sources.json').read_text())
GROUPS = {'phd':'data', 'faculty':'register', 'mphil':'students'}

def norm(text):
    value = unicodedata.normalize('NFKD', text or '').encode('ascii','ignore').decode()
    return ' '.join(re.findall('[a-z0-9]+', value.lower()))

def tidy(url):
    if not isinstance(url, str):
        return ''
    return re.sub('^http:', 'https:', urldefrag(url.strip()).url)

def domain(url):
    return (urlsplit(url).hostname or '').removeprefix('www.').lower()

def belongs(host, root):
    return bool(host and root) and (host == root or host.endswith('.' + root))

def institution(url):
    host = domain(url)
    matches = [(len(h), key) for key, meta in ORG.items()
               for h in [key] + meta.get('hosts', []) if belongs(host, h)]
    return max(matches)[1] if matches else ''

def employer(p):
    return (p.get('last') if p.get('current') is True else p.get('current')) or ''

def title(p):
    return (p.get('rank') if p.get('serving') else p.get('currentRole') or p.get('role')) or ''

def identity(p):
    return norm(p['name']).replace(' ','')

def json_line(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',',':')).replace('</',r'<\/')

class Directory:
    def __init__(self, html):
        self.html = html
        self.sections, self.people, self.groups = {}, {}, defaultdict(list)
        for group, variable in GROUPS.items():
            matches = list(re.finditer(r'(?m)^ *const '+variable+r'=(.+);$', html))
            if len(matches) != 1:
                raise ValueError('Unexpected directory format: ' + variable)
            m = matches[0]
            raw = json.loads(m[1])
            if json_line(raw) != m[1]:
                raise ValueError('Unexpected JSON formatting: ' + variable)
            self.sections[group] = (m.span(1),raw)
            rows = raw['people'] if group == 'faculty' else raw
            if not rows:
                raise ValueError('Empty section: ' + group)
            for p in rows:
                key = group + ':' + p['slug' if group=='faculty' else 'id']
                if key in self.people or not p['name']:
                    raise ValueError('Duplicate key or missing name')
                self.people[key] = p
                self.groups[identity(p)].append(key)
        self.countries = set(re.findall(r"'([^']+)':\[",html.split('const points={',1)[1].split('};',1)[0]))

    def render(self):
        out = self.html
        for (a,b),raw in sorted(self.sections.values(), reverse=True):
            out = out[:a]+json_line(raw)+out[b:]
        return out

    def linked(self, keys):
        # Match an explicit alumni cross-reference or a shared person-specific identifier.
        if len({k.split(':')[0] for k in keys}) != len(keys):
            return False
        rows = [self.people[k] for k in keys]
        for p in rows[1:]:
            a = rows[0]
            if a.get('id') and p.get('alumnus') == a['id']:
                continue
            if not any(a.get(k) and a[k]==p.get(k) for k in ('academicSite','email')):
                return False
        return True

def seeds(key, p):
    # Use only references stored in this repository, never a web search by name alone.
    urls = {}
    def add(url, kind):
        u = tidy(url)
        if not u.startswith('https://') or (kind!='personal' and u.rstrip('/')==tidy(p.get('home')).rstrip('/')):
            return
        if re.search(r'\.(pdf|docx?)(?:[/?]|$)',u,re.I): kind='cv'
        urls.setdefault(u,kind)
    for kind, links in EXTRA.get('profiles',{}).get(key,{}).items():
        for url in links: add(url,kind)
    for field in ('academicSite','website'):
        add(p.get(field),'personal')
    for field in ('staffPage','professionalPage','professional','contact','linkedin'):
        add(p.get(field),'official' if institution(p.get(field) or '') else 'lead')
    for field in ('profile','personal'):
        pair=p.get(field)
        if pair:
            add(pair[1], 'official' if institution(pair[1]) else 'personal' if field=='personal' else 'lead')
    if p.get('affiliationRef'):
        add(p['sources'][p['affiliationRef']-1][1],'official')
    add(p.get('cv'),'cv')
    if key.startswith('phd:'):
        for label, url, *_ in p.get('sources',[]):
            if re.search(r'\b(cv|curriculum vitae|staff profile|faculty profile|personal website|professional profile|biography|institutional profile)\b',label,re.I):
                add(url,'official' if institution(url) else 'lead')
    return urls

def protected(p):
    return bool(p.get('deceased') or p.get('memorial') or p.get('notable'))

def independent(a,b):
    # Treat two pages of the same organisation or a single hosting service as one publisher.
    x,y=domain(a),domain(b)
    def root(host):
        parts=host.split('.')
        return '.'.join(parts[-3:] if len(parts)>2 and parts[-2] in {'gov','edu','co','org','ac','res'} else parts[-2:])
    return bool(x and y and root(x)!=root(y) and (not institution(a) or institution(a)!=institution(b)))
