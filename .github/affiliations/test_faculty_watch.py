import unittest
from copy import deepcopy
from types import SimpleNamespace

from faculty_watch import inspect_roster, compare_university, DU_ECONOMICS


def entry(name, rank):
    return f"<h2>{name}</h2><p>{rank}</p><p>Ph.D. (Sample University)</p><p>Field(s): Economics</p>"


ROSTER = (entry("Example, Ajay", "Professor (Head of Department)") +
          entry("Sample,Anita Rani", "Associate Professor"))


class RosterTests(unittest.TestCase):
    def setUp(self):
        self.directory = SimpleNamespace(people={
            "faculty:a": dict(name="Ajay Example", serving=True, rank="Professor"),
            "faculty:b": dict(name="Anita Rani Sample", serving=True, rank="Assistant Professor"),
            "faculty:c": dict(name="Example Person", serving=True, rank="Professor", alias="E. Person"),
            "faculty:d": dict(name="Former Teacher", rank="Professor"),
            "phd:a": dict(name="Ajay Example", serving=True)})

    def test_safe_diagnostics(self):
        before = deepcopy(self.directory.people)
        html = ROSTER + entry("Unpublished, Candidate", "Professor") + "<p>secret@example.org</p>"
        report = inspect_roster(self.directory, html)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["regular"], 3)
        self.assertEqual(report["unmatched"], 1)
        self.assertEqual(report["name_matches"], ["faculty:a", "faculty:b"])
        self.assertEqual(report["role_matches"], ["faculty:a"])
        self.assertEqual(report["role_disagreements"], ["faculty:b"])
        self.assertEqual(report["possible_absences"], ["faculty:c"])
        for word in ("Unpublished", "Candidate", "secret", "Example"):
            self.assertNotIn(word, str(report))
        self.assertEqual(before, self.directory.people)

    def test_administrative_titles_preserve_the_academic_rank(self):
        self.directory.people["faculty:a"]["rank"]="Senior Professor"
        self.directory.people["faculty:b"]["rank"]="Senior Professor"
        html=(entry("Example, Ajay", "Senior Professor (Former Director, Delhi School of Economics)")
              +entry("Sample, Anita Rani", "Professor (Director, Delhi School of Economics)")
              +entry("Example Person", "Professor (Head of Department)")
              +entry("Example Person", "Professor"))
        report=inspect_roster(self.directory,html)
        self.assertEqual(report["regular"],3)
        self.assertEqual(report["role_matches"],["faculty:a","faculty:c"])
        self.assertEqual(report["role_disagreements"],["faculty:b"])
        self.assertFalse(report["possible_absences"])

    def test_unrecognised_and_temporary_titles_are_not_accepted(self):
        for label in ("Former Professor", "Professor (Visiting Director, Delhi School of Economics)",
                      "Professor (Director, another institution)", "Professor (Honorary)"):
            report=inspect_roster(self.directory,ROSTER + entry("Example Person",label))
            self.assertEqual(report["possible_absences"],["faculty:c"])

    def test_alias_and_temporary_roles(self):
        html = (ROSTER + entry("Person, E.", "Professor") + entry("Other, A", "Visiting Professor")
                + entry("Someone, B", "Assistant Professor (Ad hoc)")
                + "<h2>Guest Faculty</h2>" + entry("Another, C", "Professor"))
        report = inspect_roster(self.directory, html)
        self.assertEqual(report["role_matches"], ["faculty:a", "faculty:c"])
        self.assertEqual(report["unmatched"], 0)
        self.assertFalse(report["possible_absences"])

    def test_short_central_list_never_implies_departure(self):
        html = '<h1>Department of Economics</h1>' + entry('Mr. Ajay Example', 'Designation > Professor')
        result = inspect_roster(self.directory, html, university=True)
        self.assertEqual(result['role_matches'], ['faculty:a'])
        self.assertFalse(result['possible_absences'])

    def test_central_university_comparison_is_advisory(self):
        before = deepcopy(self.directory.people)
        dep = inspect_roster(self.directory, ROSTER)
        html = ('<h1>Department of Economics</h1>' +
                entry('Prof. Ajay Example', 'Designation > Professor (HOD)') +
                entry('Dr. Anita Rani Sample', 'Designation > Assistant Professor') +
                entry('Prof. Example Person', 'Designation > Professor'))
        def read(url):
            self.assertEqual(url,DU_ECONOMICS)
            return dict(status='ok',url=url,html=html)
        result = compare_university(self.directory,dep,read)
        self.assertEqual(result['directory_roles_supported_by_du'], ['faculty:b','faculty:c'])
        self.assertFalse(result['department_flags_unresolved'])
        self.assertEqual(before,self.directory.people)
        self.assertEqual(dep['possible_absences'],['faculty:c'])
        for invalid in (dict(status='robots'),dict(status='ok',url=DU_ECONOMICS+'other',html=html),
                        dict(status='ok',url=DU_ECONOMICS,html=html.replace('Economics','History'))):
            result = compare_university(self.directory,dep,lambda url:invalid)
            self.assertEqual(result['status'],'unavailable')
            self.assertEqual(result['department_flags_unresolved'],['faculty:b','faculty:c'])

    def test_incomplete_or_conflicting_roster(self):
        for html in (None, "", "<h2>Unavailable</h2>", entry("Example, Ajay", "Professor"),
                     ROSTER + entry("Example, Ajay", "Assistant Professor"),
                     ROSTER + "<p>***</p><p>Professor</p>"):
            report = inspect_roster(self.directory, html)
            self.assertEqual(report["status"], "unavailable")
            self.assertFalse(report["possible_absences"])
            self.assertFalse(report["role_disagreements"])


if __name__ == "__main__":
    unittest.main()
