"""Match an Economics viva with the University's award. Never infer a degree from a notice."""
import base64
import calendar
from collections import Counter
from datetime import date
import hashlib
import json
import os
import re
import sys
from cadence import START, today_ist
from check import SITE, REPORT, LOG, compact, outputs, require
from directory import Directory, identity, json_line, norm
from department import discover_dse
from graduate_entry import add_graduate, _collision, _name, _text, _title_key
from reader import department_url, fetch, department_fetch
from faculty_watch import inspect_roster, compare_university
from university import discover_du, _link, LANDING
from evidence import Page

POINTER='https://dse.du.ac.in/Constituent-Departments/Economics'
MARKER='const vivaNotices='
NOTICES=re.compile(r'^const vivaNotices=(.+);$',re.M)
VIEW="""function vivaSection(degree){
 const items=vivaNotices.filter(n=>n.degree===degree);
 if(!items.length)return '';
 const heading=degree==='phd'?'PhD viva announced':'MPhil viva announced';
 return '<section class="original-roll" aria-label="'+heading+'"><div class="eyebrow">Department of Economics</div><h2>'+heading+'</h2>'+
 items.map(n=>'<p><strong>'+esc(n.name)+'</strong> · Scheduled for '+esc(new Date(n.date+'T00:00:00Z').toLocaleDateString('en-IN',{timeZone:'UTC',day:'numeric',month:'long',year:'numeric'}))+'<br>'+esc(n.thesis)+'<br>'+external(n.dse_url,'Department notice ↗','record-link')+'</p>').join('')+
 '<small>A viva notice announces an examination. The graduate count includes only degree records.</small></section>'
}
"""

def existing(html):
    found=NOTICES.findall(html)
    require(len(found)<=1,'Multiple notice lists')
    return json.loads(found[0]) if found else []

def replace_once(html,old,new):
    require(html.count(old)==1,'Directory layout has changed')
    return html.replace(old,new)

def show(html,notices):
    if MARKER not in html and not notices:return html
    line=MARKER+json_line(notices)+';'
    if MARKER in html:
        require(len(NOTICES.findall(html))==1,'Unexpected notices format')
        return NOTICES.sub(lambda m:line,html)
    anchor='function listing(y,work=false,memorial=false){'
    html=replace_once(html,anchor,line+'\n'+VIEW+anchor)
    old="(showBatches?batchControl(s):'')"
    html=replace_once(html,old,old+"+(showBatches&&!work&&!s.batch?vivaSection('phd'):'')")
    old='<details class="fr-method"><summary>About the programme and records</summary>'
    return replace_once(html,old,"$"+"{vivaSection('mphil')}\n "+old)

def notice_valid(n,today):
    if set(n)!={'degree','name','thesis','dse_url','date','listings'}:return False
    u=n['dse_url']
    try:day=date.fromisoformat(n['date'])
    except (ValueError,TypeError):return False
    return (n['degree'] in ('phd','mphil') and 1<=n['listings']<=3 and type(n['listings']) is int
            and day.isoformat()==n['date'] and -730<=(day-today).days<=90
            and _name(n['name'])==n['name'] and n['name']
            and _text(n['thesis'],450)==n['thesis'] and len(norm(n['thesis']).split())>=3
            and not re.search(r'@|www\.|https?:|javascript:|\d{8}',n['thesis'],re.I)
            and department_url(u) and u.lower().endswith('.pdf'))

def tag(r):
    return r['degree'],identity(r),_title_key(r['thesis'])

def covered(d,n):
    for k,p in d.people.items():
        if not k.startswith(n['degree']+':'):continue
        if identity(p)==identity(n) or _title_key(p.get('thesis') or p.get('title') or '')==tag(n)[2]:
            return True
    return False

def verify_award(n,a):
    url=a['du_url']
    base=url.split('#')[0]
    return (set(a)=={'name','degree','supervisor','thesis','batch','number','du_url'}
            and tag(a)==tag(n) and a['batch']>=int(n['date'][:4]) and a['batch']>=START.year
            and _link(LANDING,base)==base and base.lower().endswith('.pdf') and re.search(r'#page=[1-9]\d{0,2}$',url))

def accept(d,n,a,today):
    if not notice_valid(n,today) or covered(d,n):
        return False,'existing or ineligible notice'
    if a:
        if not verify_award(n,a):return False,'award needs review'
        for person in d.sections['phd'][1]:
            ceremony=person.get('batch',{})
            if ceremony.get('number')==a['number'] and ceremony.get('month'):
                month=list(calendar.month_name).index(ceremony['month'])
                if (ceremony['year'],month)<(int(n['date'][:4]),int(n['date'][5:7])):
                    return False,'convocation predates viva'
        key,reason=add_graduate(d,dict(a,dse_url=n['dse_url']),explicit_mphil=n['degree']=='mphil')
        return bool(key),reason
    if n['listings']<2 or date.fromisoformat(n['date'])<START:
        return False,'single listing or historical notice'
    if _collision(d,n['name'],norm(n['name']).replace(' ','-'),n['thesis']):
        return False,'possible duplicate'
    return True,'viva announced'

