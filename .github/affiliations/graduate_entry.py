"""Insert one independently verified Economics degree into the public directory.

This module validates the directory representation. The calling verifier must
establish the award, match the name and title, and read the advisor from DU.
"""
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import json
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from directory import domain, identity, norm
from reader import safe_url


_DSE = {"econdse.org", "dse.du.ac.in", "economics.du.ac.in"}
_DU = {"du.ac.in", "duls.du.ac.in", "crl.du.ac.in", "durslt.du.ac.in", "exam.du.ac.in",
       "examination.du.ac.in", "convocation.du.ac.in"}
_REQUIRED = {"degree", "name", "thesis", "supervisor", "batch", "dse_url", "du_url"}
# Correspond to the variant spellings accepted by the directory's advisorKeys.
_ADVISOR_ALIASES = {
    "Badal Mukherji": ("Badal Mukhopadhyay", "B. Mukhopadhyaya"),
    "M. D. Chaudhuri": ("Mrinal Datta Chaudhuri", "Mrinal K. Datta Chaudhuri", "M. K. D. Choudhuri"),
    "Jagdish Bhagwati": ("J. Bhagwati",), "Amartya Sen": ("A. K. Sen",),
    "Pranab K. Bardhan": ("Pranab Bardhan",),
}


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        return ""
    if any(unicodedata.category(c)[0] == "C" or c in "<>\\{}\u2028\u2029" for c in value):
        return ""
    return unicodedata.normalize("NFC", " ".join(value.split()))


def _name(value):
    v = re.sub(r"^(?:(?:Prof(?:essor)?|Dr|Mr|Mrs|Ms)\.?\s+)+", "", _text(value, 100), flags=re.I)
    if not re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-ž][A-Za-zÀ-ÖØ-öø-ÿĀ-ž. ’'-]*", v):
        return ""
    parts = norm(v).split()
    if len(parts) < 2 or not any(len(w) > 2 for w in parts):
        return ""
    if parts[0] in {"dr", "prof", "professor", "mr", "ms", "mrs", "shri", "smt", "late"}:
        return ""
    return v


def _key(value):
    return norm(value).replace(" ", "")


def _advisor(directory, name):
    match = re.search(r"^const dseFaculty=new Set\((\[.*\])\);$", directory.html, re.M)
    if not match or not name:
        return None
    found = [n for n in json.loads(match[1])
             if any(_key(name) == _key(a) for a in (n, *_ADVISOR_ALIASES.get(n, ())))]
    return found[0] if len(found) == 1 else None


def _official(url, hosts):
    if not safe_url(url) or len(url) > 650 or not url.startswith("https://"):
        return False
    u = urlsplit(url)
    path = unquote(u.path)
    return (domain(url) in hosts and u.netloc.isascii() and path.strip("/")
            and not re.search(r"""[<>'"\x00-\x1f\\{}%\x7f]""", path)
            and not re.search(r"/(?:\.{1,2}|login|logout|redirect|signin|wp-admin)(?:/|$)", path, re.I)
            and (not u.query or re.fullmatch(r"page=[\w-]+", u.query))
            and (not u.fragment or re.fullmatch(r"page=[1-9][0-9]{0,4}", u.fragment)))


def _batch(directory, year, number, url):
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).year
    if type(year) is not int or not 1950 <= year <= min(today, 2029):
        return None
    known = {p["batch"]["number"]: p["batch"] for p in directory.sections["phd"][1] if p.get("batch")}
    same_year = {n for n, b in known.items() if b["year"] == year}
    ordinals = {int(n) for n in re.findall(r"(?<!\d)(\d{1,3})(?:st|nd|rd|th)(?![a-z])", unquote(url), re.I)}
    if number is None:
        choices = ordinals or same_year
        if len(choices) != 1:
            return None
        number = next(iter(choices))
    if type(number) is not int or not 1 <= number <= 200 or ordinals - {number}:
        return None
    if number in known and known[number]["year"] != year:
        return None
    if number not in known and (same_year or any((n - number) * (b["year"] - year) < 0
                                                 for n, b in known.items())):
        return None
    if len(same_year) > 1 and any(not known[n].get("month") for n in same_year):
        return None
    batch = {"number": number, "year": year, "ref": 2}
    if known.get(number, {}).get("month"):
        batch["month"] = known[number]["month"]
    return batch


