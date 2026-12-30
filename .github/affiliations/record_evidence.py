"""Read-only name and dissertation checks. No observation here can approve a change."""
from collections import defaultdict
import re
from urllib.parse import urlsplit
from directory import norm, tidy, domain
from reader import safe_url

CATALOGUES = ('https://crl.du.ac.in/rtl/THESIS1.pdf',
              'https://crl.du.ac.in/rtl/classtheses.pdf')
_HEADING = re.compile(r'^([A-Z][A-Z .\'-]{1,52}?)\s*\(([A-Za-z][A-Za-z .\'-]{0,68})\)\s*[.,]?$')
_PREFIX = re.compile(r'^(?:(?:mr|ms|mrs|professor|prof|dr|shri|shrimati|late) )+')
_SPLIT = re.compile(r'\s*[|·–—]\s*| - | :: |, (?:Ph\.?D|DPhil|MA|MPhil|Professor|Associate Professor|Assistant Professor)\b',re.I)


def name_key(label):
    """Accept full recorded spellings and compressed initials, never substrings."""
    value=' '.join(label.split())
    if not value or len(value)>110:return ''
    split=_HEADING.fullmatch(value)
    if split:value=split[2]+' '+split[1]
    elif value.count(',')==1:
        family,given=value.split(',')
        if family.strip() and given.strip():value=given+' '+family
    value=_PREFIX.sub('',norm(value))
    if not re.fullmatch('[a-z]+(?: [a-z]+)+',value) or max(map(len,value.split()))<3:return ''
    return value.replace(' ','')


def keys(person):
    aliases=person.get('aliases') or person.get('alias') or []
    if isinstance(aliases,str):aliases=re.split(r'[·|]',aliases)
    values=[person['name'],*aliases]
    return {name_key(re.sub(r'\s+\((?:RTL|library spelling)\)$','',s)) for s in values if isinstance(s,str)}-{''}


def page_evidence(person,page,is_pdf=False):
    """Allow alternate bylines only as additional evidence outside the decision rules."""
    expected=keys(person)
    if not expected:return set()
    if is_pdf:
        # A conference attendee or supervisor on a later page is not the CV owner.
        head=page.lines[:16]
        if not re.search(r'\b(curriculum vitae|cv|resume|faculty profile|biographical sketch|bio data)\b',
                         norm(' '.join(head))):
            return set()
        for line in head[:10]:
            value=re.sub(r'^(?:name|curriculum vitae(?: of)?|cv|resume)\s*[:\-–]?\s*','',line,flags=re.I)
            if name_key(value) in expected:return {'Additional CV heading'}
        return set()
    for heading in list(page.heads[:8])+[v.get('name','') for v in page.schema[:4]]:
        if not isinstance(heading,str):continue
        for part in _SPLIT.split(heading)[:4]:
            if name_key(part) in expected:return {'Additional profile heading'}
    return set()


def catalogue_index(text):
    """Index bounded author blocks, allowing the record to span a page break."""
    entries=defaultdict(set)
    label=None
    block=[]
    def finish():
        if label and block:
            record=norm(' '.join(block))
            if record:entries[label].add(record)
    for line in text[:3000000].splitlines():
        line=' '.join(line.split())
        if not line:continue
        if len(line)<=110 and _HEADING.fullmatch(line):
            finish()
            label=name_key(line)
            block=[]
        elif not label and re.fullmatch(r"[A-Z][A-Za-z'.-]*(?: [A-Z][A-Za-z'.-]*){1,6}",line):
            # Some catalogue entries use an unpunctuated family name first.
            label=name_key(line)
            block=[]
        elif not label and re.fullmatch('[A-Z]{4,40}',line):
            label='family:'+norm(line)
            block=[]
        elif label and len(block)<12:
            if re.fullmatch(r'\d{7,10}',line):
                finish()
                label=None
            else:block.append(line[:350])
    finish()
    return entries


def in_catalogue(person,indices):
    aliases=keys(person)
    title=norm(person.get('thesis') or person.get('title') or '')
    if len(title)<20 or len(title.split())<4:title=''
    hits=set()
    for index in indices:
        for label in aliases:hits.update(index.get(label,()))
    if not hits and title:
        # Abbreviations are useful only alongside the full title. They are
        # reported separately and never treated as exact author matches.
        words=norm(person['name']).split()
        if len(words)>1:
            variants=[''.join(words[-1:]+words[:-1]),'family:'+words[-1],
                      ''.join(w[0] for w in words[:-1])+words[-1]]
            if any((' '+b+' ').startswith(' '+title+' ') for idx in indices
                   for key in variants for b in idx.get(key,())):
                return {'Library title with variant author'}
    if not hits:return set()
    if title and any((' '+block+' ').startswith(' '+title+' ') for block in hits):
        return {'Library author and title'}
    # Retain headings as name leads only. A dissertation need not be a PhD.
    return {'Library author only'}


def citation_urls(person):
    """Only published, clean links. Ignore contact fields, site roots and login pages."""
    links=[]
    for row in (person.get('phd') or {}).get('evidence',[]):
        if isinstance(row,list) and len(row)>1:links.append(row[1])
    links.append(person.get('photoPage',''))
    for row in person.get('sources',[]):
        if isinstance(row,list) and len(row)>1:links.append(row[1])
    seen=set()
    for raw in links:
        if not isinstance(raw,str) or not raw.startswith('https://'):continue
        try:
            url=tidy(raw)
            loc=urlsplit(url)
            if (url in seen or url in CATALOGUES or not safe_url(url) or len(url)>480
                    or not loc.path.strip('/') or re.search(r'(?:signin|logout|login|/admin/|/wp-admin/)',url,re.I)
                    or domain(url) in ('opac.duls.du.ac.in','scribd.com','drive.google.com')
                    or loc.query and not (domain(url)=='indcat.inflibnet.ac.in'
                        and re.fullmatch('id=th_[0-9]+',loc.query))):
                continue
            seen.add(url)
            yield url
        except (ValueError,UnicodeError,TypeError):continue


def named_reference(person,text,is_pdf=False):
    """Documentary mentions remain separate from individual person pages."""
    expected=keys(person)
    if not expected or not text:return False
    body=' '+norm(text[:110000])+' '
    # Do not infer a person's identity by expanding initials.
    names=[person['name']]
    variants=person.get('alias') or person.get('aliases') or []
    if isinstance(variants,str):variants=re.split(r'[·|]',variants)
    for raw in names+list(variants):
        if not isinstance(raw,str) or name_key(raw) not in expected:continue
        heading=_HEADING.fullmatch(raw.strip())
        if heading:raw=heading[2]+' '+heading[1]
        parts=norm(raw).split()
        if len(parts)<2:continue
        for order in (parts,parts[-1:]+parts[:-1]):
            if ' '+' '.join(order)+' ' in body:return True
    return False
