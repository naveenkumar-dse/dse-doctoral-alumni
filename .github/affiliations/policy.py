"""Decisions are per person. No remote prose is interpolated into the site."""
from copy import deepcopy
import re
from urllib.parse import urlsplit, unquote
from directory import (EXTRA, ORG, employer, title, identity, norm, protected, seeds,
                       domain, institution, independent, tidy)
from evidence import ROLES, SPECIAL_ROLES, ORG_NAMES, professional
from reader import safe_url

LIMIT=5
ALLOWED={'phd':{'role','last','current','affiliationRef','sources','profile','personal','city','country','sector'},
         'faculty':{'current','currentRole','rank','website'},
         'mphil':{'current','role','org'}}
COMMON={'home','short','workplace','staffPage','academicSite','email'}

def publishable(url):
    u=urlsplit(url)
    return (url.startswith('https://') and safe_url(url) and len(url)<=500 and
            not u.query and not u.fragment and not re.search(r"""[<>"'`{}]""",url) and
            not re.search(r'/(login|signin|redirect|logout|admin|download|wp-admin)(/|$)',unquote(u.path),re.I))

def pair(p,rows):
    usable=[r for r in rows if r['status']=='identified' and r['kind'] in ('personal','official')]
    if any(r['concern'] for r in usable):return 'complex or conflicting appointments',None
    claims={(r['org'],r['role']) for r in usable if r['org']}
    if len(claims)>1:return 'sources disagree',None
    if not claims:
        if any(r['current_mention'] and institution(p.get('home','')) in r['mentions'] for r in usable):
            return 'matching wording only',None
        if usable:return 'appointment needs review',None
        if any(r['status']=='cv_match' for r in rows):return 'CV only',None
        if any(r['status']=='name_unconfirmed' for r in rows):return 'identity needs review',None
        if any(r['kind'] in ('roster','lead') and r['status']=='identified' for r in rows):return 'lead only',None
        return ('no linked person source' if not rows else 'unavailable or restricted'),None
    org,role=next(iter(claims))
    for personal in usable:
        if personal['kind']!='personal' or personal['org']!=org:continue
        for official in usable:
            if official['kind']!='official' or official['org']!=org:continue
            a,b=personal['url'],official['url']
            if (domain(a)!=domain(personal['seed']) or domain(b)!=domain(official['seed'])):continue
            if (institution(b)!=org or not independent(a,b) or not publishable(a) or
                not publishable(b) or urlsplit(b).path in ('','/') or '/~' in b):continue
            if any(r['url']!=r['seed'] and not r['permanent'] for r in (personal,official)):continue
            # At least one URL must already be a verified source in the directory.
            if not (personal['anchor'] or official['anchor']):continue
            if any(r['kind'] in ('personal','official') and
                   r['status'] in ('name_unconfirmed','domain_change') for r in rows):
                return 'another profile link needs review',None
            return 'two sources agree',(personal,official)
    return 'no independent corroboration',None

