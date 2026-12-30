"""Narrow extraction of present appointments from public person pages."""
from html.parser import HTMLParser
import re
import json
from urllib.parse import urljoin, urlsplit
from directory import ORG, norm, tidy, domain, institution, belongs
from reader import safe_url

# Only these exact labels may reach a card. Never copy prose from a remote page.
ROLES = ['Assistant Professor','Associate Professor','Professor','Senior Professor',
         'Lecturer','Senior Lecturer','Reader','Research Fellow','Senior Research Fellow',
         'Economist','Senior Economist','Principal Economist','Research Economist',
         'Assistant Professor of Public Policy and Economics']
ROLES += [r+' of Economics' for r in ROLES[:7]]
ROLES.sort(key=len,reverse=True)
BY_ROLE = {norm(r):r for r in ROLES}
ORG_NAMES = {key:[norm(val) for val in [o['name']]+o.get('aliases',[])] for key,o in ORG.items()}
EMAIL = re.compile(r'(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._+-]{0,63}@[a-zA-Z0-9.-]+\.[A-Za-z]{2,20}(?![\w-])')
NEGATIVE = re.compile(r'\b(former|previously|former[ly]*|retired|visiting|emerit\w+|adjunct|honorary|affiliated|past|until|prior|alumni|now retired|in memoriam|obituary|late|deceased|memorial|on leave|secondment|acting|deputy|interim)\b')
BLOCKS=set('p div li br article section address tr h1 h2 h3 h4 h5 h6 main dl dt dd hr title'.split())

class Page(HTMLParser):
    def __init__(self,html=''):
        super().__init__(convert_charrefs=True)
        self.lines, self.heads, self.links, self.schema=[],[],[],[]
        self.part=[]
        self.anchor=None
        self.skip=self.heading=''
        self.script=None
        self.feed(html)
        self.close()
        self.flush()

    def flush(self):
        v=' '.join(''.join(self.part).split())
        self.part=[]
        if v:
            if self.heading and len(self.heads)<18:self.heads.append(v[:240])
            if len(self.lines)<600:self.lines.append(v[:1000])

    def handle_starttag(self,tag,attrs):
        if self.skip:return
        a=dict(attrs)
        if tag in ('script','style','svg','footer','noscript','template','nav','iframe'):
            self.skip=tag
            if tag=='script' and a.get('type')=='application/ld+json':self.script=[]
            return
        if tag in BLOCKS:self.flush()
        if tag in ('title','h1','h2','h3'):self.heading=tag
        if tag=='a' and a.get('href'):self.anchor=[a['href'],[]]

    def handle_data(self,text):
        if self.skip:
            if self.script is not None:self.script.append(text)
            return
        self.part.append(text)
        if self.anchor:self.anchor[1].append(text)

    def handle_endtag(self,tag):
        if self.skip:
            if self.skip!=tag:return
            if self.script is not None:
                try:
                    x=json.loads(''.join(self.script)[:150000])
                    items=x if isinstance(x,list) else x.get('@graph',[x]) if isinstance(x,dict) else []
                    self.schema.extend(o for o in items[:50] if isinstance(o,dict) and o.get('@type')=='Person')
                except (TypeError,ValueError,RecursionError):pass
                self.script=None
            self.skip=''
            return
        if tag in BLOCKS:self.flush()
        if tag==self.heading:self.heading=''
        if tag=='a' and self.anchor:
            url,words=self.anchor
            if len(self.links)<400:self.links.append((url,' '.join(''.join(words).split())[:200]))
            self.anchor=None

def clean_name(text):
    return re.sub(r'^(?:(?:dr|professor|prof|mr|ms|mrs) )+','',norm(text))

def named(name,text):
    n=norm(name)
    return len(n.split())>1 and clean_name(text)==n

def institution_in(text):
    sentence=' '+norm(text)+' '
    return {k for k,opts in ORG_NAMES.items() if any(' '+v+' ' in sentence for v in opts)}

def has_name(name, page):
    # A name elsewhere in a staff list, paper or footer does not establish authorship.
    return any(named(name, re.split(r'\s*[|·–—]\s*| - | :: ',h)[0]) for h in page.heads[:6]) or any(
        named(name,x.get('name','')) for x in page.schema if isinstance(x.get('name'),str))

def source_links(page, url, name, kind):
    """Only one hop to a known employer or a profile explicitly linked by that employer."""
    found={}
    for href,label in page.links:
        # Most staff list links belong to other people. Test the label before parsing a URL.
        if kind=='roster' and not named(name,label):
            continue
        try:
            link=tidy(urljoin(url,href))
            loc=urlsplit(link)
            if not safe_url(link) or not link.startswith('https://') or loc.query or loc.path in ('','/'): continue
            host=domain(link)
            org=institution(link)
            if kind=='roster' and org and org==institution(url):
                found[link]='roster'
            if kind=='personal' and org and (named(name,label) or org in institution_in(label)
                  or norm(label) in ('faculty profile','university profile','institutional profile','staff page','faculty page')):
                found[link]='official'
            if kind=='official' and norm(label) in ('personal website','personal page','personal homepage','academic website','homepage','website'):
                if host=='sites.google.com' or host.endswith('.github.io') or norm(name).split()[-1] in host.split('.')[0]:
                    found[link]='personal'
        except (ValueError,IndexError):continue
        if len(found)>=3:break
    return found

