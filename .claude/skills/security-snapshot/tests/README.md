# Tests

Needs Python 3.10 or later and `boto3`, the same as the skill: the capture tests import
`posture_snapshot.py`, which imports it. Install it as `SKILL.md` describes. The
`python3` that ships with macOS is 3.9 and too old; with `uv`, this runs the suite
without installing anything:
`uv run --no-project --python 3.12 --with pytest --with boto3 pytest tests`. The dashboard's JavaScript tests (`tests/js/`) need
`node` and no packages; `test_dashboard_js.py` runs them, and skips them when node is absent.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests   # from the skill root
python3 tests/run_mutants.py .                                     # every mutant must be KILLED
```

To run the suite before every commit, from the skill directory:
`cp tests/pre-commit "$(git rev-parse --git-path hooks)/pre-commit" && chmod +x "$(git rev-parse --git-path hooks)/pre-commit"`.
The hook works whether the skill is its own repo or sits under `.claude/skills/` in a larger one; in a
larger repo it runs only for commits that touch the skill. It blocks a commit when any test fails.
Mutants stay manual (about a minute).

## Guards

Three tests catch failures that otherwise surface only in a live run or after publishing:

- `test_capture_main.py` and `test_github_capture_main.py` run each capture's `main()` end to
  end with `--save --raw`, on fixture data with AWS and `gh` stubbed.
- `test_static_names.py` fails on a name a script uses but never defines, including one taken
  from another script (`from movement import X`, `movement.X`).
- `test_no_real_identifiers.py` fails if any shipped file names the real org or AWS profile
  (from `config.local.json`), or an account, namespace or hyphenated repo name from any
  snapshot in the reports folder. Each source skips, with its reason, when absent, so on a
  fresh clone this test checks nothing.

## Fixtures

`fixtures/pair-a/<date>/` holds two snapshots of an invented estate, thirteen days
apart. Nothing in them was captured from a real system: `tests/make_fixtures.py`
makes up every date, count, package name, version and advisory id from a fixed
seed, and writes the same files every time.

```bash
python3 tests/make_fixtures.py             # rewrites tests/fixtures/pair-a
python3 tests/make_fixtures.py --out DIR   # writes the pair somewhere else
```

The generator needs the same Python 3.10+ and `boto3` as the tests, since it
imports the skill's scripts. Before writing, it deletes what the pair no longer
holds: a dated folder of another pair, or a stray file inside one of its own
folders. Nothing else in the output folder is touched.

`test_fixtures_synthetic.py` fails if a committed file differs from what the
generator writes, so a fixture cannot be edited by hand or swapped for real
data. It also runs the generator in a fresh interpreter with another hash seed,
so output that depends on set or dict order fails too, and it checks that the
pair holds the cases an invented estate would otherwise leave to chance: an
offender only Inspector sees and one only GitHub sees, an AMI with critical
findings, and packages with no medium findings. `test_fixtures_clean.py` checks that every identifier in them is an alias
(`svc-NN`, `ns-N`, generated layer digests and AMI ids) and fails on any
unclassified field. Advisory ids use the year 0000 (`CVE-0000-NNNNN`), which no
real CVE can have.

The generator invents the Inspector and GitHub data, then lets the skill's own
code (`correlation.py`, `build_dashboard.extract`, `aggregate_vuln`) work out
`correlation.json` and `snapshot.json` from it. So after a change to what those
write, run the generator again and commit the fixtures with the change.

The pair stands for snapshots saved by an older version of the skill: it has no
`layers`, `package_managers`, `package_breakdown`, `first_seen` or
`scan_coverage` block, and it keeps fields that later versions dropped. The
newer blocks are tested on small hand-made inputs in the other test files.
Per-alert GitHub detail is kept for two repos, the same two on both dates, and
code scanning for 50 alerts a date; the aggregates beside them stay whole.

### Masking your own snapshots

`scripts/fixture_mask.py` is for reproducing a problem on your own data. It
replaces the account, org, repository names, ECR namespaces, layer digests and
AMI ids with aliases. Package names, CVE ids, severities, dates and counts stay
real, so a masked copy still describes a real system: write it outside the
repo and do not commit it.

```bash
python3 scripts/fixture_mask.py --reports-dir <reports dir> --dates <d1> <d2> --out <dir outside the repo> --alert-repos 2 --code-scanning 50
```

It writes nothing if the leak check fails. A field added to any collector must
be classified in `FIELD_ROLES` before the masker will run — as an identifier
role, or as `PUBLIC`. `--alert-repos 2` keeps per-alert GitHub detail for the
two repos with most alerts on the newest date, the same two on every date;
`--code-scanning 50` keeps 50 code-scanning alerts per date.