def edit(key,p,proof,countries,missing=None):
    personal,official=proof
    org,role=official['org'],official['role']
    if not (org==personal['org'] and role==personal['role'] and role in ROLES):
        raise ValueError('Inconsistent evidence')
    meta=ORG[org]
    group=key.split(':')[0]
    old=employer(p)
    different=norm(old) not in ORG_NAMES[org]
    org_before=institution(p.get('home',''))
    if old and not different and org_before and org_before!=org:
        return None,'ambiguous campus'
    if p.get('retired') or p.get('office') or p.get('contactLabel'):
        return None,'protected appointment or contact'
    if p.get('serving') and (different or org!='dse.du.ac.in'):
        return None,'DSE service review'
    if role=='Visiting Professor' and (different or title(p)!=role):
        return None,'visiting post needs confirmation'
    if title(p) and norm(title(p))!=norm(role) and (title(p) not in ROLES or title(p) in SPECIAL_ROLES):
        return None,'preserve detailed job title'
    if different and (not meta.get('place') or not official['workplace']):
        return None,'workplace needs confirmation'
    changed_title=bool(title(p) and norm(role)!=norm(title(p)))
    history=str(p.get('career') or p.get('history') or '')
    if (different or changed_title) and (p.get('continuing') or
            re.search(r'\b(present|ongoing|current|since|continuing|from\s+(?:\w+\s+)?\d{4})\b|\d{4}\s*[–—-]\s*[\x27"]',history,re.I)):
        return None,'history or other linked post needs review'
    if different and (p.get('contact') or p.get('professional') or p.get('professionalPage') or
                      p.get('archivedWebsite') or p.get('publicBio') or p.get('linkedin') or
                      p.get('profile') and len(p['profile'])>2 and p['profile'][2]):
        return None,'other contact or biography needs review'
    if changed_title:
        ladder=['Lecturer','Assistant Professor','Associate Professor','Professor','Senior Professor']
        ranks=[v.removesuffix(' of Economics') for v in (title(p),role)]
        if all(v in ladder for v in ranks) and ladder.index(ranks[1])<ladder.index(ranks[0]):
            return None,'rank change needs review'
    if different and (p.get('staffPage') or p.get('academicSite')) and not personal['anchor']:
        return None,'missing prior personal link'
    if p.get('academicSite') and tidy(p['academicSite']) not in (personal['seed'],personal['url']):
        return None,'different personal website'
    replace_link=bool(not different and p.get('staffPage') and
                      tidy(p['staffPage']) not in (official['seed'],official['url']))
    if replace_link and not (missing and missing.get('status') in ('http_404','http_410')
            and missing.get('kind')=='official' and missing.get('seed')==tidy(p['staffPage'])
            and institution(missing['seed'])==org and personal['anchor']
            and official['mail'] and official['mail']==personal['mail']
            and professional(official['mail'],org,p['name'])):
        return None,'different staff profile'
    new=deepcopy(p)
    mail=official['mail']
    same_mail=mail and mail==personal['mail'] and professional(mail,org,p['name'])
    old_email=p.get('email','').lower()
    if old_email and personal['mail'] and old_email!=personal['mail'] and not same_mail:return None,'work email needs review'
    if mail and personal['mail'] and mail!=personal['mail']:return None,'work email disagreement'
    if different and not same_mail:return None,'move needs independently verified work email'
    if old_email and same_mail and mail!=old_email and not professional(old_email,org_before,p['name']):
        return None,'preserve existing contact for review'
    if old_email and (different or mail and mail!=old_email) and not same_mail:
        return None,'work email needs review'
    if same_mail and mail!=old_email:new['email']=mail
    if different:
        if not personal['anchor'] or not official['workplace']:return None,'identity or campus needs review'
        if group=='phd':
            city,country=meta['place'].rsplit(', ',1)
            if not meta.get('sector') or country not in countries:return None,'map or sector needs review'
            new.update(last=meta['name'],current=True,city=city,country=country,sector=meta['sector'])
        else:
            new['current']=meta['name']
            if group=='mphil' and (not p.get('org') or p.get('org')==old):new['org']=meta['name']
        new.update(workplace=meta['place'],home=meta['home'],short=meta['short'])
    else:
        if not p.get('home'):new['home']=meta['home']
        if not p.get('short'):new['short']=meta['short']
        if official['workplace'] and meta.get('place') and p.get('workplace')!=meta['place']:
            if p.get('workplace'):return None,'existing location conflicts'
            new['workplace']=meta['place']
            if group=='phd':
                city,country=meta['place'].rsplit(', ',1)
                if country not in countries:return None,'unmapped location'
                new.update(city=city,country=country)
    if group=='faculty':
        if p.get('serving'):
            if title(p)!=role and any(t.get('end') is None and t.get('role')!='Regular faculty' for t in p['periods']):
                return None,'dated appointment needs review'
            new['rank']=role
        else:new['currentRole']=role
    else:new['role']=role
    # Preserve links that cite historical jobs. Only replace display links for the current position.
    new['staffPage']=official['url']
    # Adopt a new personal URL only for the same job and already published work address.
    discovered_site=(not personal['anchor'] and official['anchor'] and not different and not changed_title
                     and not any(p.get(f) for f in ('website','personal','academicSite','archivedWebsite'))
                     and old_email and same_mail and old_email==mail and org_before==org
                     and tidy(p.get('staffPage'))==official['seed'] and personal['url']==personal['seed']
                     and not institution(personal['url']) and independent(personal['url'],official['url']))
    if personal['anchor'] or discovered_site:new['academicSite']=personal['url']
    if group=='faculty' and not p.get('website') and (personal['anchor'] or discovered_site):
        new['website']=personal['url']
    if p.get('website') and tidy(p['website'])==personal['seed']:new['website']=personal['url']
    if group=='phd':
        if p.get('personal') and tidy(p['personal'][1])==personal['seed']:new['personal'][1]=personal['url']
        if different or not p.get('profile') or (replace_link and tidy(p['profile'][1])==missing['seed']) or (
                tidy(p['profile'][1])==official['seed'] and official['permanent']):
            new['profile']=['Institutional profile',official['url']]
        if different or role!=title(p) or replace_link:
            links=[s[1] for s in new['sources']]
            if official['url'] not in links:
                new['sources'].append([meta['name']+', staff profile',official['url'],domain(official['url'])])
            new['affiliationRef']=[s[1] for s in new['sources']].index(official['url'])+1
    fields={k for k in set(new)|set(p) if new.get(k)!=p.get(k)}
    if not fields <= COMMON|ALLOWED[group]:raise ValueError('Field outside the update policy')
    return new,('verified change' if fields else 'two sources match')

