from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from directory import Directory
from quality import ROOT, audit


class QualityTests(unittest.TestCase):
    def report(self, people):
        directory = SimpleNamespace(people=people)
        directory.linked = lambda keys: Directory.linked(directory, keys)
        with TemporaryDirectory() as tmp:
            total = audit(directory, Path(tmp))
            text = (Path(tmp) / "quality.csv").read_text()
        return total, text

    def test_private_fields_never_exported(self):
        count, text = self.report({
            "phd:a": dict(name="Synthetic Name", aliases="Example Student · A Name",
                          email="broken@secret", photo="portraits/not-an-image.tmp",
                          sources=[["source", "https://private.example", "example"]], degreeN=2),
            "mphil:b": dict(name="Example Student"),
            "mphil:c": dict(name="Unrelated Person", email="person@example.edu")})
        self.assertEqual(count, 2)
        for expected in ("possible duplicate", "malformed email", "invalid source reference",
                         "missing thesis", "missing supervisor", "missing convocation", "missing local portrait"):
            self.assertIn(expected, text)
        for private in ("Synthetic", "Example", "secret", "https://", "mphil:c"):
            self.assertNotIn(private, text)

    def test_verified_links_and_service(self):
        count, text = self.report({
            "phd:a": dict(name="Example Person", id="a", current=True, last="Ashoka University",
                          role="Lecturer", home="https://www.ashoka.edu.in/"),
            "faculty:b": dict(name="Example Person", alumnus="a", serving=True, rank="Professor",
                              home="https://dse.du.ac.in/", periods=[{"start": 2018, "end": 2015}])})
        self.assertEqual(count, 2)
        self.assertIn("linked institution mismatch", text)
        self.assertIn("linked role mismatch", text)
        self.assertIn("service years reversed", text)
        self.assertIn("DSE service conflict", text)
        self.assertNotIn("possible duplicate", text)

    def test_existing_directory_is_unchanged(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        data = Directory(html)
        with TemporaryDirectory() as tmp:
            total = audit(data, Path(tmp))
            self.assertTrue(0 <= total <= len(data.people))
            self.assertTrue((Path(tmp) / "quality.csv").exists())
        self.assertEqual(data.render(), html)


if __name__ == "__main__":
    unittest.main()
