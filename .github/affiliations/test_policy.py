"""Offline checks for appointment evidence from synthetic staff and personal pages."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from directory import ORG
from evidence import Page, analyse, professional, source_links
from policy import LIMIT, decide, edit, pair, publishable

NAME = "Anaya Example"
MAIL = "anaya.example@ashoka.edu.in"
STAFF = "https://www.ashoka.edu.in/faculty/anaya-example/"
PERSONAL = "https://anaya-example.github.io/about/"
OLD = "https://www.alliance.edu.in/faculty/anaya-example/"
ROLE = "Associate Professor of Economics"
KEY = "phd:fictional"


def profile():
    return dict(name=NAME, role="Assistant Professor of Economics", last="Alliance University",
                current=True, home=ORG["alliance.edu.in"]["home"], staffPage=OLD,
                academicSite=PERSONAL, email="anaya.example@alliance.edu.in",
                sources=[["Historical profile", OLD, "alliance.edu.in"]], affiliationRef=1)


def row(kind, role=ROLE, name=NAME, mail=MAIL, extra=""):
    url = STAFF if kind == "official" else PERSONAL
    line = role if kind == "official" else f"I am an {role} at Ashoka University."
    html = f'<h1>{name}</h1><p>{line}</p><address>Sonipat, India</address>{extra}'
    if mail:
        html += f'<a href="mailto:{mail}">Email</a>'
    data = analyse(profile(), kind, url, Page(html), {"url": url})
    return dict(data, status="identified" if data["match"] else "name_unconfirmed",
                anchor=kind == "personal")


def evidence():
    return [row("personal"), row("official")]


def simulate(people, groups=None, linked=True):
    directory = SimpleNamespace(people=people, countries={"India"},
                                groups=groups or {k: [k] for k in people},
                                linked=lambda keys: linked)
    return decide(directory, {k: evidence() for k in people})


class PolicyTests(unittest.TestCase):
    def test_move_and_citation(self):
        old = profile()
        decisions, changed = simulate({KEY: old})
        self.assertEqual(decisions[KEY], "verified change")
        fields = changed[KEY]["fields"]
        self.assertEqual(fields["last"], "Ashoka University")
        self.assertEqual((fields["city"], fields["country"]), ("Sonipat", "India"))
        self.assertEqual((fields["role"], fields["email"]), (ROLE, MAIL))
        self.assertEqual(fields["sources"][0], old["sources"][0])
        self.assertEqual(fields["sources"][fields["affiliationRef"] - 1][1], STAFF)
        self.assertEqual(changed[KEY]["proof"], [PERSONAL, STAFF])
        self.assertEqual(old, profile())
        self.assertFalse(simulate({KEY: dict(old, **fields)})[1])

    def test_rank_changes(self):
        common = dict(name=NAME, current="Ashoka University", email=MAIL, staffPage=STAFF,
                      home=ORG["ashoka.edu.in"]["home"], academicSite=PERSONAL)
        for key, field in (("mphil:synthetic", "role"), ("faculty:synthetic", "currentRole")):
            with self.subTest(key=key):
                old = dict(common, **{field: "Assistant Professor of Economics"})
                fields = simulate({key: old})[1][key]["fields"]
                self.assertEqual(fields[field], ROLE)
                self.assertNotIn("current", fields)
                self.assertNotIn("email", fields)
                self.assertNotIn("rank", fields)

    def test_email(self):
        for mail in (MAIL, "anaya@econ.ashoka.edu.in", "a.example@ashoka.edu.in"):
            self.assertTrue(professional(mail, "ashoka.edu.in", NAME))
        for mail in ("anaya@gmail.com", "anaya@ashoka.edu.in.bad.org", "chair@ashoka.edu.in",
                     "anaya.other@ashoka.edu.in", "other.example@ashoka.edu.in", "another.person@ashoka.edu.in", "a@ashoka.edu.in"):
            self.assertFalse(professional(mail, "ashoka.edu.in", NAME))
        self.assertFalse(row("personal", extra="<p>admin@ashoka.edu.in</p>")["mail"])

    def test_move_requires_contact_place_and_consistent_history(self):
        for changes in ({"mail": ""}, {"mail": "anaya@ashoka.edu.in"},
                        {"workplace": False}):
            items = evidence()
            items[1].update(changes)
            self.assertIsNone(edit(KEY, profile(), items, {"India"})[0])
        for changes in ({"office": "Room 11"}, {"email": "anaya@example.com"},
                        {"career": ["2022 to present"]}, {"history": [["From Jul 2023", "Example"]]}, {"role": "Endowed Chair"},
                        {"serving": True}, {"retired": True}):
            self.assertIsNone(edit(KEY, dict(profile(), **changes), evidence(), {"India"})[0])
        self.assertIsNone(edit(KEY, profile(), evidence(), {"Australia"})[0])

    def test_weak_or_conflicting_evidence(self):
        a, b = evidence()
        cases = [
            [a], [b], [{"kind": "cv", "status": "cv_match"}],
            [a, row("official", name="Anaya Other")],
            [row("personal", role="Professor"), b],
            [row("personal", extra="<p>I am a Professor at Alliance University.</p>"), b],
            [a, row("official", extra="<p>On leave</p>")],
            [a, row("official", extra="<p>Former faculty member</p>")],
            [a, b, {"kind": "official", "status": "domain_change"}],
            [dict(a, anchor=False), b],
            [dict(a, url="https://people.ashoka.edu.in/anaya/", permanent=True), b],
            [dict(a, url=PERSONAL + "new/"), b],
        ]
        for items in cases:
            with self.subTest(items=items):
                self.assertIsNone(pair(profile(), items)[1])
        self.assertIsNotNone(pair(profile(), [dict(a, url=PERSONAL + "new/", permanent=True), b])[1])

    def test_identity_and_excluded_content(self):
        page = Page(f"<h1>Economics</h1><p>{NAME}</p><footer><h2>{NAME}</h2></footer>")
        self.assertFalse(analyse(profile(), "official", STAFF, page, {"url": STAFF})["match"])
        for rank in ("Former Professor", "Visiting Professor", "Professor until 2019"):
            self.assertFalse(row("personal", role=rank)["org"])

    def test_link_safety(self):
        self.assertTrue(publishable(STAFF))
        for link in ("http://example.edu/staff", STAFF + "?key=123", STAFF + "#bio",
                     STAFF + "%6cogin", STAFF + "login", STAFF + "<script>", "https://127.0.0.1/",
                     "https://user@example.edu/x", "https://linkedin.com/in/example"):
            self.assertFalse(publishable(link), link)
        page = Page(f'<a href="{STAFF}">Institutional profile</a>'
                    '<a href="https://ashoka.edu.in.bad.org/page">Institutional profile</a>'
                    '<a href="https://127.0.0.1/private">Institutional profile</a>')
        self.assertEqual(source_links(page, PERSONAL, NAME, "personal"), {STAFF: "official"})

    def test_priority_does_not_waive_proof(self):
        from directory import EXTRA
        from unittest.mock import patch
        people={f'phd:synthetic{i}':profile() for i in range(LIMIT+1)}
        priority=list(people)[-1]
        with patch.dict(EXTRA,{'priority_review':[priority]}):
            self.assertIn(priority,simulate(people)[1])
            people[priority]['retired']=True
            self.assertNotIn(priority,simulate(people)[1])

    def test_batch_and_identity_guards(self):
        for flag in ("deceased", "memorial", "retired"):
            self.assertFalse(simulate({KEY: dict(profile(), **{flag: True})})[1])
        people = {f"phd:synthetic{i}": profile() for i in range(LIMIT + 1)}
        decisions, changed = simulate(people)
        self.assertEqual(len(changed),LIMIT)
        self.assertEqual(list(decisions.values()).count("verified but deferred to the next check"),1)
        keys = list(people)[:2]
        decisions, changed = simulate({k: deepcopy(people[k]) for k in keys},
                                      {"same-name": keys}, linked=False)
        self.assertFalse(changed)
        self.assertEqual(set(decisions.values()), {"cross-directory review"})


if __name__ == "__main__":
    unittest.main()
