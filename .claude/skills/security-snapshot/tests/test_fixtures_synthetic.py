"""The committed fixtures are the generator's output and nothing else.

tests/make_fixtures.py invents every value from a fixed seed. If the files under
tests/fixtures match what it writes, byte for byte, none of them can be a capture
of a real system. A fixture edited by hand, or replaced with real data, fails here.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_fixtures as mf  # noqa: E402

FIXTURES = HERE / "fixtures"
ADVISORY_ID = re.compile(r"\b(?:CVE|GHSA)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
SYNTHETIC_ID = re.compile(r"CVE-0000-\d{5}")
CALENDAR_DATE = re.compile(r"(?<!\d)(20\d\d)-\d\d-\d\d(?!\d)")
# A compact date (20300121), as folder names and file names carry them. Letters
# count as a boundary too, so eight digits inside a hex digest are not read as one.
COMPACT_DATE = re.compile(r"(?<![0-9A-Za-z])20\d{6}(?![0-9A-Za-z])")


def fixture_files():
    return sorted(FIXTURES.rglob("*.json"))


def load(date, name):
    return json.loads((FIXTURES / mf.OUT.name / date / name).read_text())


class TestFixturesAreGenerated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = mf.build()

    def test_committed_files_are_exactly_what_the_generator_writes(self):
        expected = {f"{mf.OUT.name}/{date}/{name}": mf.render(data)
                    for date, files in self.built.items() for name, data in files.items()}
        committed = {str(p.relative_to(FIXTURES)): p.read_text() for p in fixture_files()}
        self.assertEqual(sorted(committed), sorted(expected))  # no extra file, none missing
        for rel in expected:
            self.assertEqual(committed[rel], expected[rel], f"{rel} differs: run tests/make_fixtures.py")

    def test_the_generator_gives_the_same_files_every_time(self):
        # A fresh interpreter with another hash seed: iterating a set or a dict of
        # strings in hash order would give different files here, and not in-process.
        seed = "1" if os.environ.get("PYTHONHASHSEED") != "1" else "2"
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, str(HERE / "make_fixtures.py"), "--out", tmp], check=True,
                           capture_output=True, env={**os.environ, "PYTHONHASHSEED": seed})
            for date, files in self.built.items():
                for name in files:
                    self.assertEqual((Path(tmp) / date / name).read_text(),
                                     (FIXTURES / mf.OUT.name / date / name).read_text(), f"{date}/{name}")

    def test_every_advisory_id_is_one_no_real_advisory_can_have(self):
        seen = 0
        for p in fixture_files():
            ids = set(ADVISORY_ID.findall(p.read_text()))
            seen += len(ids)
            self.assertEqual(sorted(i for i in ids if not SYNTHETIC_ID.fullmatch(i)), [], p.name)
        self.assertGreater(seen, 1000)  # the check saw ids to judge

    def test_every_date_in_the_files_is_in_the_invented_range(self):
        first, last = mf.OLDEST_ALERT.year, mf.CAPTURED[mf.CURR].year
        seen = 0
        compact = 0
        for p in fixture_files():
            text = str(p.relative_to(FIXTURES)) + "\n" + p.read_text()
            years = [int(y) for y in CALENDAR_DATE.findall(text)]
            seen += len(years)
            self.assertTrue(all(first <= y <= last for y in years), p.name)
            for m in COMPACT_DATE.findall(text):
                try:
                    year = datetime.strptime(m, "%Y%m%d").year
                except ValueError:
                    continue  # eight digits that are no calendar date: a count, not a date
                compact += 1
                self.assertTrue(first <= year <= last, f"{p.name}: {m}")
        self.assertEqual(sorted(d.name for d in (FIXTURES / mf.OUT.name).iterdir() if d.is_dir()), [mf.PREV, mf.CURR])
        self.assertGreater(seen, 500)
        self.assertGreaterEqual(compact, 8)  # at least each file's folder name was judged

    def test_the_compact_date_pattern_reads_dates_and_not_digests(self):
        self.assertEqual(COMPACT_DATE.findall("pair-a/20300121/raw.json"), ["20300121"])
        self.assertEqual(COMPACT_DATE.findall("sha256:ab20300121cd 920300121"), [])


class TestFixturesCoverEveryCase(unittest.TestCase):
    """Cases the dashboard and the movement code treat on their own, which the old
    pair held and an invented estate does not hold unless it is made to."""

    def offenders(self, date):
        return {"correlation.json": load(date, "correlation.json")["correlation"]["offender_convergence"],
                "snapshot.json": load(date, "snapshot.json")["correlation"]["convergence"]}

    def test_an_offender_seen_by_inspector_alone_on_both_dates(self):
        for date in (mf.PREV, mf.CURR):
            for name, rows in self.offenders(date).items():
                hit = [r for r in rows if r["gh_crit"] == 0 and r["gh_high"] == 0 and r["insp_crit"] + r["insp_high"] > 0]
                self.assertTrue(hit, f"{date}/{name}: no offender with Inspector findings and no Dependabot ones")
                self.assertIn("Inspector", hit[0]["signals"])
                self.assertNotIn("Dependabot", hit[0]["signals"])

    def test_an_offender_seen_by_github_alone_on_the_later_date(self):
        for name, rows in self.offenders(mf.CURR).items():
            hit = [r for r in rows if r["insp_crit"] == 0 and r["insp_high"] == 0 and r["insp_images"] == 0]
            self.assertTrue(hit, f"{mf.CURR}/{name}: no offender without images")
            self.assertNotIn("Inspector", hit[0]["signals"])

    def test_an_ami_with_critical_findings(self):
        for date in (mf.PREV, mf.CURR):
            amis = load(date, "raw.json")["amis"]
            self.assertTrue([a for a in amis if a["amiAggregation"]["severityCounts"]["critical"] > 0], date)
            self.assertTrue([a for a in amis if a["amiAggregation"]["severityCounts"]["critical"] == 0], date)

    def test_packages_with_critical_or_high_and_no_medium(self):
        for date in (mf.PREV, mf.CURR):
            sc = [p["packageAggregation"]["severityCounts"] for p in load(date, "raw.json")["packages"]]
            self.assertGreater(sum(1 for s in sc if s["medium"] == 0 and s["critical"] + s["high"] > 0), 20, date)


if __name__ == "__main__":
    unittest.main()
