"""Read dated academic records through a separate, read-only Internet Archive client."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import unescape
import json
import re
from time import monotonic
from urllib.parse import urlencode, urlsplit

from directory import domain, institution, norm, tidy
from evidence import Page
from record_evidence import keys, name_key, page_evidence
import reader

_LIST='http://www.econdse.org:80/phds.htm'
_DATES=('20110424063505','20041103014950')
_AWARDS=(8,31,45,46,30,16)
MAX_LOOKUPS=24
MAX_SECONDS=180


def permitted(url):
    """Only clean staff paths from a recognised academic site, without query strings."""
    try:
        p=urlsplit(url)
        return (url.startswith('https://') and len(url)<=360 and reader.safe_url(url)
                and not p.query and not p.fragment and bool(institution(url))
                and domain(url).endswith(('.ac.in','.edu.in','.edu','.ac.uk','.edu.au','.edu.ca'))
                and re.fullmatch(r'/[A-Za-z0-9._~/-]+',p.path) and '..' not in p.path
                and '//' not in p.path and not p.path.lower().endswith('.pdf')
                and not re.search(r'/(?:auth|login|logout|reset|admin|wp-admin|api|account)(/|$)',p.path,re.I))
    except (ValueError,TypeError,AttributeError):
        return False


def timestamp_ok(value):
    if not isinstance(value,str) or not re.fullmatch(r'(?:19|20)\d{12}',value):return False
    try:
        stamp=datetime.strptime(value,'%Y%m%d%H%M%S').replace(tzinfo=timezone.utc)
        return stamp<=datetime.now(timezone.utc)
    except ValueError:
        return False


def records(html):
    """Reject a partial page, changed order of decades, or an unrelated capture."""
    data=re.split(r'<a\s+name="(19[5-9]0|2000)"[^>]*>',html,flags=re.I)
    result={}
    if len(data)!=13 or 'department of economics' not in norm(re.sub('<[^>]+>',' ',data[0])):
        return {}
    for j,total in enumerate(_AWARDS):
        year=int(data[1+j*2])
        if year!=1950+10*j:return {}
        names=re.findall(r'<li\b[^>]*>(.*?)</li>',data[2+j*2],re.I|re.S)
        if len(names)!=total:return {}
        for pos,raw in enumerate(names,1):
            label=unescape(re.sub(r'<[^>]+>','',raw))
            result[year,pos]=name_key(re.sub(r'\s+TOP\s*$','',label,flags=re.I))
    return result


def award_match(p,register):
    for s in p.get('sources',[]):
        if not isinstance(s,list) or len(s)<2 or not all(isinstance(v,str) for v in s[:2]):continue
        m=re.fullmatch(r'Department of Economics, PhD awardees, (\d{4})s, no\. (\d+)',s[0])
        if m and re.fullmatch(r'https://web\.archive\.org/web/\d{14}/'+re.escape(_LIST),s[1]):
            year,pos=map(int,m.groups())
            if p.get('decade')==year and register.get((year,pos)) in keys(p):return True
    return False


class Archive:
    def __init__(self):
        self.hosts={host:reader._Host() for host in ('archive.org','web.archive.org')}
        self.stop=monotonic()+MAX_SECONDS
        self.stats=Counter(requests=0,errors=0)

    def read(self,host,path,mimes):
        if self.stats['rate_limit'] or monotonic()>=self.stop:return ''
        if host not in self.hosts or not path.startswith(('/web/','/wayback/available?')):return ''
        self.stats['requests']+=1
        try:
            status,headers,body,_=self.hosts[host].read('https://'+host+path,
                min(self.stop,monotonic()+reader._TIMEOUT),reader._LIMIT)
            if status==429:self.stats['rate_limit']=1
            if status==200 and headers.get_content_type() in mimes:
                return body.decode(headers.get_content_charset() or 'utf-8','replace')
        except (OSError,ValueError,UnicodeError,LookupError,reader._Stop):
            pass
        self.stats['errors']+=1
        return ''

    def capture(self,url,timestamp):
        if not (url==_LIST and timestamp in _DATES or permitted(url) and
                timestamp_ok(timestamp)):return ''
        # Never follow a redirect, a URL supplied by the API, or a link inside a capture.
        return self.read('web.archive.org','/web/'+timestamp+'id_/'+url,
                         {'text/html','application/xhtml+xml'})

    def lookup(self,url):
        if not permitted(url):return ''
        query=urlencode({'url':url})
        raw=self.read('archive.org','/wayback/available?'+query,{'application/json'})
        if not raw:return ''
        try:
            row=json.loads(raw)['archived_snapshots']
            if not row:return ''
            closest=row['closest']
            stamp=closest['timestamp']
            if (closest['available'] is True and closest['status']=='200'
                    and timestamp_ok(stamp)
                    and closest['url'] in {s+'://web.archive.org/web/'+stamp+'/'+url for s in ('http','https')}):
                return stamp
        except (KeyError,TypeError,ValueError,RecursionError):
            self.stats['errors']+=1
        return ''


def discover(people,links):
    archive=Archive()
    signals=defaultdict(set)
    for timestamp in _DATES:
        try:
            register=records(archive.capture(_LIST,timestamp))
            if not register:continue
            archive.stats['award_rows']=len(register)
            for key,p in people.items():
                if key.startswith('phd:') and award_match(p,register):
                    signals[key].add('DSE award list '+timestamp[:4])
            break
        except (TypeError,ValueError,RecursionError):
            archive.stats['errors']+=1
    by_url=defaultdict(set)
    for key in sorted(people):
        for u in links[key]:
            if permitted(u):
                by_url[u].add(key)
                break
    urls=sorted(by_url)
    if urls:
        start=(datetime.now(timezone.utc).date().toordinal()//30*13)%len(urls)
        urls=urls[start:]+urls[:start]
    archive.stats['eligible_pages']=len(urls)
    for url in urls[:MAX_LOOKUPS]:
        if monotonic()>=archive.stop or archive.stats['rate_limit']:break
        if archive.stats['errors']>=5 and not archive.stats['profiles_read']:break
        stamp=archive.lookup(url)
        if not stamp:continue
        html=archive.capture(url,stamp)
        if not html:continue
        archive.stats['profiles_read']+=1
        try:
            page=Page(html)
            for key in by_url[url]:
                if page_evidence(people[key],page):
                    signals[key].add('Archived staff profile '+stamp[:4])
        except (ValueError,TypeError,RecursionError,AssertionError):
            archive.stats['errors']+=1
    archive.stats['matched']=len(signals)
    return signals,dict(archive.stats)
