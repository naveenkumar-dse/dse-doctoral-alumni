"""Independent checks on coverage, the complete rendered site and the final staged changes."""
from collections import Counter
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from cadence import today_ist
from check import require, SITE, REPORT, LOG
from cohort import existing, render_views, update_date
from directory import Directory, EXTRA, GROUPS, protected, norm, employer, title, identity, institution
from evidence import professional
from policy import ALLOWED, COMMON, LIMIT, publishable


def coverage(stats):
    reasons=[]
    for section,minimum in [('phd',225),('faculty',89),('mphil',99)]:
        if stats['sections'].get(section,0)<minimum:
            reasons.append('unexpected drop in '+section+' entries')
    if stats['with_links']<200 or stats['unique_urls']<200:
        reasons.append('unexpected drop in source coverage')
    if stats['url_results'].get('ok',0)*4<stats['unique_urls']:
        reasons.append('too few readable sources')
    if stats['name_matches_including_cvs']<50:
        reasons.append('too few matched pages')
    return reasons


def audit():
    stats=json.loads((REPORT/'counts.json').read_text())
    reasons=coverage(stats)
    (REPORT/'safety.json').write_text(json.dumps({'publication_holds':reasons},indent=2)+'\n')
    if reasons:
        print('::error::Publication suspended. Inspect safety.json and source availability.')
        raise SystemExit(1)


def check_change(key,old,new):
    group=key.split(':')[0]
    fields={k for k in set(old)|set(new) if old.get(k)!=new.get(k)}
    require(fields<=ALLOWED[group]|COMMON and old.keys()<=new.keys(),'Change outside editable fields')
    require(not protected(old) and not old.get('retired') and key not in EXTRA['review_only'],
            'Protected record changed')
    require(employer(new) and title(new) and new.get('current'),'Incomplete appointment')
    org=institution(new.get('home',''))
    require(org and org==institution(new['staffPage']),'Invalid employer link')
    for field in fields & {'academicSite','staffPage','website','home'}:
        require(publishable(new[field]),'Unsafe link')
    if 'sources' in fields:
        old_sources=old['sources']
        require(len(new['sources'])==len(old_sources)+1 and new['sources'][:-1]==old_sources
                and new['sources'][-1][1]==new['staffPage'],'Historical citation changed')
    if 'email' in fields or norm(employer(old))!=norm(employer(new)):
        require(professional(new.get('email',''),org,new['name']),'Unverified work address')
    return sorted(fields)


def validate(before,after,today):
    d,updated=Directory(before),Directory(after)
    require(d.people.keys()<=updated.people.keys(),'Profile removed')
    changes={k:check_change(k,p,updated.people[k]) for k,p in d.people.items() if p!=updated.people[k]}
    added=updated.people.keys()-d.people.keys()
    old,new=existing(before),existing(after)
    announced=[n for n in new if n not in old]
    require(len(changes)<=LIMIT and len(added)+len(announced)<=5,'Change cap exceeded')
    require(added or changes or announced,'Empty publication')
    for k in added:
        a=updated.people[k]
        require(k.startswith(('phd:grad-','mphil:')) and not any(a.get(f) for f in
                ('email','role','current','photo','website','staffPage','retired','deceased','office')),
                'Unsupported new record')
    for notice in old:
        if notice not in new:
            require(any(k.startswith(notice['degree']+':') and identity(updated.people[k])==identity(notice)
                        for k in added),'Notice removed without corresponding award')
    # Recreate the expected document from the previous template and only permitted data.
    for group in GROUPS:
        original=d.sections[group][1]
        revised=updated.sections[group][1]
        if group=='faculty':
            original=original['people']
            revised=revised['people']
        id_field='slug' if group=='faculty' else 'id'
        require([v[id_field] for v in original]==[v[id_field] for v in revised[:len(original)]],
                'Existing records reordered')
        original[:]=revised
    expected=render_views(d.render(),new,any(k.startswith('mphil:') for k in added))
    expected=update_date(expected,updated,new,today)
    require(expected==after,'Unexpected edit outside approved data and notice templates')
    return changes


def publication():
    prior=subprocess.check_output(['git','show','HEAD:index.html']).decode()
    changes=validate(prior,SITE.read_text(),today_ist())
    # A change must have a corresponding receipt from this run.
    logs=[json.loads(line) for line in LOG.read_text().splitlines() if line.strip()]
    records=[r for r in logs if r['run']==int(os.environ['GITHUB_RUN_ID'])]
    require(records,'Missing evidence log')
    recorded={k:v['fields'] for r in records for k,v in r.get('records',{}).items()}
    require(changes==recorded,'Published fields differ from the evidence log')
    print('Validated the original template, record sequence, protected fields and publication limits.')


if __name__=='__main__':
    {'audit':audit,'publication':publication}[sys.argv[1]]()
