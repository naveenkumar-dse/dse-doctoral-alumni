"""Flag public appointment discrepancies without giving staff lists publication authority."""
from collections import Counter, defaultdict
import re

from directory import ORG, domain, employer, institution, norm, protected, title
from evidence import clean_name, named


class AuditFacts(dict):
    """The decision engine sees only the original evidence rows."""
    def __init__(self):
        super().__init__()
        self.lists = defaultdict(set)
        self.roster_status = {}
        self.check_listing = set()


def name_key(label):
    # Initials may be punctuated. Avoid substring, surname and fuzzy matches.
    text = clean_name(label)
    if len(text.split()) < 2 or len(text) > 90 or not re.fullmatch('[a-z ]+', text):
        return ''
    return text.replace(' ', '')


def names(p):
    aliases = p.get('aliases') or p.get('alias') or []
    if isinstance(aliases, str):
        aliases = re.split(r'[·|]', aliases)
    return {name_key(v) for v in [p['name'], *aliases] if isinstance(v, str)} - {''}


def roster_org(url):
    # The DU list covers the Economics department alone. Other DU hosts may be colleges.
    if url == 'https://www.du.ac.in/index.php?page=department-of-economics':
        return 'dse.du.ac.in'
    return institution(url)


def compare(facts, directory, keys, rosters, cache):
    """Compare exact names, including those without a stored personal page."""
    index = defaultdict(set)
    for key in keys:
        p = directory.people[key]
        if not protected(p):
            for label in names(p):
                index[label].add(key)
    at_home = Counter()
    for url in rosters:
        page, result = cache[url]
        org = roster_org(url)
        if result['status'] != 'ok':
            facts.roster_status[url] = result['status']
            continue
        if (not org or result.get('pdf') or domain(result['url']) != domain(url)
                or roster_org(result['url']) != org):
            facts.roster_status[url] = 'unconfirmed destination'
            continue
        labels = [*page.lines, *(label for _, label in page.links)]
        hits = {key for label in labels for key in index.get(name_key(label), ())}
        facts.roster_status[url] = 'name found' if hits else 'no exact name found'
        for key in hits:
            facts.lists[key].add(org)
        if url in (
            'https://iegindia.org/researchers/', 'https://icrier.org/researchers/',
            'https://isid.org.in/faculty/', 'https://csep.org/researchers/',
            'https://www.iwmi.org/people/'):
            # These lists cover a whole institution. Never infer a departure.
            known = {identity for identity in (
                name_key(directory.people[key]['name']) for key in hits
                if directory.people[key].get('current') and known_employer(directory.people[key]) == org
            ) if identity}
            at_home[org] = max(at_home[org], len(known))
    for key in keys:
        p = directory.people[key]
        if not p.get('current') or protected(p):
            continue
        org = known_employer(p)
        if at_home[org] >= 3 and org not in facts.lists.get(key, set()):
            facts.check_listing.add(key)


def known_employer(p):
    org = institution(p.get('home'))
    if org:
        return org
    text = norm(employer(p))
    keys = [k for k, meta in ORG.items() if text and text in {
        norm(label) for label in [meta['name'], *meta.get('aliases', [])]}]
    return keys[0] if len(keys) == 1 else ''


def title_differs(p, page):
    """A job label beside a person's name can justify review, never a new rank."""
    if not p.get('current') or not title(p):
        return False
    for name, line in zip(page.lines[:100], page.lines[1:101]):
        if not named(p['name'], name):
            continue
        job = re.sub(r'^(?:position|designation|post) ', '', norm(line))
        if not re.search(r'\b(professor|researcher|fellow|economist|director|lecturer|reader|consultant|adviser|advisor)\b', job):
            continue
        if len(job.split()) > 10 or re.search(r'\b(previous|formerly|was|is|since|until|joined)\b|\d', job):
            continue
        if job == 'professor visiting':
            job = 'visiting professor'
        actual = norm(title(p))
        rank = r'^(?:(?:visiting|honorary|adjunct|assistant|associate|senior|principal|regional|research|distinguished|emeritus) )*(?:professor|researcher|fellow|economist|director|lecturer|reader|consultant|adviser|advisor)(?: emeritus| emerita| visiting)?\b'
        seen, listed = re.match(rank, job), re.match(rank, actual)
        if seen and listed and seen[0] != listed[0]:
            return True
    return False


def alerts(p, rows, lists):
    labels = set()
    if protected(p):
        return labels
    home = known_employer(p)
    page = institution(p.get('staffPage'))
    if p.get('current') and home and page and home != page:
        labels.add('staff page at another institution')
    if lists - {home}:
        labels.add('other staff list' if p.get('current') else 'possible appointment on staff list')
    for row in rows:
        if row.get('status') != 'identified':
            continue
        org = institution(row.get('url'))
        if row['kind'] in ('official', 'roster', 'lead') and org and org != home:
            labels.add('named page at another institution')
        if row.get('job_label_differs'):
            labels.add('different job title on page')
    return labels
