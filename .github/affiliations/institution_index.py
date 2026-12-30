"""Search public employer sitemaps locally by full name. A path is only a lead."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from re import finditer, fullmatch, search, sub, I
from time import monotonic
from urllib.parse import urljoin, urlsplit, unquote
from directory import ORG, domain, institution, protected, norm
from reader import fetch_sitemap, safe_url
from watch import names

MAX_ROOTS = 140
MAX_CHILDREN = 66
MAX_SECONDS = 250
PROFILE = r'people|faculty|staff|researchers?|experts?|profiles?|members?|team|economists?|biograph(?:y|ies)|persons?|authors?|employee[s]?'
EXCLUDE = r'news|events?|obituar(?:y|ies)|publications?|past|retired|former|alumni|archives?|media|gallery|courses?|seminars?|in-memoriam|downloads?|memorial|wp-content|login|admin'

def path_name(url):
    parts = unquote(urlsplit(url).path).strip('/').split('/')
    if not 2 <= len(parts) <= 10 or any(x in ('','.','..') for x in parts):
        return ''
    if any(fullmatch(EXCLUDE, x, I) for x in parts):
        return ''
    if not any(search(r'(?:^|[-_])(?:'+PROFILE+r')(?:[-_]|$)', x, I) for x in parts[:-1]):
        return ''
    name = sub(r'\.(html?|php|aspx?)$', '', parts[-1], flags=I)
    name = sub(r'^(?:(?:dr|professor|prof|mr|ms|mrs) )+', '', norm(name))
    if not fullmatch(r'[a-z]+(?: [a-z]+)+', name) or len(name) > 90:
        return ''
    return name.replace(' ', '')

def urls(raw, source):
    # Read literal locations only. Never evaluate XML entities, stylesheets or scripts.
    if not search(r'<(?:[a-z]+:)?(?:urlset|sitemapindex)\b',raw[:2048],I):
        return
    for match in finditer(r'<(?:[a-z]+:)?loc>\s*([^<\s]{1,500})\s*</(?:[a-z]+:)?loc>',raw,I):
        url=unescape(match[1])
        try:
            p=urlsplit(url)
            if (p.scheme=='https' and not p.query and not p.fragment and domain(url)==domain(source)
                    and not search(r'[\s\\@]|%2f|%5c|%00|%0[ad]',url,I)):
                yield url
        except (ValueError, UnicodeError):
            continue

def lookup(people,roots=None):
    if roots is None:
        roots=[urljoin(v['home'],'/sitemap.xml') for v in ORG.values()]
    roots=sorted(set(roots))[:MAX_ROOTS]
    index=defaultdict(set)
    for key,p in people.items():
        if not protected(p):
            for label in names(p):
                index[label].add(key)
    hits=defaultdict(set)
    stats=dict(requests=0,roots=0,readable=0,errors=0,matched=0,ambiguous=0,timed_out=0)
    if not index:
        return {},stats
    deadline=monotonic()+MAX_SECONDS

    def examine(url):
        if monotonic()>=deadline:
            return None
        try:
            data=fetch_sitemap(url)
            if (data['status']!='ok' or domain(url)!=domain(data['url']) or
                    not search(r'<(?:[a-z]+:)?(?:urlset|sitemapindex)\b',data['xml'][:2048],I)):
                return False
            children=set()
            found=set()
            for link in urls(data['xml'],url):
                if fullmatch(r'/[a-z0-9_./-]{1,230}\.xml', urlsplit(link).path, I):
                    if search(PROFILE,link.split('/')[-1],I) and safe_url(link):
                        children.add(link)
                    continue
                name=path_name(link)
                if name in index and safe_url(link) and institution(link)==institution(url):
                    found.add((name,link))
            return sorted(children)[:2],found
        except (ValueError,IndexError,KeyError,UnicodeError,TypeError,OSError):
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        for phase in range(2):
            todo=roots if not phase else sorted(children)[:MAX_CHILDREN]
            children=set()
            for item in pool.map(examine,todo):
                if item is None:
                    stats['timed_out']=1
                    continue
                stats['requests']+=1
                if not item:
                    stats['errors']+=1
                    continue
                stats['readable']+=1
                if not phase:
                    stats['roots']+=1
                children.update(item[0])
                for name,url in item[1]:
                    for k in index[name]:
                        hits[(k,institution(url))].add(url)
    found=defaultdict(list)
    for (key,org),options in sorted(hits.items()):
        if len(options)==1 and org:
            found[key].extend(options)
        else:
            stats['ambiguous']+=1
    stats['matched']=len(found)
    return dict(found),stats