def decide(directory,facts):
    from discovery import missing_profile
    decisions,changes={},{}
    for k,rows in facts.items():
        p=directory.people[k]
        if protected(p):
            decisions[k]='historical record'
        elif k in EXTRA['review_only'] or p.get('retired'):
            decisions[k]='manual review only'
        elif 'conflicting established profile links' in getattr(facts,'search_results',{}).get(k,()):
            decisions[k]='profile identity needs review'
        else:
            status,proof=pair(p,rows)
            if proof:
                new,status=edit(k,p,proof,directory.countries,missing_profile(p,rows))
                if new and new!=p:
                    changes[k]={'fields':{a:b for a,b in new.items() if p.get(a)!=b},
                                'proof':[r['url'] for r in proof]}
            decisions[k]=status
    for keys in directory.groups.values():
        if not any(k in changes for k in keys):continue
        merged=[dict(directory.people[k],**changes.get(k,{}).get('fields',{})) for k in keys]
        if len(keys)>1 and (not directory.linked(keys) or
            any(decisions.get(k) not in ('two sources match','verified change') for k in keys) or
            len({institution(r.get('home','')) for r in merged})!=1 or
            len({norm(title(r)) for r in merged})!=1 or
            len({r['email'].lower() for r in merged if r.get('email')})>1):
            for k in keys:
                changes.pop(k,None)
                if k in decisions and not protected(directory.people[k]):decisions[k]='cross-directory review'
    if len(changes)>LIMIT:
        # Reserve all the copies of a person together. Prefer reported corrections.
        priority=set(EXTRA.get('priority_review',[]))
        remaining=LIMIT
        for keys in sorted(directory.groups.values(),key=lambda ks:(priority.isdisjoint(ks),sorted(ks))):
            batch=[k for k in keys if k in changes]
            if len(batch)<=remaining:
                remaining-=len(batch)
                continue
            for k in batch:
                decisions[k]='verified but deferred to the next check'
                changes.pop(k)
    return decisions,changes
