"""Compare DSE and DU lists with entries at the same institution. No publication authority."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import re
from time import monotonic
from urllib.parse import urljoin, urlsplit

from directory import domain, employer, norm, protected, title
from evidence import Page
from faculty_watch import DU_ECONOMICS, _RANK, _TEMP, _name
from reader import department_fetch, fetch, safe_url


_POINTER = 'https://dse.du.ac.in/Constituent-Departments/Economics'
_FACULTY = 'http://econdse.org/faculty/'
_COLLEGES = """https://aryabhattacollege.ac.in/EconomicsDepartment.aspx
https://jdm.du.ac.in/economics-faculty.php
https://www.kalindicollege.in/department-faculty/?dept=economics
https://lakshmibaicollege.in/index.php/academics/department_details/3
https://zhdce.ac.in/Department_wisefaculty.aspx?dept=ECONOMICS&id=5
https://sbs.du.ac.in/economics-2/
https://shyamlale.du.ac.in/teaching-staff/
https://www.pgdavcollege.in/academics/departments/economics/faculty
https://www.srcc.edu/department-faculty/faculty
https://ipcollege.ac.in/academics/departments/Economics/faculty
https://satyawati.du.ac.in/teaching.php
https://www.dr.du.ac.in/department-faculty?field_department_type_target_id=242
https://www.maitreyi.ac.in/academics/economics/faculty
https://www.dsc.du.ac.in/faculty-profile/?department_type=5726
https://dcac.du.ac.in/home/department/Department-of-Economics
https://ss.du.ac.in/economics-department.php""".splitlines()
_RANK_INLINE = re.compile(r'(.+?) ((?:(?:assistant|associate|senior) )?professor|reader|lecturer)'
                          r'(?: economics)?(?: view(?: profile)?)?$')
_MAX_PAGES = 40
_SECONDS = 160


class _Staff(Page):
    """Keep an anchor tied to the actual row containing its label."""
    def __init__(self, html):
        self.at = defaultdict(set)
        super().__init__(html)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.skip:
            return
        if tag == 'td':
            self.part.append(' ')
        if tag == 'a' and len(self.lines) < 600 and len(self.links) < 400:
            href = dict(attrs).get('href')
            if href:
                self.at[len(self.lines)].add(href)


def _names(person):
    aliases = person.get('alias') or person.get('aliases') or []
    if isinstance(aliases, str):
        aliases = re.split(r'[|·]',aliases)
    result = set()
    for value in [person['name'], *aliases]:
        if isinstance(value, str) and (len(norm(value).split()) >= 2 or
                                      value == person['name'] and person.get('serving')):
            key = _name(value.strip())
            if key:
                result.add(key)
    return result


def _row(page, i):
    raw = page.lines[i]
    if _TEMP.search(norm(raw)) or norm(raw).startswith('designation '):
        return None
    label = re.sub(r'^(?:\d+\.?\s*|name\s*:\s*|(?:shri|mr|ms|mrs|sh)\.?\s+)+', '', raw, flags=re.I)
    name = _name(label)
    following = page.lines[i+1:i+4]
    second = norm(following[0]) if following else ''
    rank = _RANK.fullmatch(second.removeprefix('designation ').removesuffix(' hod'))
    if name and rank:
        return name,rank[1]
    inline = _RANK_INLINE.fullmatch(norm(label))
    if inline:
        return _name(inline[1]),inline[2]
    return None


def _target(source, href):
    try:
        dest = urljoin(source, href)
        if source == _FACULTY:
            if re.fullmatch(r'https?://econdse\.org/[a-zA-Z0-9_-]{2,100}/?',dest):
                return dest
            return ''
        parts = urlsplit(dest)
        if (parts.scheme != 'https' or not safe_url(dest) or parts.fragment or
                domain(dest)!=domain(source) or len(dest)>420 or parts.path in ('','/') or
                re.search(r'login|register|admin|logout|redirect|download',dest,re.I)):
            return ''
        if (re.search(r'\.pdf$',parts.path,re.I) or
                re.search(r'/(?:faculty|profiles?|people|teacher|academics|department|node|index\.php/home/facultyprofileview)',parts.path,re.I)):
            return dest
    except (TypeError,ValueError,UnicodeError):
        pass
    return ''


