"""Offline tests for bibliographies. All example names and titles are fictional."""
import unittest
from unittest.mock import patch

import university as du


ROOT = "https://duls.du.ac.in/duls/sites/default/files/"
BASE = ROOT + "2026/"
PDF = BASE + "Economics.pdf"
HEAD = "CHAPTER 19\nECONOMICS\nDoctoral Theses\n"
ENTRY = ("01.\nEXAMPLE(Anita)\nThe Development of\nRegional Trade.\n"
         "Supervisor: Prof. Anil Sample\nTh 28111\nAbstract\nSome text.")
SUPP = ("CHAPTER 56\nTHESES OF THE PREVIOUS CONVOCATION\n"
        "(A List of Theses Accepted for Awarded of\nthe Degree of Ph.D. in 102nd Annual Convocation- 2026)\n"
        "Doctoral Theses\nAFRICAN STUDIES\n" + ENTRY + "\fECONOMICS\n"
        + ENTRY.replace("01.", "25.").replace("EXAMPLE(Anita)", "ASHA H. S.")
        + "\nFINANCE & BUSINESS ECONOMICS\n" + ENTRY.replace("01.", "26."))
YEARS = {103: 2026, 102: 2026, 101: 2025}


class UniversityTests(unittest.TestCase):
    def test_mixed_chapter(self):
        text = (HEAD + ENTRY + "\fM.Phil Dissertations\n135. SAMPLE (Ravi)\n"
                "Finance and Development\nSupervisor : Dr. Anita Test")
        one, two = du._chapter(text, PDF, 103, YEARS)
        self.assertEqual(one, dict(name="Anita Example", thesis="The Development of Regional Trade",
            supervisor="Anil Sample", du_url=PDF + "#page=1", number=103, batch=2026, degree="phd"))
        self.assertEqual(two["degree"], "mphil")
        self.assertEqual(two["name"], "Ravi Sample")
        self.assertEqual(two["du_url"], PDF + "#page=2")

    def test_joint_and_inline(self):
        text = HEAD + ENTRY.replace("01.\n", "01. ").replace("Th 28111", "Th28111").replace(
            "Supervisor: Prof. Anil Sample", "Supervisors: Dr. Anil Sample and\nProf. Anita Test")
        self.assertEqual(du._chapter(text, PDF, 103, YEARS)[0]["supervisor"], "Anil Sample and Anita Test")

    def test_previous_ceremony_and_subject_boundary(self):
        row, = du._chapter(SUPP, PDF, 103, YEARS, True)
        self.assertEqual((row["name"], row["batch"], row["number"]), ("Asha H. S.", 2026, 102))
        for wrong in ("101st Annual Convocation- 2025", "102nd Annual Convocation- 2025", "previous year"):
            self.assertIsNone(du._chapter(SUPP.replace("102nd Annual Convocation- 2026", wrong),
                                          PDF, 103, YEARS, True))

    def test_no_vivas_or_ambiguous_evidence(self):
        for text in (HEAD.replace("ECONOMICS", "BUSINESS ECONOMICS") + ENTRY,
                     HEAD.replace("Doctoral Theses", "MPhil admissions") + ENTRY,
                     HEAD + ENTRY.replace("Th 28111", "Viva-voce scheduled"),
                     HEAD + ENTRY.replace("EXAMPLE(Anita)", "NAME@EXAMPLE.ORG"),
                     HEAD + ENTRY.replace("Prof. Anil Sample", "anonymous@example.com")):
            self.assertFalse(du._chapter(text, PDF, 103, YEARS))

    def test_navigation_and_redaction(self):
        landing = ('<a href="' + BASE + 'convo.htm">103rd Convocation 2026</a>'
                   '<a href="' + ROOT + 'Doc.Bib/index.htm">102nd Convocation 2026</a>'
                   '<a href="https://example.com/index.htm">104th Convocation 2027</a>')
        cover = '<a href="contents.htm"><img src="image.gif"></a>'
        contents = ('<a href="Finance and Business Economics.pdf">Finance and Business Economics</a>'
                    '<a href="Economics.pdf"></a><a href="Economics.pdf">Economics</a>'
                    '<a href="Previous year.pdf">Theses Awarded in the Previous Convocation</a>'
                    '<a href="https://example.com/Economics.pdf">Economics</a>')
        bodies = {du.LANDING: landing, BASE + "convo.htm": cover, BASE + "contents.htm": contents,
                  ROOT + "Doc.Bib/index.htm": cover, ROOT + "Doc.Bib/contents.htm":
                      '<a href="Economics.pdf">Economics</a>', PDF: HEAD + ENTRY,
                  BASE + "Previous%20year.pdf": SUPP, ROOT + "Doc.Bib/Economics.pdf":
                      HEAD + ENTRY.replace("EXAMPLE(Anita)", "STUDENT (Arun)")}
        def get(url):
            key = "pdf_text" if url.endswith(".pdf") else "html"
            return {"status": "ok", "url": url, key: bodies[url]}
        with patch("reader.fetch", side_effect=get):
            rows, notes = du.discover_du()
        self.assertEqual([r["number"] for r in rows], [103, 102, 102])
        self.assertNotIn("Example", str(notes))
        self.assertNotIn("https", str(notes))

    def test_failed_or_redirected_landing(self):
        for response in ({"status": "timeout"}, {"url": "https://example.org", "status": "ok",
                                                 "html": "<a>Person</a>"}):
            with patch("reader.fetch", return_value=response):
                rows, notes = du.discover_du()
            self.assertFalse(rows)
            self.assertTrue(notes)


if __name__ == "__main__":
    unittest.main()
