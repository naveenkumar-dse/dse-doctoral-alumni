"""Search remaining records after the ordinary audit. Write only read-only reports."""
import csv
import json
import os
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import du_directory
import scholarly_index
from directory import Directory, protected, domain, institution
from evidence import Page
from reader import fetch
from record_evidence import (CATALOGUES, catalogue_index, in_catalogue, citation_urls,
                             page_evidence, named_reference)
from scan import inputs
from search_profiles import extra_links, public_ids

REPORT = Path('out')
MAX_CITATIONS = 250
MAX_LINKS = 40
MAX_SECONDS = 280
PERSON = {'Additional profile heading','Additional CV heading','named official page found',
          'named personal page found','DU staff page','DU college staff page','RePEc author profile',
          'Institutional biography heading','Linked profile heading','Biographical heading'}
LIST = {'DSE staff list','DU staff list','DU college staff list','Other staff list'}
LIBRARY = {'Library author and title','Library author only'}
WORK = {'RePEc institution matches','author and institution'}
PUBLICATION = {'author name'}


def search_catalogues(people):
    indices=[]
    for url in CATALOGUES:
        data=fetch(url)
        if data['status']=='ok' and data['url']==url and data.get('pdf_text'):
            index=catalogue_index(data['pdf_text'])
            if len(index)>100:indices.append(index)
    return ({k:in_catalogue(p,indices) for k,p in people.items()},
            dict(requests=len(CATALOGUES),readable=len(indices)))


