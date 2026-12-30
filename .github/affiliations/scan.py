"""Fetch external evidence with no repository credentials. Downloaded content stays in memory."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from time import sleep
from directory import EXTRA, protected, seeds, identity, norm, domain, institution, tidy
from evidence import Page, source_links, analyse, has_name
from reader import safe_url, fetch
import watch
import search_profiles
from record_evidence import page_evidence
from discovery import confirm_profiles

_MAX_REQUESTS=1200
_MAX_RETRIES=16
_TRANSIENT={'network','timeout','http_408','http_500','http_502','http_503','http_504'}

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

def load(urls,cache,retried=None):
    # Avoid queuing a whole university behind simultaneous requests for the same host.
    if retried is None:retried=set()
    hosts={}
    for url in sorted(set(urls)-set(cache)):
        if safe_url(url):hosts.setdefault(domain(url),[]).append(url)
        else:cache[url]=(Page(),{'status':'blocked'})
    tasks=[ls[i] for i in range(max(map(len,hosts.values()),default=0)) for ls in hosts.values() if i<len(ls)]
    if len(cache)+len(tasks)+len(retried)>_MAX_REQUESTS:raise ValueError('Too many requests for one audit')
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs={pool.submit(get,u):u for u in tasks}
        for f in as_completed(jobs):cache[jobs[f]]=f.result()
        # Retry one URL per host across both passes. A retry replaces the first
        # observation and cannot serve as independent corroboration.
        limited={domain(u) for u,(_,meta) in cache.items() if meta['status']=='http_429'}
        retry=[]
        for u in tasks:
            if len(retried)>=min(_MAX_RETRIES,_MAX_REQUESTS-len(cache)):break
            host=domain(u)
            if host in retried or host in limited or cache[u][1]['status'] not in _TRANSIENT:continue
            retried.add(host)
            retry.append(u)
        if retry:
            sleep(2)
            for u,result in zip(retry,pool.map(get,retry)):cache[u]=result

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

def collect(directory, keys, replay=False, expand=False):
    cache={}
    retried=set()
    urls=inputs(directory,keys)
    anchors={k:dict(u) for k,u in urls.items()}
    # Re-discover from the same catalogue on the second read-only runner.
    rosters=EXTRA['rosters']
    if replay:
        # Never parse downloaded PDFs in the job eligible to publish.
        for k in urls:urls[k]={u:t for u,t in urls[k].items() if t!='cv'}
    load([u for batch in urls.values() for u in batch]+rosters,cache,retried)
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
    load([u for batch in urls.values() for u in batch],cache,retried)
    facts=watch.AuditFacts()
    if not replay:
        watch.compare(facts,directory,urls,rosters,cache)
    candidates={}
    registry={}
    authors={}
    facts.search_stats={}
    facts.search_results={}
    if expand:
        people={k:directory.people[k] for k in urls if not protected(directory.people[k])}
        baseline=set(cache)
        # Keep supplementary searches out of the minimum primary coverage calculation.
        candidates=search_profiles.read_candidates(people,urls,cache,load,retried,facts.search_stats,registry,authors)
    else:
        baseline=set(cache)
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
            ev['anchor']=anchors[k].get(u)==kind
            ev['status']='identified' if ev['match'] else 'name_unconfirmed'
            rows.append(ev)
        confirm_profiles(p,rows,cache)
        if expand and not protected(p):
            facts.search_results[k]=search_profiles.investigate(p,candidates.get(k,{}),cache,rows,k,registry.get(k,()))
            # Additional matches never enter the publication evidence rows.
            clues=facts.search_results[k]
            clues.update(authors.get(k,()))
            if not any(r['status'] in ('identified','cv_match') for r in rows):
                for u,kind in links.items():
                    page,result=cache[u]
                    if (result['status']!='ok' or kind not in ('official','personal','cv','lead')
                            or domain(u)!=domain(result['url'])):continue
                    clues.update(page_evidence(p,page,result.get('pdf',False)))
        facts[k]=rows
    facts.search_stats['results']=search_profiles.summary(facts.search_results)
    return facts,Counter(cache[u][1]['status'] for u in baseline),sum(cache[u][1]['status']=='ok' for u in rosters)