def _same_name(name, alias):
    left, right = norm(name).split(), norm(alias).split()
    if not right:
        return False
    if "".join(left) == "".join(right) or sorted(left) == sorted(right):
        return True
    # Hold variants with an omitted middle name or an expanded initial for review.
    a, b = left[0], right[0]
    return left[-1] == right[-1] and (a == b or (min(len(a), len(b)) == 1 and a[0] == b[0]))


def _title_key(s):
    return _key(s.replace("&", " and "))


def _collision(directory, name, slug, thesis):
    title = _title_key(thesis)
    for p in directory.people.values():
        if slug in (p.get("slug"), p.get("id")) or p.get("id") == "grad-" + slug:
            return "existing profile link"
        aliases = p.get("aliases") or p.get("alias") or []
        if isinstance(aliases, str):
            aliases = re.split(r"[·|]", aliases)
        if any(_same_name(name, n) for n in [p["name"], *aliases]):
            return "possible duplicate name"
        old = p.get("thesis") or p.get("title") or (p.get("phd") or {}).get("thesis")
        if old:
            prior = _title_key(old)
            if prior == title or (len(title) >= 40 and abs(len(title)-len(prior)) <= len(title)*.08
                                  and SequenceMatcher(None, title, prior, autojunk=False).ratio() >= .96):
                return "possible duplicate thesis"
    return None


def add_graduate(directory, candidate, *, explicit_mphil=False):
    """Return (directory key, 'added') or (None, review reason) without partial edits."""
    if not isinstance(candidate, dict) or not _REQUIRED <= candidate.keys() <= _REQUIRED | {"number"}:
        return None, "unexpected graduate fields"
    if candidate["degree"] == "mphil" and not explicit_mphil:
        return None, "explicit MPhil evidence required"
    if candidate["degree"] not in ("phd","mphil"):
        return None, "unknown degree"
    name = _name(candidate["name"])
    supervisor = _advisor(directory, _name(candidate["supervisor"]))
    if not name or not supervisor or _key(name) == _key(supervisor):
        return None, "name or DSE advisor needs review"
    thesis = _text(candidate["thesis"], 450)
    if (len(norm(thesis).split()) < 3 or len(_title_key(thesis)) < 12
            or re.search(r"https?://|javascript:|^[-+@=]|^title (?:unknown|unavailable)$", thesis, re.I)):
        return None, "thesis needs review"
    dse, du = candidate["dse_url"], candidate["du_url"]
    # The legacy Economics server still hosts departmental PDFs over HTTP.
    # The University record remains mandatory and must always use HTTPS.
    legacy_pdf = (safe_url(dse) and len(dse) <= 350 and re.fullmatch(
        r"http://econdse[.]org/wp-content/uploads/[A-Za-z0-9](?:[A-Za-z0-9_().-]|%20)*[.](?i:pdf)",
        dse))
    if not _official(du, _DU) or not (legacy_pdf or _official(dse, _DSE)):
        return None, "official records need review"
    batch = _batch(directory, candidate["batch"], candidate.get("number"), du)
    if not batch:
        return None, "convocation needs review"
    slug = norm(name).replace(" ", "-")
    reason = _collision(directory, name, slug, thesis)
    if reason:
        return None, reason
    if candidate["degree"] == "mphil":
        row = dict(id=slug, name=name, title=thesis, supervisors=[supervisor], year=str(batch["year"]),
                   type="Convocation", area="", org="", work="", history=[], doctorate="", aliases=[],
                   photo="", sources=["Department of Economics viva notice","University of Delhi convocation"],
                   awardLinks=[dse,du])
        key="mphil:"+slug
        directory.sections["mphil"][1].append(row)
        directory.people[key]=row
        directory.groups[identity(row)].append(key)
        return key, "added"
    row = dict(id="grad-" + slug, slug=slug, name=name, thesis=thesis, supervisor=supervisor,
               decade=batch["year"] // 10 * 10, batch=batch, aliases="", career=[],
               sources=[["Department of Economics, doctoral research", dse, domain(dse)],
                        ["University of Delhi, convocation record", du, domain(du)]],
               thesisSource=1, degreeN=2)
    key = "phd:" + row["id"]
    directory.sections["phd"][1].append(row)
    directory.people[key] = row
    directory.groups[identity(row)].append(key)
    return key, "added"
