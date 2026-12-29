"""Compare a supplied Economics roster with serving faculty. Never alter the register."""
from collections import defaultdict
import re

from directory import norm
from evidence import Page


_RANK = re.compile(r"((?:(?:assistant|associate|senior) )?professor|reader|lecturer)"
                   r"(?: head of (?:the )?department| (?:former )?director delhi school of economics)?")
_TEMP = re.compile(r"\b(?:guest|temporary|visiting|adjunct|ad hoc|adhoc|emeritus|honorary|contractual)\b")


def _name(line):
    if not re.fullmatch(r"[^\W\d_][^\W\d_ .,'’-]*(?:[ .,'’-]+[^\W\d_]+)*\.?", line):
        return ""
    if line.count(",") > 1 or _TEMP.search(norm(line)):
        return ""
    if "," in line:
        family, given = line.split(",")
        line = given.strip() + " " + family.strip()
    name = re.sub(r"^(?:(?:dr|prof|professor) )+", "", norm(line))
    if re.search(r"\b(faculty|professor|department|economics|lecturer|research|fields?)\b", name):
        return ""
    return name.replace(" ", "")


def inspect_roster(directory, html):
    """Report only aggregate counts and existing keys, never scraped names or contacts."""
    serving = {k: p for k, p in directory.people.items() if k.startswith("faculty:") and p.get("serving")}
    report = dict(status="unavailable", serving=len(serving), regular=0, unmatched=0,
                  name_matches=[], role_matches=[], role_disagreements=[], possible_absences=[])
    if not serving or not isinstance(html, str) or not html.strip():
        return report
    try:
        lines = Page(html).lines
    except (AssertionError, ValueError, TypeError, RecursionError):
        return report
    if len(lines) >= 600:  # Page may have truncated an incomplete listing.
        return report

    known = defaultdict(set)
    for key, person in serving.items():
        for label in [person["name"], *person.get("alias", "").split("|")]:
            name = _name(label.strip())
            if name:
                known[name].add(key)
    regular, excluded = {}, False
    for i, line in enumerate(lines):
        normal = norm(line)
        if normal in {"regular faculty", "permanent faculty", "faculty members", "current faculty"}:
            excluded = False
        if _TEMP.search(normal) and re.search(r"\bfaculty(?: members)?$", normal):
            excluded = True
        rank = _RANK.fullmatch(normal)
        if not rank or excluded:
            continue
        name = _name(lines[i-1]) if i else ""
        if not name or (name in regular and regular[name] != rank[1]):
            return report
        regular[name] = rank[1]

    matched = {}
    for name, rank in regular.items():
        ids = known.get(name, set())
        if len(ids) > 1:
            return report
        if ids:
            key = next(iter(ids))
            if key in matched and matched[key] != rank:
                return report
            matched[key] = rank
    # A partial or unrelated page is insufficient evidence of an absence.
    if len(matched) * 3 < len(serving) * 2 or len(matched) * 2 < len(regular):
        return report
    same = sorted(k for k, rank in matched.items() if rank == norm(serving[k].get("rank")))
    report.update(status="ok", regular=len(regular), unmatched=sum(n not in known for n in regular),
                  name_matches=sorted(matched), role_matches=same,
                  role_disagreements=sorted(set(matched) - set(same)),
                  possible_absences=sorted(set(serving) - set(matched)))
    return report
