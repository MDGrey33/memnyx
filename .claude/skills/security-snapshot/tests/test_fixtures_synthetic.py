"""The committed fixtures are the generator's output and nothing else.

tests/make_fixtures.py invents every value from a fixed seed. If the files under
tests/fixtures match what it writes, byte for byte, none of them can be a capture
of a real system. A fixture edited by hand, or replaced with real data, fails here.
"""
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_fixtures as mf  # noqa: E402

FIXTURES = HERE / "fixtures"
ADVISORY_ID = re.compile(r"\b(?:CVE|GHSA)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
SYNTHETIC_ID = re.compile(r"CVE-0000-\d{5}")
CALENDAR_DATE = re.compile(r"(?<!\d)(20\d\d)-\d\d-\d\d(?!\d)")


class TestFixturesAreGenerated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = mf.build()

    def test_committed_files_are_exactly_what_the_generator_writes(self):
        expected = {f"{mf.OUT.name}/{date}/{name}": mf.render(data)
                    for date, files in self.built.items() for name, data in files.items()}
        committed = {str(p.relative_to(FIXTURES)): p.read_text() for p in sorted(FIXTURES.rglob("*")) if p.is_file()}
        self.assertEqual(sorted(committed), sorted(expected))  # no extra file, none missing
        for rel in expected:
            self.assertEqual(committed[rel], expected[rel], f"{rel} differs: run tests/make_fixtures.py")

    def test_the_generator_gives_the_same_files_every_time(self):
        again = mf.build()
        for date, files in self.built.items():
            for name, data in files.items():
                self.assertEqual(mf.render(again[date][name]), mf.render(data), f"{date}/{name}")

    def test_every_advisory_id_is_one_no_real_advisory_can_have(self):
        seen = 0
        for p in sorted(FIXTURES.rglob("*.json")):
            ids = set(ADVISORY_ID.findall(p.read_text()))
            seen += len(ids)
            self.assertEqual(sorted(i for i in ids if not SYNTHETIC_ID.fullmatch(i)), [], p.name)
        self.assertGreater(seen, 1000)  # the check saw ids to judge

    def test_every_date_in_the_files_is_in_the_invented_range(self):
        first, last = mf.OLDEST_ALERT.year, mf.CAPTURED[mf.CURR].year
        seen = 0
        for p in sorted(FIXTURES.rglob("*.json")):
            years = [int(y) for y in CALENDAR_DATE.findall(p.read_text())]
            seen += len(years)
            self.assertTrue(all(first <= y <= last for y in years), p.name)
        self.assertEqual(sorted(d.name for d in (FIXTURES / mf.OUT.name).iterdir()), [mf.PREV, mf.CURR])
        self.assertGreater(seen, 500)


if __name__ == "__main__":
    unittest.main()
