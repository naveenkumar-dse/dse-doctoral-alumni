"""Confirm person pages independently of the staff list used to locate them."""
from directory import institution, tidy, independent
from evidence import analyse, professional
from policy import publishable


def confirm_profiles(person, rows, cache):
    # A list can supply a URL. Only the individual page can supply a job.
    personal = [r for r in rows if r['kind'] == 'personal' and r['status'] == 'identified'
                and r['anchor'] and not r['concern'] and r['org'] and r['mail']]
    if not personal:
        return
    candidates = []
    for row in rows:
        if row['kind'] != 'roster' or row['status'] != 'identified' or row['anchor']:
            continue
        url = row['seed']
        page, result = cache[url]
        if (url != row['url'] or not publishable(url) or result.get('pdf')
                or not any(r['org'] == institution(url) for r in personal)):
            continue
        try:
            staff = analyse(person, 'official', url, page, result)
        except (ValueError, TypeError, IndexError, RecursionError):
            continue
        if (not staff['match'] or staff['concern'] or not staff['org']
                or not professional(staff['mail'], staff['org'], person['name'])):
            continue
        if any(independent(r['url'], url) and all(r[f] == staff[f] for f in ('org','role','mail'))
               for r in personal):
            candidates.append((row,staff))
    # Two plausible landing pages can indicate two units or an archived role.
    if len(candidates) == 1:
        row, staff = candidates[0]
        row.update(staff,anchor=False,discovered=True)


def missing_profile(person, rows):
    """Return only an explicit removal response from the stored staff destination."""
    previous = tidy(person.get('staffPage'))
    if not previous or not publishable(previous) or not institution(previous):
        return None
    return next((r for r in rows if r.get('seed') == previous and r['kind'] == 'official'
                 and r['status'] in ('http_404','http_410')), None)