def professional(email,org,name):
    if not EMAIL.fullmatch(email) or not org:return False
    local,host=email.lower().split('@')
    if not (belongs(host,org) or host in ORG[org].get('email_domains',[])) or norm(local).replace(' ','') in {
        'office','contact','administration','admin','admissions','info','director','principal','chair','hod','registrar','support','dean','research','department','economics','webmaster'}:
        return False
    words=norm(name).split()
    parts=norm(local).split()
    names=set(words)|{w[0] for w in words}
    if len(parts)>1 and any(t not in names for t in parts):return False
    if len(parts)==1 and local not in names and local not in {
            ''.join(words),words[0][0]+words[-1],words[0]+words[-1][0]}:return False
    return any(len(w)>=4 and w in local for w in words)

def current_claims(name, page, kind, url):
    """Return explicit candidate pairs (catalogue employer, controlled position)."""
    if kind not in ('official','personal') or not has_name(name,page):return set()
    inst=institution(url)
    pairs=set()
    for block in page.schema:
        if not isinstance(block.get('name'),str) or not named(name,block['name']):continue
        employers=block.get('worksFor') or []
        if not isinstance(employers,list):employers=[employers]
        role=block.get('jobTitle','')
        if not isinstance(role,str) or norm(role) not in BY_ROLE:continue
        for e in employers:
            v=e.get('name') if isinstance(e,dict) else e
            if isinstance(v,str):
                for k,labels in ORG_NAMES.items():
                    if norm(v) in labels:pairs.add((k,BY_ROLE[norm(role)]))
    lines=[norm(v) for v in page.lines[:65]]
    for i,line in enumerate(lines):
        if not line or NEGATIVE.search(line):continue
        if re.search(r'\b(?:19|20)\d\d\b',line):continue
        # A standalone position immediately following the person's name on an employer page.
        if kind=='official' and inst and line in BY_ROLE and i and named(name,lines[i-1]):
            pairs.add((inst,BY_ROLE[line]))
        intro=re.match(r'^(?:i am|i m|currently i am|current position|current appointment|'+re.escape(norm(name))+r' is) (?:currently )?(?:an? |the )?(.+)$',line)
        if not intro:continue
        for r in ROLES:
            prefix=norm(r)+' '
            if not intro[1].startswith(prefix):continue
            org=re.sub(r'^(?:at|with|in) (?:the )?','',intro[1][len(prefix):])
            for k,labels in ORG_NAMES.items():
                if org in labels:pairs.add((k,r))
    return pairs

def analyse(p, kind, seed, page, result):
    url=result['url']
    identity=has_name(p['name'],page)
    head=' '.join(page.lines[:45])[:4200]
    context=norm(head)
    claims=current_claims(p['name'],page,kind,url)
    concern=bool(re.search(r'\b(in memoriam|obituary|deceased|former (faculty|member|staff|employee|professor|lecturer)|passed away|retired|emeritus|emerita|visiting professor|adjunct professor|on leave)\b',context))
    if len(claims)>1 or len(page.schema)>1:concern=True
    org,role=next(iter(claims)) if len(claims)==1 else ('','')
    official=kind=='official' and org and institution(url)==org
    if kind=='official' and org and not official:concern=True
    if identity and kind=='official' and org and not any(named(p['name'],h) for h in page.heads[:6]) and not page.schema:
        concern=True
    # A speciality or a second post must not silently become a simpler title.
    emails={e.casefold() for e in EMAIL.findall(head)}
    emails.update(raw[7:].split('?')[0].lower() for raw,_ in page.links if raw.lower().startswith('mailto:'))
    public=[e for e in emails if professional(e,org,p['name'])]
    if len(emails)>1:public=[]
    return dict(kind=kind,seed=seed,url=url,match=identity,org=org,role=role,concern=concern,
        workplace=bool(org and ORG[org].get('place') and ' '+norm(ORG[org]['place'].rsplit(', ',1)[0])+' ' in ' '+context+' '),
        mail=public[0] if len(public)==1 else '',permanent=result.get('permanent',False),
        mentions=sorted(institution_in(head)), current_mention=bool(identity and norm(p.get('currentRole') or p.get('role') or p.get('rank')) and
          (' '+norm(p.get('currentRole') or p.get('role') or p.get('rank'))+' ') in ' '+context+' '))
