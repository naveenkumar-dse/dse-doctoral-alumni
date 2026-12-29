"""Exercise the actual directory format, in memory only."""
from pathlib import Path
import unittest

from directory import Directory, identity
from graduate_entry import add_graduate


EXAMPLE = dict(degree="phd", name="Anaya Example", supervisor="J.V. Meenakshi",
               thesis="Economic change in a synthetic example economy",
               batch=2025, dse_url="https://econdse.org/wp-content/uploads/example.pdf#page=2",
               du_url="https://duls.du.ac.in/Doc.Bib/Example%20Economics.pdf#page=1")


class GraduateEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = (Path(__file__).resolve().parents[2] / "index.html").read_text(encoding="utf-8")

    def setUp(self):
        self.directory = Directory(self.original)

    def add(self, **kwargs):
        return add_graduate(self.directory, dict(EXAMPLE, **kwargs))

    def test_registered_profile_and_filters(self):
        count = len(self.directory.sections["phd"][1])
        key, reason = self.add(name="  Dr. Anaya   Example ", supervisor="Prof. J.V. Meenakshi")
        self.assertEqual((key, reason), ("phd:grad-anaya-example", "added"))
        row = self.directory.people[key]
        self.assertEqual(self.directory.groups[identity(row)], [key])
        self.assertEqual(row["name"], "Anaya Example")
        self.assertEqual(row["slug"], "anaya-example")
        self.assertEqual(row["decade"], 2020)
        self.assertEqual(row["supervisor"], "J. V. Meenakshi")
        self.assertEqual(row["batch"], dict(year=2025, number=101, month="February", ref=2))
        self.assertNotIn("year", row)
        self.assertEqual(row["sources"][row["batch"]["ref"]-1][1], EXAMPLE["du_url"])
        self.assertEqual(row["sources"][row["thesisSource"]-1][1], EXAMPLE["dse_url"])
        stored = Directory(self.directory.render())
        self.assertEqual(stored.people[key], row)
        self.assertEqual(len(stored.sections["phd"][1]), count + 1)
        for group in ("faculty", "mphil"):
            self.assertEqual(stored.sections[group][1], self.directory.sections[group][1])
        self.assertIsNone(self.add()[0])

    def test_alias_and_dissertation_collisions(self):
        prior = next(p["thesis"] for p in self.directory.people.values()
                     if p.get("thesis") and len(p["thesis"]) > 50)
        for opts in (dict(name="Bina Aggarwal"), dict(name="Agarwal Bina"),
                     dict(name="V. N. Pandit"), dict(name="Lokendra Kumawat"),
                     dict(thesis=prior.upper() + "."), dict(thesis=prior + "s")):
            with self.subTest(opts=opts):
                self.assertIsNone(self.add(**opts)[0])
        self.assertEqual(self.directory.render(), self.original)

    def test_legacy_department_pdf_still_requires_https_du(self):
        root = "http://econdse.org/wp-content/uploads/"
        pdf = root + "Ph.D.-Viva-Notice%20(2).pdf"
        for bad in ("../example.pdf", "evil.html", "a%2fb.pdf", "x.pdf?download=1",
                    "x.pdf#page=2", "2025/x.pdf", "x.pdf.exe"):
            self.assertIsNone(self.add(dse_url=root + bad)[0])
        for bad in ("", None, pdf, "http://www.du.ac.in/example.pdf"):
            self.assertIsNone(self.add(dse_url=pdf, du_url=bad)[0])
        key, _ = self.add(dse_url=pdf)
        row = self.directory.people[key]
        self.assertEqual(row["sources"][row["degreeN"]-1][1], EXAMPLE["du_url"])

    def test_two_convocations(self):
        self.assertIsNone(self.add(batch=2026)[0])
        self.assertIsNone(self.add(batch=2026, number=101)[0])
        self.assertIsNone(self.add(batch=2026, number=103,
                                   du_url="https://www.du.ac.in/102nd-convocation.pdf")[0])
        key, _ = self.add(batch=2026, number=103)
        self.assertEqual(self.directory.people[key]["batch"]["month"], "November")

    def test_unknown_month_without_guessing(self):
        years = {p["batch"]["year"] for p in self.directory.people.values() if p.get("batch")}
        if 2005 in years:
            self.skipTest("The historical gap has been filled")
        key, _ = self.add(batch=2005, number=82)
        self.assertEqual(self.directory.people[key]["batch"], dict(number=82, year=2005, ref=2))

    def test_review_does_not_modify_any_section(self):
        size = len(self.directory.people)
        for opts in (dict(degree="mphil"), dict(degree="dphil"), dict(name=" "),
                     dict(name="Anaya\nExample"), dict(name="Anaya &#60;Example"),
                     dict(name="Anaya\u202eExample"), dict(thesis="<script>alert(1)</script>"),
                     dict(supervisor="Unlisted Mentor"), dict(supervisor="Ram Singh and Pami Dua"),
                     dict(batch="2025"), dict(batch=2200), dict(number=True), dict(role="Professor"),
                     dict(du_url="https://du.ac.in.evil.org/du.pdf"), dict(du_url=EXAMPLE["dse_url"]),
                     dict(dse_url="javascript:alert(1)"), dict(dse_url="https://econdse.org/%3Cscript%3E"),
                     dict(du_url="https://du.ac.in/notice.pdf#page=1%22onclick=bad")):
            with self.subTest(opts=opts):
                self.assertIsNone(self.add(**opts)[0])
        self.assertEqual(len(self.directory.people), size)
        self.assertEqual(self.directory.render(), self.original)


if __name__ == "__main__":
    unittest.main()
