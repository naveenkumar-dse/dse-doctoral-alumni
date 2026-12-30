"""Find independent public person pages and compare identity evidence before policy checks."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import json
import re
from urllib.parse import urljoin, urlsplit
from directory import EXTRA, domain, institution, independent, tidy, norm, employer
from evidence import analyse, has_name, named, professional, ORG_NAMES
from policy import publishable, pair
import du_directory
from record_evidence import citation_urls
import institution_index
import research_index
import public_register


def linkedin(url):
    """Read public profile identifiers in references. Never request LinkedIn pages."""
    try:
        loc=urlsplit(url)
        if loc.scheme!='https' or not re.fullmatch(r'(?:(?:www|[a-z]{2})\.)?linkedin\.com',loc.netloc.lower()):
            return ''
        found=re.fullmatch(r'/in/([a-zA-Z0-9_-]{3,100})/?',loc.path)
        return found[1].lower() if found else ''
    except (ValueError,TypeError,AttributeError):
        return ''


def links(page,person):
    for href,label in page.links:
        yield href,label
    for item in page.schema:
        if not isinstance(item.get('name'),str) or not named(person['name'],item['name']):
            continue
        for field in ('sameAs','url'):
            values=item.get(field,[])
            if isinstance(values,str):values=[values]
            if isinstance(values,list):
                for url in values[:20]:
                    if isinstance(url,str):
                        yield url,'Personal website'


def public_ids(page,person):
    return {v for u,_ in links(page,person) if (v:=linkedin(u))}


def likely_personal(url,label,person):
    host=domain(url)
    path=urlsplit(url).path
    if (not publishable(url) or institution(url) or
            re.search(r'\.(?:pdf|docx?|xlsx?|jpg|png|svg|zip)/?$',path,re.I)):
        return False
    distinctive=[word for word in norm(person['name']).split() if len(word)>=4]
    address=norm(host.split('.')[0]+' '+path).replace(' ','')
    recognised=(host=='sites.google.com' and path.startswith(('/view/','/site/','/user/'))
                or host.endswith(('.github.io','.weebly.com','.wordpress.com'))
                or any(word in host.split('.')[0] for word in distinctive))
    description=norm(label)
    return recognised and (any(word in address for word in distinctive) or
            description in ('personal website','personal webpage','academic homepage','personal homepage',
                            'home page','website','academic website','webpage','personal web page'))


def extra_links(p,page,url):
    """One additional bounded hop from a name-identified academic or staff page."""
    if not has_name(p['name'],page):
        return {}
    result={}
    for href,label in links(page,p):
        try:
            candidate=tidy(urljoin(url,href))
            if candidate==url or not publishable(candidate):
                continue
            if likely_personal(candidate,label,p):
                result[candidate]='personal'
            elif (institution(candidate) and not institution(url)
                  and urlsplit(candidate).path not in ('','/') and
                  (named(p['name'],label) or norm(label) in
                   ('faculty page','faculty profile','institutional profile','staff page','university profile'))):
                result[candidate]='official'
        except (ValueError,UnicodeError,TypeError,IndexError):
            continue
        if len(result)>=3:break
    return result


_SUPPLEMENT=json.loads(Path(__file__).with_name('followup_sources.json').read_text())


def references(key,person):
    record=_SUPPLEMENT.get(key,{})
    return record if record.get('name')==person['name'] else {}


_PERSON_PATH=re.compile(r'/(?:people|person|profiles?|staff|faculty|directory|researchers?|'
                        r'team|members?|experts?|bio|economists?)/[^/]+',re.I)


def staff_leads(people,urls,found,room,stats):
    """Find official pages for the ordinary two-source check. These are never anchors."""
    school={}
    # Only an independent personal source can corroborate a new staff page.
    eligible={k:p for k,p in people.items() if 'personal' in urls[k].values()}
    used=0
    if eligible and room>=59:
        try:
            _,summary=du_directory.discover(eligible,profile_links=school)
            used=summary['requests']
            stats['university']=summary
        except (ValueError,TypeError,KeyError,OSError,IndexError,RecursionError,AssertionError):
            school={}
            used=59
            stats['university']={'error':1}
    extra=0
    for key,p in people.items():
        history={tidy(s[1]) for s in p.get('sources',[]) if isinstance(s,list) and len(s)>1
                 and re.search(r'\b(historic(?:al)?|former|previous|archive[d]?)\b',str(s[0]),re.I)}
        references_on_file=references(key,p).get('links',[])
        citations=(u for u in [*citation_urls(p),*references_on_file] if u not in history and _PERSON_PATH.search(urlsplit(u).path)
                   and not re.search(r'\.(?:pdf|docx?|xlsx?|jpg|png|svg|zip)/?$',urlsplit(u).path,re.I))
        added=0
        for url in [*sorted(school.get(key,())),*citations]:
            if (url in urls[key] or url in found[key] or not publishable(url)
                    or not institution(url) or '/~' in url or url.rstrip('/')==tidy(p.get('home')).rstrip('/')):
                continue
            found[key][url]='official'
            added+=1
            if added==2:break
        extra+=added
    stats['additional_staff_links']=extra
    return used


def read_candidates(people,urls,cache,load,retried,stats,registry=None,authors=None):
    """Use remaining capacity only after all primary checks, including their retries."""
    room=1200-len(cache)-len(retried)
    found=defaultdict(dict)
    if room<376:
        stats['skipped_for_budget']=1
        return found
    stats['eligible']=len(people)
    total=0
    for label,discover,budget in (('institution',institution_index.lookup,206),
                                  ('repec',research_index.discover,126),
                                  ('wikidata',public_register.discover,28)):
        try:
            if label=='repec' and authors is not None:
                results,summary=discover(people,evidence=authors)
            else:
                results,summary=discover(people)
            stats[label]=summary
            for key,batch in results.items():
                if label=='wikidata':
                    if registry is not None:registry[key]=set(batch['linkedin'])
                    batch=batch['urls']
                for url in batch[:3]:
                    if publishable(url) and url not in urls[key]:
                        found[key][url]='official' if institution(url) else 'personal'
            total+=summary['requests']
        except (ValueError,TypeError,KeyError,OSError,IndexError,RecursionError,AssertionError):
            stats[label]={'error':1}
            total+=budget
    staff=defaultdict(dict)
    total+=staff_leads(people,urls,staff,room-total-16,stats)
    stats['index_requests']=total
    # An optional source never consumes the capacity reserved for core checks.
    capacity=min(240,max(0,room-total-16))
    new=set()
    queued=defaultdict(dict)
    for step in range(2):
        tasks=set()
        for key,p in people.items():
            bases=urls[key] if step==0 else dict(queued[key])
            for seed in bases:
                if seed not in cache:continue
                page,meta=cache[seed]
                if (meta['status']!='ok' or meta.get('pdf') or domain(seed)!=domain(meta['url'])
                        or (step==0 and bases[seed] not in ('personal','official','roster','lead'))):
                    continue
                try:
                    for url,kind in extra_links(p,page,meta['url']).items():
                        if url not in urls[key]:found[key][url]=kind
                except (ValueError,TypeError,IndexError,RecursionError):
                    continue
            for u,t in sorted(found[key].items())+list(staff[key].items()):
                if len(queued[key])>=4:break
                if not urlsplit(u).path:u+='/'
                if u in queued[key] or u.rstrip('/')==tidy(p.get('home')).rstrip('/'):continue
                if u not in cache and u not in new:
                    if len(new)>=capacity:continue
                    new.add(u)
                    tasks.add(u)
                queued[key][u]=t
        if tasks:load(tasks,cache,retried)
    stats['new_page_requests']=len(new)
    return queued


def investigate(p,candidates,cache,rows,key=None,registry=()):
    """Use matches for corroboration. A search result cannot be an identity anchor."""
    status=set()
    original={v for r in rows if (v:=linkedin(r.get('seed','')))}
    reference=EXTRA.get('linkedin_reference_digests',{}).get(key) or references(key,p).get('reference')
    if original:status.add('LinkedIn link on file')
    if reference:status.add('LinkedIn identity reference')
    if registry:status.add('public register LinkedIn lead')
    eligible=[]
    for url,kind in candidates.items():
        page,meta=cache[url]
        if meta['status']!='ok' or meta.get('pdf') or meta.get('url')!=url:
            continue
        try:
            record=analyse(p,kind,url,page,meta)
        except (ValueError,TypeError,IndexError,RecursionError):
            continue
        if not record['match']:continue
        status.add('named '+kind+' page found')
        record.update(status='identified',anchor=False,discovered=True)
        eligible.append(record)
    # Verify profile links only when published on a person-specific page.
    ids={}
    for row in rows+eligible:
        if row.get('status')!='identified' or row['seed'] not in cache:continue
        ids[row['seed']]=public_ids(cache[row['seed']][0],p)
    nonempty=[v for v in ids.values() if v]
    # An unrelated search result cannot veto an established pair of sources.
    known=[ids[r['seed']] for r in rows if r.get('anchor') and len(ids.get(r['seed'],()))==1]
    established=set().union(original,*known)
    def matches(slug):
        return reference and sha256(slug.encode('utf-8')).hexdigest()==reference
    identity_conflict=bool(known and (len(established)>1 or
                           (reference and not any(matches(v) for v in established))))
    if any(matches(v) or v in established for v in registry):
        status.add('public register reference agrees')
    if nonempty:status.add('public LinkedIn reference')
    if any(matches(v) for group in nonempty for v in group):
        status.add('LinkedIn reference agrees')
    if nonempty and (original or len(nonempty)>1):
        all_ids=set().union(original,*nonempty)
        if len(all_ids)>1:
            status.discard('LinkedIn reference agrees')
            status.add('check LinkedIn identity')
        elif not identity_conflict:
            status.add('LinkedIn reference agrees')
    # Avoid superseding a working two-source decision with an extra result.
    if identity_conflict:
        status.discard('LinkedIn reference agrees')
        status.add('conflicting established profile links')
    if pair(p,rows)[1] or 'check LinkedIn identity' in status:
        return status
    qualified=[]
    for r in eligible:
        social=ids.get(r['seed'],set())
        if social and reference and not any(matches(v) for v in social):
            status.add('check LinkedIn identity')
            continue
        if (not r['org'] or r['concern'] or not professional(r['mail'],r['org'],p['name'])):
            continue
        for other in rows:
            if (other['status']!='identified' or not other.get('anchor') or
                    {r['kind'],other['kind']}!={'personal','official'} or other.get('concern') or
                    not independent(r['url'],other['url']) or
                    any(r[f]!=other.get(f) for f in ('role','org','mail'))):
                continue
            if r['kind']=='personal' and (r['mail']!=p.get('email','').lower()
                    or norm(employer(p)) not in ORG_NAMES[r['org']]
                    or tidy(p.get('staffPage'))!=other['seed']):
                continue
            if r['kind']=='personal':
                # A copied work email on an unrelated homepage cannot make it a
                # trusted source. Require the employer to link back to this URL.
                if other['seed'] not in cache:continue
                linked=extra_links(p,cache[other['seed']][0],other['url'])
                if not any(u.rstrip('/')==r['url'].rstrip('/') for u in linked):
                    continue
            qualified.append(r)
            break
    if len(qualified)==1:
        rows.append(qualified[0])
        status.add('independent appointment match')
    elif len(qualified)>1:
        status.add('multiple matches held')
    return status


def summary(results):
    return dict(Counter(s for fields in results.values() for s in fields))