def select(d,notices,awards,today):
    old=existing(d.html)
    notices=[n for n in notices if notice_valid(n,today)]
    prior={tag(n):n for n in old}
    for n in old:
        if notice_valid(n,today) and not any(tag(n)==tag(v) for v in notices):notices.append(n)
    plan=[]
    reasons=Counter()
    for n in sorted(notices,key=tag):
        if any((identity(v)==identity(n) or tag(v)[2]==tag(n)[2]) and v!=n for v in notices):
            reasons['conflicting notices']+=1
            continue
        related=[r for r in awards if r['degree']==n['degree'] and
                 (identity(r)==identity(n) or tag(r)[2]==tag(n)[2])]
        if len(related)>1 or related and tag(related[0])!=tag(n):
            reasons['conflicting award details']+=1
            continue
        a=related[0] if related else None
        if not a and tag(n) in prior:continue
        approved,reason=accept(d,n,a,today)
        reasons[reason]+=1
        if approved:plan.append([n,a])
    if len(plan)>5:
        reasons['deferred until next check']=len(plan)-5
        plan=sorted(plan,key=lambda item:(item[1] is None,item[0]['date']))[:5]
    return plan,dict(reasons)

def prepare(html,plan,today):
    require(isinstance(plan,list) and 1<=len(plan)<=5,'Unacceptable number of additions')
    d=Directory(html)
    old=existing(html)
    for n,a in plan:
        ok,_=accept(d,n,a,today)
        require(ok,'Unexpected candidate')
        if a:old=[v for v in old if tag(v)!=tag(n)]
        else:
            require(not any(tag(v)[1]==tag(n)[1] or tag(v)[2]==tag(n)[2] for v in old),'Notice conflict')
            old.append(n)
    old.sort(key=lambda v:v['date'],reverse=True)
    result=render_views(d.render(),old,any(a and a['degree']=='mphil' for n,a in plan))
    return update_date(result,d,old,today)

def render_views(html,old,add_mphil):
    result=show(html,old)
    if add_mphil and 'p.awardLinks?.[i]' not in result:
        # Render only the two official links generated for a verified new award.
        old_refs="const refs=[...new Set(p.sources)].map(n=>'<li>'+esc(n)+'</li>').join('');"
        new_refs='''const refs=[...new Set(p.sources)].map((n,i)=>'<li>'+(p.awardLinks?.[i]?'<a href="'+esc(p.awardLinks[i])+'" target="_blank" rel="noopener noreferrer">'+esc(n)+' ↗</a>':esc(n))+'</li>').join('');'''
        result=replace_once(result,old_refs,new_refs)
    return result

def update_date(result,d,old,today):
    label='Last updated <time datetime="'+today.isoformat()+'">'+str(today.day)+today.strftime(' %B %Y')+'</time>'
    result,count=re.subn(r'Last updated <time datetime="\d{4}-\d\d-\d\d">[^<]+</time>',label,result)
    require(count==1 and Directory(result).people==d.people and existing(result)==old,'Unexpected render')
    return result

def digest(plan):
    return hashlib.sha256(compact(plan).encode()).hexdigest()

def discover(html):
    pointer=fetch(POINTER)
    trusted=(pointer['status']=='ok' and pointer['url']==POINTER and
             any(u=='http://econdse.org/' for u,_ in Page(pointer['html']).links))
    notices,first=discover_dse() if trusted else ([],['DSE department link unavailable'])
    awards,second=discover_du()
    d=Directory(html)
    roster=department_fetch('http://econdse.org/faculty/') if trusted else {}
    faculty=inspect_roster(d,roster.get('html',''))
    faculty['du_comparison']=compare_university(d,faculty,fetch)
    absent=sum(not covered(d,a) for a in awards)
    changes,reasons=select(d,notices,awards,today_ist())
    # Hold all education writes if either discovery path becomes unavailable.
    if not trusted or not awards or not notices:
        reasons['incomplete education sources']=1
        changes=[]
    if changes:prepare(html,changes,today_ist())
    stats=dict(faculty=faculty,dse_notices=len(notices),du_records=len(awards),unmatched_du_records=absent,
               proposed_updates=len(changes),decisions=reasons,coverage=first+second)
    return changes,stats

def run(mode):
    html=SITE.read_text()
    if mode=='prepare':
        proof=os.environ['GRADUATE_PROOF']
        require(len(proof)<=60000,'Oversized notice data')
        plan=json.loads(base64.b64decode(proof,validate=True))
        expected=json.loads(os.environ['GRADUATE_DIGEST'])
        require(len(set(map(digest,plan)))==len(plan) and all(digest(item) in expected for item in plan),
                'Evidence differs')
        result=prepare(html,plan,today_ist())
        log={'date':today_ist().isoformat(),'run':int(os.environ['GITHUB_RUN_ID']),
             'education':[{'kind':'award' if a else 'notice','dse':n['dse_url'],
                           'du':a['du_url'] if a else None} for n,a in plan]}
        with LOG.open('a') as f:f.write(compact(log)+'\n')
        SITE.write_text(result)
        return
    plan,stats=discover(html)
    if mode=='confirm':
        expected=json.loads(os.environ['GRADUATE_DIGEST'])
        plan=[item for item in plan if digest(item) in expected]
        outputs(retry=str(len(plan)<len(expected)).lower())
        if len(plan)<len(expected):
            print('::warning::One or more education entries need another review.')
        outputs(proof=base64.b64encode(compact(plan).encode()).decode() if plan else 'none')
    elif mode=='audit':
        REPORT.mkdir(exist_ok=True)
        (REPORT/'graduates.json').write_text(json.dumps(stats,indent=2)+'\n')
        print(compact({k:v for k,v in stats.items() if k!='faculty'}))
        retry=any(stats['decisions'].get(k) for k in ('incomplete education sources','deferred until next check'))
        outputs(digest=compact(list(map(digest,plan))) if plan else 'none',retry=str(retry).lower())
    else:raise ValueError('Unknown command')

if __name__=='__main__':run(sys.argv[1])