def queue_sources(people,existing):
    """Prioritise staff and biographical pages, then rotate the remaining citations."""
    tasks=defaultdict(list)
    for key,p in people.items():
        possible=[]
        for url in citation_urls(p):
            if url in existing[key]:continue
            path=urlsplit(url).path.lower()
            named=any(term in path for term in ('/staff','/faculty','/author','/people','/profile','/team','/bio'))
            order=0 if named else 1 if institution(url) else 2
            possible.append((order,url))
        for rank in (0,1,2):
            items=[u for score,u in possible if score==rank]
            if items:
                shift=(date.today().toordinal()//30)%len(items)
                tasks[key].extend(items[shift:]+items[:shift])
    # Give each entry a turn before scheduling a second or third source.
    keys=sorted(tasks)
    if keys:
        shift=(date.today().toordinal()//30*29)%len(keys)
        keys=keys[shift:]+keys[:shift]
    urls=defaultdict(set)
    for i in range(4):
        for k in keys:
            if i>=len(tasks[k]):continue
            url=tasks[k][i]
            if url in urls or len(urls)<MAX_CITATIONS:urls[url].add(k)
    return urls


def search_citations(people,existing):
    results=defaultdict(set)
    counts=Counter()
    deadline=monotonic()+MAX_SECONDS
    urls=queue_sources(people,existing)
    new=defaultdict(set)
    limited=set()
    def scan_host(batch):
        # At most one request at a time to each host. Other hosts can proceed.
        observations=[]
        for url,targets,follow in batch:
            if monotonic()>=deadline or domain(url) in limited:
                observations.append(('skipped',{},{}))
                continue
            signals=defaultdict(set)
            refs=defaultdict(set)
            try:
                data=fetch(url)
                status=data['status']
                if status=='http_429':limited.add(domain(url))
                if status!='ok' or domain(data['url'])!=domain(url):
                    observations.append(('unavailable',{},{}))
                    continue
                pdf=bool(data.get('pdf_text'))
                page=Page(data.get('html',''))
                if pdf:page.lines=data['pdf_text'].splitlines()[:2200]
                text=' '.join(page.lines)
                for key in targets:
                    p=people[key]
                    heading=page_evidence(p,page,pdf)
                    if heading:
                        heading_label=('Additional CV heading' if pdf else
                                       'Linked profile heading' if follow else
                                       'Institutional biography heading' if institution(url) else
                                       'Biographical heading')
                        signals[key].add(heading_label)
                        if not pdf:
                            if public_ids(page,p):signals[key].add('Public LinkedIn reference')
                            if not follow:
                                for ref in extra_links(p,page,data['url']):
                                    if ref not in existing[key] and ref not in urls:
                                        refs[ref].add(key)
                    elif named_reference(p,text):
                        signals[key].add('Document mentions name')
                observations.append(('readable',signals,refs))
            except (ValueError,UnicodeError,IndexError,TypeError,AttributeError,
                    AssertionError,RecursionError,OSError,KeyError):
                observations.append(('unavailable',{},{}))
        return observations

    for hop,batch in enumerate((urls,new)):
        hosts=defaultdict(list)
        for url,targets in batch.items():hosts[domain(url)].append((url,targets,hop))
        with ThreadPoolExecutor(max_workers=4) as pool:
            for observations in pool.map(scan_host,sorted(hosts.values(),key=len,reverse=True)):
                for status,signals,refs in observations:
                    counts[status]+=1
                    for k,found in signals.items():results[k].update(found)
                    for ref,targets in refs.items():
                        if ref in new or len(new)<MAX_LINKS:new[ref].update(targets)
    counts['requests']=counts['readable']+counts['unavailable']
    counts['eligible_entries_with_citations']=len(set().union(*urls.values()))
    counts['followed_links']=len(new)
    return results,dict(counts)


def direct(row):
    return int(row['Name matches on HTML'])+int(row['CV name matches'])>0


def classify(signals):
    if PERSON & signals:return 'Additional named page or CV'
    if LIST & signals:return 'Staff list'
    if LIBRARY & signals:return 'Library catalogue'
    if PUBLICATION & signals:return 'Publication index'
    if 'Document mentions name' in signals:return 'Document mention'
    return 'No further name match'


def audit(directory,rows,services=None):
    if set(directory.people)!=set(rows):raise ValueError('Audit and directory entries differ')
    people={k:p for k,p in directory.people.items() if not protected(p) and not direct(rows[k])}
    evidence=defaultdict(set)
    stats={}
    for k in people:
        r=rows[k]
        if r['Staff lists with matching names']:evidence[k].add('Other staff list')
        evidence[k].update(x for x in r['Public profile search'].split(', ')
                           if x in PERSON|WORK)
    if services is None:
        original=inputs(directory,people)
        services={'university':du_directory.discover,
                  'library':search_catalogues,
                  'citations':lambda people:search_citations(people,original),
                  'openalex':scholarly_index.discover}
    # A single inaccessible index must not erase coverage from the others.
    if people:
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks={name:pool.submit(fn,people) for name,fn in services.items()}
            for name,job in tasks.items():
                try:
                    results,counts=job.result()
                    for k,signals in results.items():
                        if k in people:evidence[k].update(signals)
                    stats[name]=counts
                except Exception:
                    stats[name]={'error':1}
    outcomes={}
    for k,p in directory.people.items():
        outcomes[k]=('Historical record excluded' if protected(p) else
                     'Original named page or CV' if direct(rows[k]) else classify(evidence[k]))
    disjoint=Counter(outcomes.values())
    overlapping=Counter(label for result in evidence.values() for label in result)
    flags={k for k in people if outcomes[k]=='No further name match'}
    summary=dict(initial_named_pages=disjoint['Original named page or CV'],
                 publication_authority=False,
                 total=len(rows),targeted=len(people),remaining=len(flags),
                 additional_names=len(people)-len(flags),outcomes=dict(disjoint),
                 additional_person_pages=sum(bool(s & PERSON) for s in evidence.values()),
                 by_signal=dict(overlapping),services=stats)
    assert sum(disjoint.values())==len(rows)
    return outcomes,evidence,summary


def write(directory,folder):
    with (folder/'profiles.csv').open(encoding='utf-8-sig',newline='') as f:
        rows={r['Directory ID']:r for r in csv.DictReader(f)}
    outcomes,evidence,summary=audit(directory,rows)
    with (folder/'deeper-search.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['Directory ID','Name','Coverage','Additional evidence','Initial source result','Publication decision'])
        for k,row in rows.items():
            writer.writerow([k,row['Name'],outcomes[k],', '.join(sorted(evidence.get(k,()))),
                             row['Source results'],row['Decision']])
    (folder/'coverage.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
            f.write('\n## Additional searches\n\n')
            f.write(f"Of {summary['targeted']} entries without an initial page or CV match, "
                    f"{summary['additional_person_pages']} had another named page or CV. "
                    f"{summary['remaining']} had no further name match. "
                    "A name in a catalogue, publication or roster cannot establish a current appointment.\n\n")
            f.write('| First available evidence per entry | Entries |\n|---|---:|\n')
            for label,count in sorted(summary['outcomes'].items()):f.write(f'| {label} | {count} |\n')
            f.write('\nSee deeper-search.csv for all evidence types. These checks cannot change the directory.\n')
            for name,metrics in summary['services'].items():
                if any(metrics.get(k) for k in ('error','errors','unavailable','skipped','timed_out','rate_limited')):
                    f.write(f'\n{name.capitalize()} had incomplete coverage. See coverage.json for details.\n')
    return summary


if __name__=='__main__':
    print(json.dumps(write(Directory(Path('index.html').read_text()),REPORT),sort_keys=True))