def _entries(source,page):
    """Do not infer a profile address from a name, or a job from a navigation link."""
    rows=defaultdict(set)
    excluded=False
    for i,line in enumerate(page.lines):
        clean=norm(line)
        if clean in ('regular faculty','permanent faculty','current faculty'):
            excluded=False
        if _TEMP.search(clean) and re.search(r'\bfaculty(?: members)?$',clean):
            excluded=True
        if excluded:
            continue
        parsed=_row(page,i)
        if not parsed:
            continue
        name,rank=parsed
        links=set(page.at[i])
        for offset,label in enumerate(page.lines[i+1:i+5],1):
            if _row(page,i+offset):
                break
            if norm(label) in ('view','view profile','view more','view cv'):
                links.update(page.at[i+offset])
                break
        choices={value for href in links if (value:=_target(source,href))}
        rows[name].add((rank,next(iter(choices)) if len(choices)==1 else ''))
    return {name:next(iter(options)) for name,options in rows.items() if name and len(options)==1}


def _read(url,deadline):
    if monotonic()>=deadline:
        return None
    try:
        response=department_fetch(url) if url==_FACULTY else fetch(url)
        if response.get('status')!='ok' or response.get('url')!=url:
            return False
        if response.get('pdf_text'):
            return response['pdf_text'].splitlines()[:25]
        page=_Staff(response.get('html',''))
        return page if page.lines else False
    except (AssertionError,RecursionError,TypeError,ValueError,KeyError,OSError):
        return False


def _person_page(page,person):
    names=_names(person)
    def matches(line):
        return _name(re.sub(r'^Name\s*:\s*','',line.strip(),flags=re.I)) in names
    if isinstance(page,list):
        return any(matches(line) for line in page) and any('economic' in norm(line) for line in page)
    if any(matches(re.split(r'\s*[|·–—]\s*| - | :: ',heading)[0]) for heading in page.heads[:6]):
        return True
    return any(norm(txt)=='faculty details' and i+1<len(page.lines) and matches(page.lines[i+1])
               for i,txt in enumerate(page.lines[:25]))


def discover(people, profile_links=None):
    """Return search labels and counts. Optionally collect matched HTML profile URLs."""
    deadline=monotonic()+_SECONDS
    stats=dict(requests=0,lists=0,pages=0,errors=0,timed_out=0,eligible=0,matched=0)
    groups=defaultdict(dict)
    labels=defaultdict(set)
    candidates=defaultdict(set)
    colleges={domain(u):u for u in _COLLEGES}
    for key,p in people.items():
        if protected(p):
            continue
        if p.get('serving') or norm(employer(p))=='delhi school of economics':
            groups[_FACULTY][key]=p
            groups[DU_ECONOMICS][key]=p
        elif employer(p) and domain(p.get('home') or '') in colleges:
            groups[colleges[domain(p['home'])]][key]=p
        else:
            continue
        stats['eligible']+=1

    def counted(page):
        if page is None:
            stats['timed_out']=1
            return False
        stats['requests']+=1
        if not page:
            stats['errors']+=1
        return bool(page)

    if _FACULTY in groups:
        pointer=_read(_POINTER,deadline)
        if not (counted(pointer) and isinstance(pointer,Page) and
                any(url=='http://econdse.org/' for url,_ in pointer.links)):
            del groups[_FACULTY]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for source,page in zip(groups,pool.map(lambda u:_read(u,deadline),groups)):
            if not counted(page) or not isinstance(page,Page):
                continue
            if not any('economics' in norm(line).split() for line in page.lines):
                continue
            stats['lists']+=1
            prefix='DSE' if source==_FACULTY else 'DU' if source==DU_ECONOMICS else 'DU college'
            rows=_entries(source,page)
            for key,p in groups[source].items():
                options={rows[name] for name in _names(p) if name in rows}
                if len(options)!=1:
                    continue
                role,url=options.pop()
                labels[key].add(prefix+' staff list')
                expected=norm(title(p)).removesuffix(' of economics')
                if _RANK.fullmatch(expected):
                    labels[key].add(prefix+(' rank agrees' if role==expected else ' rank differs'))
                if url:
                    labels[key].add(prefix+' profile link')
                    # A legacy link may identify a staff card. It cannot authorise a request.
                    if source!=_FACULTY:
                        candidates[url].add((key,prefix))
        targets=[url for url,keys in candidates.items() if
                 len({norm(people[key]['name']) for key,_ in keys})==1][:_MAX_PAGES]
        for url,page in zip(targets,pool.map(lambda u:_read(u,deadline),targets)):
            if not counted(page):
                continue
            stats['pages']+=1
            for key,prefix in candidates[url]:
                if _person_page(page,people[key]):
                    labels[key].add(prefix+' staff page')
                    # _read rejects redirects, so url is also the final URL.
                    if (profile_links is not None and isinstance(page, Page) and
                            url not in groups and not urlsplit(url).path.lower().endswith('.pdf') and
                            len(_entries(url, page)) <= 1):
                        profile_links.setdefault(key, set()).add(url)
    stats['matched']=len(labels)
    return dict(labels),stats
