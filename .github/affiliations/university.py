"""Discover candidates in DU's Economics bibliographies. A second source is required."""
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import reader
from evidence import Page

LANDING = "https://duls.du.ac.in/duls/thesesabstracts"
_CONVOCATION = re.compile(r"(\d{1,3})(?:st|nd|rd|th)\s+(?:Annual\s+)?Convocation[\s,–-]+(20\d\d)", re.I)
_ENTRY = re.compile(r"^(\d{1,3})\.\s*(.*)$")
_SUP = re.compile(r"^Supervisors?\s*:\s*(.*)$", re.I)
_MPHIL = re.compile(r"M\.?\s*Phil\.?\s+Dissertations?", re.I)
_NAME = re.compile(r"[A-Za-z][A-Za-z. ’'’-]{1,99}")
_PREFIX = re.compile(r"\b(?:Prof(?:essor)?|Dr)\.?\s+", re.I)


def _link(base, href):
    """Follow only the DU Library's own static bibliography tree."""
    try:
        url = urljoin(base, href.strip().replace(" ", "%20"))
        p = urlsplit(url)
        path = unquote(p.path)
        if (p.scheme != "https" or p.netloc != "duls.du.ac.in" or p.query
                or not path.startswith(("/duls/sites/default/files/", "/oldcrl/Doc.Bib/"))
                or ".." in path or not re.fullmatch(r"[A-Za-z0-9. _()/&-]+", path)
                or not path.lower().endswith((".htm", ".html", ".pdf"))):
            return ""
        return "https://duls.du.ac.in" + quote(path, safe="/()&")
    except (UnicodeError, ValueError):
        return ""


def _read(url, pdf=False):
    response = reader.fetch(url)
    if response.get("status") != "ok" or response.get("url", url) != url:
        return None
    if pdf:
        return response.get("pdf_text") or None
    html = response.get("html")
    if not html:
        return None
    return [(target, label) for href, label in Page(html).links
            if (target := _link(url, href))]


def _contents(start):
    links = _read(start)
    if not links:
        return []
    if any(label.casefold() == "economics" for _, label in links):
        return links
    # Cover pages frequently contain only image anchors with no visible label.
    urls = {u for u, _ in links if re.search(r"/contents?\.html?$", u, re.I)}
    if len(urls) == 1:
        return _read(urls.pop()) or []
    return []


def _name(line):
    m = re.fullmatch(r"([A-Z][A-Z. ’'-]*)\s*\(([^()]+)\)", line)
    if m:
        line = m[2].strip() + " " + m[1].strip().title()
    elif line.isupper():
        line = line.title()
    else:
        return ""
    return line if _NAME.fullmatch(line) and len(line.split()) > 1 else ""


def _parse_entry(lines, idx, degree):
    mark = _ENTRY.fullmatch(lines[idx])
    if not mark:
        return None
    cursor = idx + 1
    raw = mark[2]
    if not raw and cursor < len(lines):
        raw = lines[cursor]
        cursor += 1
    name = _name(raw)
    if not name:
        return None
    title = []
    for pos in range(cursor, min(cursor + 7, len(lines))):
        part = lines[pos]
        supervisor = _SUP.fullmatch(part)
        if supervisor:
            break
        if _ENTRY.match(part) or part.lower() in ("abstract", "doctoral theses") or _MPHIL.fullmatch(part):
            return None
        title.append(part)
    else:
        return None
    thesis = " ".join(title).rstrip(".")
    if (not 5 <= len(thesis) <= 450 or re.search(r"[<>@{}\\]|https?://|viva.voce", thesis, re.I)
            or not thesis[0].isalpha()):
        return None
    guide = supervisor[1]
    pos += 1
    if pos < len(lines) and (not guide or guide.endswith((" and", ",")) or lines[pos].startswith("and ")):
        guide = (guide + " " + lines[pos]).strip()
        pos += 1
    guide = _PREFIX.sub("", guide)
    if not _NAME.fullmatch(guide) or len(guide.split()) < 2 or guide.endswith(" and"):
        return None
    # The accession number separates a doctoral record from its abstract.
    if degree == "phd" and (pos >= len(lines) or not re.fullmatch(r"Th\s*\d{3,8}", lines[pos], re.I)):
        return None
    return name, thesis, guide


