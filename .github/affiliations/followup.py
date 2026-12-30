"""Track unresolved entries over time. Report evidence classes without publishing claims."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urljoin, urlsplit

import archive_profiles
import du_roll
import public_register
from directory import Directory, EXTRA, domain, institution, protected, tidy, norm, employer, title
from evidence import Page, analyse, ORG_NAMES
from reader import fetch, safe_url
from record_evidence import citation_urls, named_reference, page_evidence
from scan import inputs
from search_profiles import references, public_ids, extra_links, linkedin

MAX_INITIAL=180
MAX_NEXT=60
MAX_SECONDS=260
HEADINGS={'CV heading','Academic homepage','Named profile'}
CV_LABEL=re.compile(r'^(?:download |view |my )?(?:cv|curriculum vitae|resume|bio data)(?: pdf)?$')


def sources(key,p,existing):
    result=[]
    for raw in [*references(key,p).get('links',[]),*existing,*citation_urls(p)]:
        try:
            url=tidy(raw)
            loc=urlsplit(url)
            if (not url.startswith('https://') or not safe_url(url) or len(url)>480
                    or not loc.path.strip('/') or url in result or url==du_roll.URL
                    or re.search(r'/(?:login|logout|admin|wp-admin|redirect|signin)(?:/|$)',loc.path,re.I)
                    or (loc.query and not re.fullmatch(r'(?:id|rid)=\d{1,8}|uname=[a-z]{3,48}',loc.query))):
                continue
            result.append(url)
        except (TypeError,ValueError,UnicodeError):
            continue
    return result


def cv_owner(p,lines):
    """Match first and last names in split university CV forms, not a list of students."""
    head=norm(' '.join(lines[:15]))
    if not re.search(r'\b(?:first name|curriculum vitae|resume|cv|faculty profile|bio data)\b',head):
        return False
    if re.search(r'\b(?:supervised|participants|students|attendees|references)\b',head):return False
    for phrase in (head,re.sub(r'\b(?:first name|last name|surname|middle name|given name|title|photograph)\b',' ',head)):
        first=' '.join(phrase.split())
        for name in [p['name']]:
            parts=norm(name).split()
            if (len(parts)>=2 and len(parts[-1])>=3 and
                    re.search(r'(?:^|\bname |\bdr |\bprof |\bms |\bmr |\bcv |\bvitae (?:of )?)'
                              +re.escape(' '.join(parts))+r'\b',first)):
                return True
    return False


def compare(p,page,data,pdf):
    """Compare published details with a named source without inferring a move."""
    org=norm(employer(p))
    if not org:return set()
    role=norm(title(p))
    text=' '+norm(' '.join(page.lines[:40 if pdf else 75]))+' '
    labels=set()
    if ' '+org+' ' in text:labels.add('Institution mentioned')
    if role and ' '+role+' ' in text:labels.add('Title mentioned')
    if pdf:return labels
    url=data['url']
    official=institution(url)
    if official and org in ORG_NAMES[official]:labels.add('Same institution domain')
    if official or url in (p.get('academicSite'),p.get('website')):
        check=analyse(p,'official' if official else 'personal',url,page,data)
        if check['match'] and check['org'] and not check['concern']:
            same=org in ORG_NAMES[check['org']] and norm(check['role'])==role
            labels.add('Appointment wording agrees' if same else 'Appointment wording differs')
    return labels


def classify(p,data):
    """Return fixed labels and bounded outbound leads. Never forward prose or contact data."""
    page=Page(data.get('html',''))
    pdf=bool(data.get('pdf_text'))
    if pdf:page.lines=data['pdf_text'].splitlines()[:2400]
    signals=set()
    links=set()
    ids=set()
    url=data['url']
    heading=page_evidence(p,page,pdf)
    if pdf and (heading or cv_owner(p,page.lines)):
        signals.add('CV heading')
    elif not pdf and heading:
        signals.add('Academic homepage' if url in (p.get('academicSite'),p.get('website')) else 'Named profile')
        ids=public_ids(page,p)
        if len(ids)>1:
            signals.add('Multiple LinkedIn references on page')
            ids=set()
        for link in extra_links(p,page,url):
            links.add(link)
        for href,label in page.links:
            target=tidy(urljoin(url,href))
            loc=urlsplit(target)
            if (CV_LABEL.fullmatch(norm(label)) and domain(target)==domain(url)
                    and target.startswith('https://') and loc.path.lower().endswith('.pdf')
                    and not loc.query and len(target)<=480 and safe_url(target)):
                links.add(target)
    elif named_reference(p,' '.join(page.lines)):
        signals.add('Document or staff listing')
    if pdf and 'CV heading' in signals:
        # Consider only references in the owner's header, never a referee's or coauthor's.
        for raw in re.findall(r'https://[^\s<>"\']{5,350}',' '.join(page.lines[:15])):
            target=raw.rstrip(').,;')
            if linkedin(target):ids.add(linkedin(target))
            elif (safe_url(target) and not urlsplit(target).query and
                      (institution(target) or domain(target) in ('sites.google.com',domain(url))
                       or domain(target).endswith('.github.io'))):
                links.add(target)
    if signals & HEADINGS:signals.update(compare(p,page,data,pdf))
    return signals,sorted(links)[:3],ids


def references_seen(key,p,existing,ids):
    known={v for u in existing if (v:=linkedin(u))}
    digest=EXTRA.get('linkedin_reference_digests',{}).get(key) or references(key,p).get('reference')
    labels=set()
    if known or digest:labels.add('LinkedIn reference on file')
    if ids:
        labels.add('Public LinkedIn reference')
        if len(ids)>1 or len(known)>1:labels.add('References differ')
        elif known or digest:
            slug=next(iter(ids))
            ok=(not known or slug in known) and (not digest or sha256(slug.encode()).hexdigest()==digest)
            labels.add('Reference agrees' if ok else 'References differ')
    return labels


def queue(items,limit):
    """Give each entry one turn before spending the budget on a second or third URL."""
    tasks=defaultdict(set)
    for turn in range(6):
        for key,urls in items.items():
            if turn>=len(urls):continue
            url=urls[turn]
            if url in tasks or len(tasks)<limit:tasks[url].add(key)
    return tasks


def search(people,urls,existing):
    stats=Counter()
    result=defaultdict(set)
    identities=defaultdict(set)
    try:
        aliases,info=public_register.discover(people,expanded=True)
    except (ValueError,OSError,TypeError,KeyError,RecursionError):
        aliases,info={},{'errors':1}
    pending={}
    for k,p in people.items():
        leads=aliases.get(k,{})
        identities[k].update(leads.get('linkedin',[]))
        pending[k]=list(dict.fromkeys([*leads.get('urls',[]),*urls[k]]))
    start=monotonic()
    limited=set()
    seen=set()
    for hop,limit in enumerate((MAX_INITIAL,MAX_NEXT)):
        tasks=queue(pending,limit)
        pending=defaultdict(list)
        hosts=defaultdict(list)
        for url in tasks:hosts[domain(url)].append(url)
        def scan(batch):
            items=[]
            for url in batch:
                if domain(url) in limited or monotonic()-start>=MAX_SECONDS:
                    items.append(('skipped',[]))
                    continue
                try:
                    data=fetch(url)
                    if data['status']=='http_429':limited.add(domain(url))
                    if data['status']!='ok' or domain(data['url'])!=domain(url):
                        items.append(('unavailable',[]))
                        continue
                    checks=[]
                    for k in sorted(tasks[url]):
                        signals,links,ids=classify(people[k],data)
                        checks.append((k,signals,links,ids))
                    items.append(('readable',checks))
                except (ValueError,KeyError,TypeError,OSError,AssertionError,RecursionError,IndexError):
                    items.append(('unavailable',[]))
            return items
        seen.update(tasks)
        with ThreadPoolExecutor(max_workers=6) as pool:
            for batch in pool.map(scan,sorted(hosts.values(),key=len,reverse=True)):
                for status,checks in batch:
                    stats[status]+=1
                    for k,signals,links,ids in checks:
                        result[k].update(signals)
                        identities[k].update(ids)
                        if not hop:
                            pending[k].extend(u for u in links if u not in seen and u not in pending[k])
        if hop:stats['followed']=len(tasks)
    for k,p in people.items():
        result[k].update(references_seen(k,p,existing[k],identities[k]))
    stats['requests']=stats['readable']+stats['unavailable']
    stats['register']=info
    return result,dict(stats)


def category(labels):
    if HEADINGS.intersection(labels):return 'Profile or CV'
    if du_roll.LABEL in labels:return 'Dated DU staff record'
    if any(s.startswith('Archived staff profile') for s in labels):return 'Archived profile'
    if any(s.startswith('DSE award list') for s in labels):return 'DSE award list'
    if 'Document or staff listing' in labels:return 'Document or staff listing'
    return 'No new documentary match'


def report(directory,out):
    with (out/'deeper-search.csv').open(encoding='utf-8-sig',newline='') as f:
        rows={row['Directory ID']:row for row in csv.DictReader(f)}
    if set(rows)!=set(directory.people):raise ValueError('Unmatched directory IDs')
    tracked={k for k,p in directory.people.items() if references(k,p)}
    missed={k for k,r in rows.items() if r['Coverage']=='No further name match'}
    people={k:directory.people[k] for k in sorted(tracked|missed) if not protected(directory.people[k])}
    existing=inputs(directory,people)
    urls={k:sources(k,p,existing[k]) for k,p in people.items()}
    flags=defaultdict(set)
    stats={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        services={'archive':pool.submit(archive_profiles.discover,people,urls),
                  'roll':pool.submit(du_roll.discover,people),
                  'profiles':pool.submit(search,people,urls,existing)}
        for name,task in services.items():
            try:
                evidence,stats[name]=task.result()
                for k,signals in evidence.items():
                    if k in people:flags[k].update(signals)
            except Exception:
                stats[name]={'error':1}
    summary={'checked':len(people),'previous_group':len(tracked.intersection(people)),
             'newly_unmatched':len(missed-tracked),'publication_authority':False,'services':stats,
             'categories':dict(Counter(category(flags[k]) for k in people)),
             'signals':dict(Counter(s for k in people for s in flags[k]))}
    with (out/'followup.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['Directory ID','Name','Previous group','Outcome','Other signals','Primary decision'])
        for k,p in people.items():
            w.writerow([k,p['name'],'yes' if k in tracked else 'no',category(flags[k]),
                        ', '.join(sorted(flags[k])),rows[k]['Publication decision']])
    (out/'followup.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
            f.write('\n## Further checks of unmatched records\n\n')
            f.write(f"{len(people)} entries checked. Archive and name matches cannot establish a current appointment.\n\n")
            for label,count in summary['categories'].items():f.write(f'* {label} — {count}\n')
            f.write('\nSee followup.csv for individual outcomes and followup.json for unavailable sources.\n')
    return summary


if __name__=='__main__':
    print(json.dumps(report(Directory(Path('index.html').read_text()),Path('out')),sort_keys=True))
