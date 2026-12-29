"""Advisory offline checks. The report contains only directory keys and labels."""
import csv
import re
from collections import defaultdict
from pathlib import Path

from directory import employer, institution, norm, title
from evidence import EMAIL

ROOT = Path(__file__).resolve().parents[2]


def _phd(p, flags):
    if not p.get("thesis"):
        flags.add("missing thesis")
    if not p.get("supervisor"):
        flags.add("missing supervisor")
    batch = p.get("batch") or {}
    if not isinstance(batch, dict):
        batch = {}
    if not all(type(batch.get(k)) is int and batch[k] > 0 for k in ("number", "year")):
        flags.add("missing convocation")
    sources = p.get("sources") or []
    refs = [p.get("degreeN")]
    if p.get("thesis"):
        refs.append(p.get("thesisSource"))
    refs.extend(p[k] for k in ("librarySource", "affiliationRef") if k in p)
    if "ref" in batch:
        refs.append(batch["ref"])
    for job in p.get("career", []):
        for role in job.get("roles", []):
            if len(role) == 3 and isinstance(role[2], list):
                refs.extend(role[2])
    for n in refs:
        if type(n) is not int or not 1 <= n <= len(sources):
            flags.add("invalid source reference")
            continue
        source = sources[n-1]
        if not (isinstance(source, list) and len(source) >= 2 and source[0] and
                isinstance(source[1], str) and re.match(r"^https?://[^/\s]+", source[1])):
            flags.add("source link needs review")


def _faculty(p, flags):
    periods = p.get("periods") or []
    if any(isinstance(x.get("start"), int) and isinstance(x.get("end"), int)
           and x["start"] > x["end"] for x in periods):
        flags.add("service years reversed")
    serving = p.get("serving")
    if serving and (p.get("retired") or p.get("deceased") or not periods
                    or not any(period.get("end") is None for period in periods)
                    or institution(p.get("home")) not in ("", "dse.du.ac.in")):
        flags.add("DSE service conflict")
    if not serving and any("Serving" in row for row in p.get("service", [])):
        flags.add("DSE service conflict")


def audit(directory, output_dir: Path) -> int:
    flags = defaultdict(set)
    names = defaultdict(set)
    for key, p in directory.people.items():
        labels = flags[key]
        try:
            aliases = p.get("aliases") or p.get("alias") or []
            if isinstance(aliases, str):
                aliases = re.split(r"[·|]", aliases)
            for n in [p["name"], *aliases]:
                canonical = norm(n).replace(" ", "")
                if canonical:
                    names[canonical].add(key)
            mail = p.get("email")
            if mail and (not EMAIL.fullmatch(mail) or ".." in mail or ".@" in mail
                         or any(x.startswith("-") or x.endswith("-") for x in mail.split("@")[-1].split("."))):
                labels.add("malformed email")
            for field in ("photo", "photoBackup"):
                path = p.get(field)
                if isinstance(path, list):
                    path = path[0] if path else None
                if path and not path.startswith(("https://", "http://", "//", "data:")):
                    image = (ROOT / path).resolve()
                    if ROOT not in image.parents or not image.is_file():
                        labels.add("missing local portrait")
            if key.startswith("phd:"):
                _phd(p, labels)
            elif key.startswith("faculty:"):
                _faculty(p, labels)
        except (TypeError, ValueError, KeyError, AttributeError, OSError, RuntimeError):
            labels.add("record structure needs review")

    for keys in names.values():
        if len(keys) < 2:
            continue
        ordered = sorted(keys, key=lambda k: not k.startswith("phd:"))
        rows = [directory.people[k] for k in ordered]
        if not directory.linked(ordered):
            for k in keys:
                flags[k].add("possible duplicate name or alias")
            continue
        current = [p for p in rows if p.get("current") or p.get("serving")]
        employers = {institution(p.get("home")) or norm(employer(p)) for p in current}
        roles = {norm(title(p)) for p in current}
        for k in keys:
            if len(employers - {""}) > 1:
                flags[k].add("linked institution mismatch")
            if len(roles - {""}) > 1:
                flags[k].add("linked role mismatch")

    output_dir.mkdir(parents=True, exist_ok=True)
    rows = [(k, "; ".join(sorted(v))) for k, v in sorted(flags.items()) if v]
    with (output_dir / "quality.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Directory ID", "Review flags"])
        writer.writerows(rows)
    return len(rows)