def _chapter(text, url, number, years, supplement=False):
    lines = [(page, " ".join(line.split())) for page, chunk in enumerate(text.split("\f"), 1)
             for line in chunk.splitlines() if line.strip()]
    words = [value for _, value in lines]
    if supplement:
        head = " ".join(words[:10])
        reference = _CONVOCATION.search(head)
        if (not reference or not re.search(r"THESES OF THE PREVIOUS (?:YEAR|CONVOCATION)", head, re.I)
                or not re.search(r"degree of Ph\.?\s*D\.?", head, re.I)
                or int(reference[1]) != number - 1 or years.get(number - 1) != int(reference[2])
                or "Doctoral Theses" not in words[:10]):
            return None
        number -= 1
        if "ECONOMICS" not in words:
            return []
        start = words.index("ECONOMICS") + 1
        if start == len(words) or not _ENTRY.match(words[start]):
            return None
        degree = "phd"
    else:
        if "ECONOMICS" not in words[:4]:
            return None
        start = words.index("ECONOMICS") + 1
        if start == len(words) or not (words[start].lower() == "doctoral theses" or _MPHIL.fullmatch(words[start])):
            return None
        degree = ""
    rows = []
    for i in range(start, len(words)):
        word = words[i]
        if _MPHIL.fullmatch(word):
            if supplement:
                break
            degree = "mphil"
        elif word.lower() == "doctoral theses":
            degree = "phd"
        elif _ENTRY.match(word):
            entry = _parse_entry(words, i, degree)
            if entry:
                name, title, guide = entry
                rows.append(dict(degree=degree, name=name, thesis=title, supervisor=guide,
                                 batch=years[number], number=number, du_url=url + "#page=" + str(lines[i][0])))
        elif word.isupper() and i + 1 < len(words) and _ENTRY.match(words[i + 1]):
            # Never cross into Education, Finance and Business Economics or another subject.
            break
    return rows


def discover_du():
    """Read the four most recent ceremonies, keeping both convocations in a single year."""
    links = _read(LANDING)
    if not links:
        return [], ["DU bibliography landing page unavailable"]
    index = {}
    for url, label in links:
        match = _CONVOCATION.fullmatch(label)
        if not match:
            continue
        number, year = int(match[1]), int(match[2])
        if number in index and index[number] != (year, url):
            return [], ["DU convocation labels conflict"]
        index[number] = (year, url)
    if not index:
        return [], ["DU convocation links unavailable"]
    years = {n: info[0] for n, info in index.items()}
    output, notes, previous = [], [], set()
    for n in sorted(index, reverse=True)[:4]:
        links = _contents(index[n][1])
        main = {url for url, title in links if title.casefold() == "economics"
                and re.search(r"/Economics\.pdf$", url, re.I)}
        supplements = {url for url, title in links if url.lower().endswith(".pdf")
                       and re.fullmatch(r"Theses (?:Awarded in|of) the Previous (?:Year|Convocation)", title, re.I)}
        if len(main) != 1:
            notes.append(f"DU {n}: Economics chapter unavailable or ambiguous")
            continue
        if len(supplements) > 1:
            notes.append(f"DU {n}: ambiguous previous awards")
            supplements.clear()
        for url in [*main, *supplements]:
            extra = url in supplements
            label = "supplement" if extra else "Economics"
            if url in previous:
                notes.append(f"DU {n}: repeated document link")
                continue
            previous.add(url)
            text = _read(url, pdf=True)
            rows = _chapter(text, url, n, years, extra) if text else None
            if rows is None or (not rows and not extra):
                notes.append(f"DU {n}: {label} unavailable or unrecognised")
                continue
            output.extend(rows)
            notes.append(f"DU {n}: {label} records {len(rows)}")
    return output, notes
