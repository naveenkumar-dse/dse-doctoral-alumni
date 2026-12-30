"""Run from the repository root. Only the offline prepare command can edit the directory."""
import argparse
import base64
import csv
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from directory import Directory, GROUPS, ORG, EXTRA, identity, employer, title, protected, norm
from evidence import ROLES, professional
from policy import decide, pair, publishable, LIMIT, COMMON, ALLOWED
from scan import collect, inputs
import quality
import watch
from discovery import missing_profile

SITE=Path('index.html')
REPORT=Path('out')
LOG=Path('.github/affiliations/changes.jsonl')
PROOF_FIELDS=('kind','seed','url','org','role','mail','workplace','permanent')

def require(value,reason):
    if not value:raise ValueError(reason)

def compact(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)

def fingerprint(directory,changes):
    return hashlib.sha256((directory.html+'\n'+compact(changes)).encode()).hexdigest()

def outputs(**values):
    if os.getenv('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:
            for k,v in values.items():
                require('\n' not in v and '\r' not in v,'Unsafe job output')
                f.write(k+'='+v+'\n')

def safe_cell(value):
    # Keep formulas out of spreadsheet applications.
    s=' '.join(str(value).split())
    return "'"+s if s.startswith(('=','+','-','@')) else s

def write_queue(directory,facts,decisions):
    # A named page can raise a concern even when it cannot authorise an edit.
    leads=[]
    lists=getattr(facts,'lists',{})
    priority=set(EXTRA.get('priority_review',[]))
    for key,p in directory.people.items():
        fields=set()
        for row in facts[key]:
            if row['kind'] not in ('personal','official'):continue
            if row['status'] in ('http_404','http_410','domain_change','name_unconfirmed'):
                fields.add('profile destination')
            if row['status']!='identified':continue
            org=row.get('org')
            if org in ORG:
                if norm(employer(p)) not in {norm(x) for x in [ORG[org]['name']]+ORG[org].get('aliases',[])}:
                    fields.add('institution')
                if norm(row['role'])!=norm(title(p)):fields.add('position')
            if row.get('mail') and row['mail']!=p.get('email','').lower():fields.add('work email')
            if row.get('concern'):fields.add('multiple or historical roles')
        if decisions[key]=='cross-directory review':fields.add('linked profiles')
        if decisions[key].startswith('verified but deferred'):fields.add('next batch')
        if key in priority:fields.add('editor request')
        # Report even if the parser cannot recognise a job title, or a prior post still has a page.
        if decisions[key] in ('verified change','two sources match'):
            fields.clear()
        fields.update(watch.alerts(p,facts[key],lists.get(key,set())))
        if key in getattr(facts,'check_listing',set()):
            fields.add('check staff list coverage')
        if fields:
            rank=0 if key in priority else 1 if fields-{'profile destination'} else 2
        elif p.get('current') and not protected(p) and decisions[key] not in (
                'verified change','two sources match'):
            fields={'verify current post'}
            rank=3
        else:
            continue
        leads.append([rank,key,', '.join(sorted(fields)),decisions[key]])
    with (REPORT/'review.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['Priority','Directory ID','Check these fields','Reason held'])
        for r in sorted(leads):w.writerow(map(safe_cell,r))
    return len(leads)

def report(directory,facts,counts,rosters,decisions,changes):
    require(set(facts)==set(directory.people)==set(decisions),'Incomplete audit')
    REPORT.mkdir(exist_ok=True)
    levels=Counter(decisions.values())
    lists=getattr(facts,'lists',{})
    rosters_checked=getattr(facts,'roster_status',{})
    signals={k:watch.alerts(p,facts[k],lists.get(k,set())) for k,p in directory.people.items()}
    for k in getattr(facts,'check_listing',set()):
        signals[k].add('check staff list coverage')
    search=getattr(facts,'search_stats',{})
    results=getattr(facts,'search_results',{})
    search['entries_with_personal_links']=sum('personal' in v.values() for v in inputs(directory,directory.people).values())
    n_signals=sum(bool(v) for v in signals.values())
    total=len(facts)
    available=sum(any(r['status'] in ('identified','cv_match') for r in rows) for rows in facts.values())
    with (REPORT/'profiles.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['Directory ID','Name','Published institution','Published role','Decision',
                    'Links considered','Name matches on HTML','CV name matches','Source results','Candidate fields','Staff lists with matching names','Affiliation review','Public profile search'])
        for key,p in directory.people.items():
            rows=facts[key]
            metrics=Counter(r['status'] for r in rows)
            w.writerow(map(safe_cell,[key,p['name'],employer(p),title(p),decisions[key],len(rows),
                metrics['identified'],metrics['cv_match'],', '.join(k+' '+str(v) for k,v in sorted(metrics.items())),
                ', '.join(sorted(changes.get(key,{}).get('fields',{}))),
                ', '.join(sorted(lists.get(key,set()))),', '.join(sorted(signals[key])),', '.join(sorted(results.get(key,())))]))
    leads=write_queue(directory,facts,decisions)
    flagged=quality.audit(directory,REPORT)
    stats={'priority_review':leads,'review_flags_on_records':flagged,'profiles':total,'sections':dict(Counter(k.split(':')[0] for k in facts)),
           'with_links':sum(bool(v) for v in facts.values()),'name_matches_including_cvs':available,
           'protected':sum(protected(p) for p in directory.people.values()),
           'decisions':dict(levels),'candidate_records':len(changes),'unique_urls':sum(counts.values()),
           'url_results':dict(counts),'readable_rosters':rosters,
           'staff_lists':rosters_checked,'entries_on_lists':len(lists),
           'affiliation_signals':n_signals,'public_search':search,
           'entries_on_lists_without_matched_page':sum(
               not any(r['status'] in ('identified','cv_match') for r in facts[k]) for k in lists)}
    (REPORT/'counts.json').write_text(json.dumps(stats,indent=2,sort_keys=True)+'\n')
    lines=['## DSE directory check','',f'{total} entries across the three directories. '
           f'{stats["with_links"]} had links to assess. {available} had a matching name on a page or CV.',
           '',f'{rosters} of {len(rosters_checked)} staff lists were readable. '
           f'{len(lists)} entries matched a name on a list. '
           f'{n_signals} entries have a possible institutional or title difference. '
           'A second appointment or a namesake can explain a difference. See review.csv and profiles.csv.',
           '',f"Public profile discovery covered {search.get('eligible',0)} entries. "
           f"Institutional indexes yielded leads for {search.get('institution',{}).get('matched',0)} entries. "
           f"RePEc returned homepage links for {search.get('repec',{}).get('entries_with_links',0)}. "
           f"Wikidata returned {search.get('wikidata',{}).get('entries_with_ids',0)} entries with public LinkedIn references. "
           "These groups can overlap. LinkedIn references are compared without accessing LinkedIn.",
           '',f"{search['entries_with_personal_links']} entries have a stored personal site. "
           "This is separate from the number searched.",
           '',f'{len(changes)} entries qualify for a second check. The audit itself makes no edits.',
           '', 'A name match alone does not verify an appointment. See profiles.csv for individual results.',
           '', '| Decision | Records |','|---|---:|']
    lines.extend(f'| {k} | {v} |' for k,v in levels.most_common())
    outputs(profiles=str(total),with_links=str(stats['with_links']),
            matches=str(available),candidates=str(len(changes)))
    print(json.dumps(stats,sort_keys=True))
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:f.write('\n'.join(lines)+'\n')

def group_keys(directory,changed):
    return sorted({key for k in changed for key in directory.groups[identity(directory.people[k])]})

def approvals(directory,changes):
    # Bind every linked group to its own first-pass decision.
    result={}
    for group in directory.groups.values():
        batch={k:changes[k] for k in group if k in changes}
        if batch:
            result[min(group)]=fingerprint(directory,batch)
    return result

def unchanged_groups(directory,changes,expected):
    verified=approvals(directory,changes)
    return sorted(k for group in directory.groups.values()
                  if min(group) in verified and verified[min(group)]==expected.get(min(group))
                  for k in group)

def audit(directory):
    facts,counts,rosters=collect(directory,directory.people,expand=True)
    decisions,changes=decide(directory,facts)
    report(directory,facts,counts,rosters,decisions,changes)
    deferred=any(reason.startswith('verified but deferred') for reason in decisions.values())
    outputs(keys=compact(group_keys(directory,changes)),digest=compact(approvals(directory,changes)),
            retry=str(deferred).lower())

def selected(directory):
    keys=json.loads(os.environ['CANDIDATE_KEYS'])
    require(isinstance(keys,list) and 0<len(keys)<=LIMIT*len(GROUPS)
            and all(k in directory.people for k in keys) and keys==group_keys(directory,keys),
            'Invalid candidate set')
    return keys

def verify(directory,keys,changes):
    require(changes and len(changes)<=LIMIT and group_keys(directory,changes)==keys
            and keys==unchanged_groups(directory,changes,json.loads(os.environ['EXPECTED_DIGEST'])),
            'Evidence or source data changed. No update is permitted.')

def reproduce(directory):
    # A second read-only runner must independently arrive at the same edits.
    keys=selected(directory)
    os.environ['DSE_REPLAY']='1'
    facts,_,_=collect(directory,keys,replay=True,expand=True)
    _,changes=decide(directory,facts)
    confirmed=unchanged_groups(directory,changes,json.loads(os.environ['EXPECTED_DIGEST']))
    held=sorted(set(keys)-set(confirmed))
    outputs(retry=str(bool(held)).lower())
    if held:
        require(all(re.fullmatch('[a-z0-9:-]+',k) for k in held),'Unexpected identifier')
        print('::warning::Recheck required for these directory records: '+', '.join(held))
    if not confirmed:
        outputs(proof='none')
        return
    proof={}
    for k in confirmed:
        rows=facts[k]
        _,both=pair(directory.people[k],rows)
        require(both,'Missing evidence for linked record')
        proof[k]=[{f:r[f] for f in PROOF_FIELDS} for r in both]
        missing=missing_profile(directory.people[k],rows)
        if missing:
            proof[k].append({f:missing[f] for f in ('seed','kind','status')})
    outputs(proof=base64.b64encode(compact(proof).encode()).decode())
    print('A separate read confirmed the proposed edits.')

def verified_proof(directory,keys,proof):
    # Treat even output from another workflow job as untrusted. Rebuild fields locally.
    require(isinstance(proof,dict) and proof and set(proof)<=set(keys),'Unexpected proof set')
    keys=sorted(proof)
    require(keys==group_keys(directory,keys),'Incomplete cross-directory update')
    source_map=inputs(directory,keys)
    facts={}
    for key,rows in proof.items():
        require(isinstance(rows,list) and len(rows) in (2,3),'Expected two publishers')
        facts[key]=[]
        if len(rows)==3:
            removed=rows[2]
            require(isinstance(removed,dict) and set(removed)=={'seed','kind','status'}
                    and source_map[key].get(removed['seed'])=='official'
                    and missing_profile(directory.people[key],[removed]) is not None,
                    'Invalid missing profile evidence')
            facts[key].append(removed)
        for row,kind in zip(rows,('personal','official')):
            require(set(row)==set(PROOF_FIELDS) and row['kind']==kind and row['org'] in ORG
                    and row['role'] in ROLES and isinstance(row['workplace'],bool)
                    and isinstance(row['permanent'],bool) and publishable(row['url'])
                    and publishable(row['seed']) and isinstance(row['mail'],str)
                    and (not row['mail'] or professional(row['mail'],row['org'],directory.people[key]['name'])),
                    'Invalid evidence')
            facts[key].append(dict(row,status='identified',concern=False,
                anchor=source_map[key].get(row['seed'])==kind,mentions=[],current_mention=False))
    _,changes=decide(directory,facts)
    verify(directory,keys,changes)
    return changes

def render(directory,changes,today):
    require(0<len(changes)<=LIMIT,'Unexpected batch size')
    for key,change in changes.items():
        fields=change['fields']
        require(fields and set(fields)<=COMMON|ALLOWED[key.split(':')[0]],'Unexpected fields')
        directory.people[key].update(fields)
    date_label=today.isoformat()+'">'+str(today.day)+today.strftime(' %B %Y')
    html,n=re.subn(r'Last updated <time datetime="\d{4}-\d\d-\d\d">[^<]+</time>',
                   'Last updated <time datetime="'+date_label+'</time>',directory.render())
    require(n==1,'Unrecognised last updated label')
    again=Directory(html)
    require(again.people==directory.people and again.render()==html,'Data round trip failed')
    return html

def prepare(directory):
    keys=selected(directory)
    raw=os.environ['CONFIRMED_PROOF']
    require(len(raw)<=100000,'Oversized proof')
    changes=verified_proof(directory,keys,json.loads(base64.b64decode(raw,validate=True)))
    today=datetime.now(ZoneInfo('Asia/Kolkata')).date()
    html=render(directory,changes,today)
    summary={'date':today.isoformat(),'run':int(os.environ['GITHUB_RUN_ID']),
             'records':{k:{'fields':sorted(c['fields']),'sources':c['proof']} for k,c in changes.items()}}
    with LOG.open('a',encoding='utf-8') as f:f.write(compact(summary)+'\n')
    SITE.write_text(html,encoding='utf-8')
    print('Prepared',len(changes),'profile updates.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['audit','reproduce','prepare'])
    args=parser.parse_args()
    directory=Directory(SITE.read_text(encoding='utf-8'))
    require(directory.render()==directory.html,'Directory format changed')
    {'audit':audit,'reproduce':reproduce,'prepare':prepare}[args.mode](directory)
