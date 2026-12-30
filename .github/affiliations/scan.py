"""Fetch external evidence with no repository credentials. Downloaded content stays in memory."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from directory import EXTRA, protected, seeds, identity, norm, domain, institution, tidy
from evidence import Page, source_links, analyse, has_name
from reader import safe_url, fetch
import watch

def get(url):
    data=fetch(url)
    try:
        page=Page(data.pop('html'))
        text=data.pop('pdf_text')
        if text:
            page.lines=text.splitlines()[:200]
            data['pdf']=True
        return page,data
    except (ValueError,TypeError,AssertionError,RecursionError):
        return Page(),{'status':'parse'}

def load(urls,cache):
    # Avoid queuing a whole university behind simultaneous requests for the same host.
    hosts={}
    for url in sorted(set(urls)-set(cache)):
        if safe_url(url):hosts.setdefault(domain(url),[]).append(url)
        else:cache[url]=(Page(),{'status':'blocked'})
    tasks=[ls[i] for i in range(max(map(len,hosts.values()),default=0)) for ls in hosts.values() if i<len(ls)]
    if len(cache)+len(tasks)>1200:raise ValueError('Too many requests for one audit')
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs={pool.submit(get,u):u for u in tasks}
        for f in as_completed(jobs):cache[jobs[f]]=f.result()

def inputs(directory,keys):
    result={}
    for k in keys:
        p=directory.people[k]
        links=seeds(k,p)
        group=directory.groups[identity(p)]
        if len(group)>1 and directory.linked(group):
            for other in group:
                for u,kind in seeds(other,directory.people[other]).items():
                    links.setdefault(u,kind)
        result[k]={} if protected(p) else links
    return result

def collect(directory, keys, replay=False):
    cache={}
    urls=inputs(directory,keys)
    anchors={k:set(u) for k,u in urls.items()}
    rosters=[] if replay else EXTRA['rosters']
    if replay:
        # Never parse downloaded PDFs in the job eligible to publish.
        for k in urls:urls[k]={u:t for u,t in urls[k].items() if t in ('personal','official')}
    load([u for batch in urls.values() for u in batch]+rosters,cache)
    for key,links in urls.items():
        p=directory.people[key]
        if protected(p):continue
        for seed,kind in list(links.items())+[(r,'roster') for r in rosters]:
            page,meta=cache[seed]
            if meta['status']!='ok' or meta.get('pdf') or domain(seed)!=domain(meta['url']):continue
            if kind not in ('roster','official','personal'):continue
            if kind!='roster' and not has_name(p['name'],page):continue
            try:
                discovered=source_links(page,meta['url'],p['name'],kind)
            except (ValueError, TypeError, IndexError, RecursionError):
                continue
            for u,t in discovered.items():
                if len(links)<12 and u.rstrip('/')!=tidy(p.get('home')).rstrip('/'):
                    links.setdefault(u,t)
    load([u for batch in urls.values() for u in batch],cache)
    facts=watch.AuditFacts()
    if not replay:
        watch.compare(facts,directory,urls,rosters,cache)
    for k,links in urls.items():
        p=directory.people[k]
        rows=[]
        for u,kind in sorted(links.items()):
            page,result=cache[u]
            status=result['status']
            if status!='ok':
                rows.append({'seed':u,'kind':kind,'status':status})
                continue
            final=result['url']
            if result.get('pdf') or kind=='cv':
                found=(' '+norm(p['name'])+' ') in (' '+norm(' '.join(page.lines[:30]))+' ')
                rows.append({'seed':u,'kind':'cv','status':'cv_match' if found else 'cv_review'})
                continue
            if domain(u)!=domain(final):
                rows.append({'seed':u,'kind':kind,'status':'domain_change'})
                continue
            try:
                ev=analyse(p,kind,u,page,result)
            except (ValueError, TypeError, IndexError, RecursionError):
                rows.append({'seed':u,'kind':kind,'status':'parse'})
                continue
            if not replay and ev['match'] and kind in ('official','personal','roster'):
                ev['job_label_differs']=watch.title_differs(p,page)
            ev['anchor']=u in anchors[k]
            ev['status']='identified' if ev['match'] else 'name_unconfirmed'
            rows.append(ev)
        facts[k]=rows
    return facts,Counter(m['status'] for _,m in cache.values()),sum(cache[u][1]['status']=='ok' for u in rosters)
