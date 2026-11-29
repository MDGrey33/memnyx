"""Write the synthetic snapshot pair in tests/fixtures/pair-a. Every value is invented.

No file here was captured from a real system. The dates, counts, package names,
versions and advisory ids all come from the fixed seed below, so anyone can run
this and get the committed files back, byte for byte
(test_fixtures_synthetic.py checks that):

    python3 tests/make_fixtures.py            # rewrite tests/fixtures/pair-a
    python3 tests/make_fixtures.py --out DIR  # write somewhere else

It needs Python 3.10+ and boto3, as the skill's scripts it imports do. Before
writing, it deletes dated folders and files in the output folder that this run
does not produce, so a renamed date or a dropped file cannot linger.

How the four files of a date are made:

1. An invented estate: ECR repositories, Inspector packages, base layers, AMIs,
   advisory titles, and every Dependabot, code-scanning and secret-scanning
   alert of an invented GitHub org. The second date is the first one moved on:
   images added and removed, findings up and down, repos, packages and layers
   that exist on one date only. A few cases are then put in on purpose, since
   chance may leave them out: an offender only Inspector sees and one only
   GitHub sees (add_single_source_offenders), an AMI with critical findings,
   and packages with critical or high findings and no medium ones.
2. correlation.json and snapshot.json are then worked out by the skill's own
   code (correlation.py, build_dashboard.extract, aggregate_vuln), from the
   whole estate, exactly as a run would.
3. The files are written as an OLDER version of the skill wrote them, because
   that is the case the pair stands for: no layers, package_managers,
   package_breakdown, first_seen or scan_coverage block, and the fields that
   later versions dropped are still there (see `as_an_older_version_wrote_it`).
4. Per-alert GitHub detail is cut to two repos and code scanning to 50 rows,
   with fixture_mask's own trim functions, to keep the files small. The
   aggregates stay whole, so they count more than the rows beside them.

Names follow fixture_mask's alias grammar (svc-NN, ns-N, generated layer digests
and AMI ids), which test_fixtures_clean.py checks. Advisory ids use the year
0000 (CVE-0000-NNNNN). CVE numbering starts in 1999, so none can match a real one.

If you change what correlation.py, extract() or aggregate_vuln() write, run this
again and commit the fixtures with the change.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest.mock as mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import correlation as corr  # noqa: E402
import fixture_mask as fm  # noqa: E402
# The collectors read config on import; the tests stub it the same way.
with mock.patch("config_util.load_config", return_value={"aws_profile": "p", "aws_region": "r", "github_org": "example-org"}):
    import build_dashboard as bd  # noqa: E402
    import github_security_snapshot as gs  # noqa: E402

SEED = 740231
PREV, CURR = "20300108", "20300121"
CAPTURED = {PREV: datetime(2030, 1, 8, 9, 14, tzinfo=timezone.utc),
            CURR: datetime(2030, 1, 21, 14, 37, tzinfo=timezone.utc)}
OLDEST_ALERT = datetime(2027, 3, 1, tzinfo=timezone.utc)
OUT = HERE / "fixtures" / "pair-a"
DETAIL_REPOS, CODE_SCANNING_ROWS = 2, 50
KERNEL = ("linux", "linux-libc-dev")  # movement.KERNEL_PACKAGES: the one group the code knows by name


class Rng:
    """Only random.Random.random() is used: Python keeps that sequence the same
    across versions for a given seed, which it does not promise for the helpers."""

    def __init__(self, seed):
        self._r = random.Random(seed)

    def u(self):
        return self._r.random()

    def between(self, lo, hi):
        return lo + self.u() * (hi - lo)

    def int(self, lo, hi):
        return lo + int(self.u() * (hi - lo + 1))

    def chance(self, p):
        return self.u() < p

    def pick(self, seq):
        return seq[int(self.u() * len(seq))]

    def take(self, seq, k):
        pool, out = list(seq), []
        for _ in range(min(k, len(pool))):
            out.append(pool.pop(int(self.u() * len(pool))))
        return out

    def weighted_take(self, items, weight, k):
        """k distinct items, heavier ones more likely (Efraimidis-Spirakis keys)."""
        keyed = sorted(((self.u() ** (1.0 / weight(x)), i) for i, x in enumerate(items)), reverse=True)
        return [items[i] for _, i in keyed[:k]]


# ── names ─────────────────────────────────────────────────────────────────────

SYLLABLES = ("zor", "vex", "nim", "bru", "kel", "tav", "qua", "rin", "dop", "syx", "mur", "lox", "fen", "dri", "gav",
             "pho", "tul", "wex", "yor", "bli", "cra", "hux", "jin", "oba", "ple", "ske", "tri", "umo", "vad", "zyn")


def _words(rng, n):
    seen, out = set(), []
    while len(out) < n:
        w = "".join(rng.pick(SYLLABLES) for _ in range(3))
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def package_names(rng):
    """Invented package names in the shapes real ones take."""
    w = iter(_words(rng, 900))
    nxt = lambda: next(w)  # noqa: E731
    npm = []
    for i in range(200):
        shape = i % 10
        npm.append(f"@{nxt()}/{nxt()}" if shape in (0, 5) else f"{nxt()}-{nxt()}" if shape in (1, 6)
                   else f"{nxt()}.js" if shape == 2 else nxt())
    os_like = []
    for i in range(250):
        shape = i % 9
        os_like.append(f"lib{nxt()}{rng.int(1, 9)}" if shape in (0, 4) else f"{nxt()}-dev" if shape == 1
                       else f"{nxt()}{rng.int(1, 4)}.{rng.int(0, 9)}" if shape == 2
                       else f"{nxt()}.example/{nxt()}" if shape == 3 and i < 60
                       else nxt().capitalize() if shape == 5 and i < 70 else nxt())
    os_like[7] = f"lib{nxt()}++"
    return npm, os_like


def version(rng):
    return f"{rng.int(0, 14)}.{rng.int(0, 30)}.{rng.int(0, 40)}"


def stamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(rng, start, end):
    return start + timedelta(seconds=int(rng.between(0, (end - start).total_seconds() - 1)))


# ── Inspector side ────────────────────────────────────────────────────────────

def counts(c, h, m, other=0):
    return {"critical": c, "high": h, "medium": m, "all": c + h + m + other}


def split_ch(rng, ch, crit_share):
    c = min(int(round(ch * crit_share)), max(ch - 1, 0))
    return c, ch - c


def make_repos(rng, names):
    """{date: {ecr name: {images, c, h, m, other}}}. Three repos are new on the
    second date (two in a second namespace) and one is gone."""
    prev = {}
    for i, n in enumerate(names[:47]):
        images = rng.pick((1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 5, 5, 6, 6, 8, 9, 11, 12))
        u = rng.u()
        rate = rng.between(240, 880) if u < 0.45 else rng.between(55, 240) if u < 0.8 else rng.between(1, 38)
        ch = max(int(round(images * rate)), 1)
        c, h = split_ch(rng, ch, 0.0 if rate < 12 else rng.between(0.07, 0.21))
        m = int(round(ch * rng.between(0.5, 0.85))) + rng.int(1, 9)
        prev[f"ns-1/{n}"] = {"images": images, "c": c, "h": h, "m": m, "other": int(round(m * rng.between(0.3, 0.6))) + 1}
    curr = {}
    for k, r in prev.items():
        if k == f"ns-1/{names[46]}":
            continue  # decommissioned between the two dates
        u = rng.u()
        images = r["images"] if u < 0.62 else r["images"] + rng.int(1, 3) if u < 0.86 else max(r["images"] - rng.int(1, 2), 1)
        u = rng.u()
        f = rng.between(1.07, 1.31) if u < 0.87 else rng.between(0.78, 0.96) if u < 0.96 else 1.0
        f *= images / r["images"]
        c, h = max(int(round(r["c"] * f)), 0), max(int(round(r["h"] * f)), 1)
        m = max(int(round(r["m"] * f)), 1)
        curr[k] = {"images": images, "c": c, "h": h, "m": m, "other": int(round(r["other"] * f)) + 1}
    for ns, n, images, rate in (("ns-1", names[47], 7, 410.0), ("ns-2", names[48], 2, 96.0), ("ns-2", names[49], 1, 17.0)):
        ch = int(round(images * rate))
        c, h = split_ch(rng, ch, 0.13)
        m = int(round(ch * 0.7)) + 3
        curr[f"{ns}/{n}"] = {"images": images, "c": c, "h": h, "m": m, "other": int(round(m * 0.4)) + 1}
    return {PREV: prev, CURR: curr}


def repo_rows(repos):
    rows = [{"repositoryAggregation": {"accountId": fm.FAKE_ACCOUNT, "repository": k, "affectedImages": r["images"],
                                       "severityCounts": counts(r["c"], r["h"], r["m"], r["other"])}}
            for k, r in repos.items()]
    return sorted(rows, key=lambda x: (-x["repositoryAggregation"]["severityCounts"]["all"],
                                       x["repositoryAggregation"]["repository"]))


def make_packages(rng, repos, npm_prev, npm_new, os_like):
    """{date: {package: {c, h, m, other}}}. The kernel packages carry about half of
    critical + high, as they do wherever images ship build headers."""
    target = int(sum(r["c"] + r["h"] for r in repos[PREV].values()) * 1.07)
    names = list(npm_prev) + os_like[:210]
    order = rng.take(names, len(names))
    prev = {}
    kc, kh = split_ch(rng, int(target * 0.30), 0.09)
    prev[KERNEL[0]] = {"c": kc, "h": kh, "m": int(kh * 0.62), "other": int(kh * 0.2)}
    kc, kh = split_ch(rng, int(target * 0.22), 0.08)
    prev[KERNEL[1]] = {"c": kc, "h": kh, "m": int(kh * 0.6), "other": 0}
    scored = [n for n in order if not rng.chance(0.3)]
    weights = [1.0 / (i + 3) ** 1.15 for i in range(len(scored))]
    scale = target * 0.48 / sum(weights)
    for j, (n, w) in enumerate(zip(scored, weights)):
        ch = max(int(round(w * scale * rng.between(0.8, 1.2))), 1)
        c, h = split_ch(rng, ch, 0.0 if rng.chance(0.4) else rng.between(0.05, 0.35))
        m = int(round(ch * rng.between(0.2, 0.9)))
        # One scored package in three has no medium finding at all, as many do.
        prev[n] = {"c": c, "h": h, "m": 0 if j % 3 == 2 else m,
                   "other": rng.int(1, 40) if rng.chance(0.26) else 0}
    for n in order:
        if n not in prev:  # medium findings only
            prev[n] = {"c": 0, "h": 0, "m": rng.int(1, 90), "other": rng.int(1, 12) if rng.chance(0.26) else 0}
    grow = sum(r["c"] + r["h"] for r in repos[CURR].values()) / sum(r["c"] + r["h"] for r in repos[PREV].values())
    curr = {}
    gone = [n for n in os_like[150:210] if prev[n]["c"] + prev[n]["h"] > 0][:2]
    for n, p in prev.items():
        if n in gone:
            continue
        u = rng.u()
        f = grow * rng.between(0.97, 1.05) if n in KERNEL else (
            rng.between(1.08, 1.7) if u < 0.36 else rng.between(0.55, 0.95) if u < 0.45 else 1.0)
        bump = 1 if 1.0 < f and n not in KERNEL else 0
        curr[n] = {"c": int(round(p["c"] * f)), "h": int(round(p["h"] * f)) + (bump if p["h"] else 0),
                   "m": int(round(p["m"] * f)) + bump if p["m"] else 0, "other": p["other"]}
    for i, n in enumerate(list(npm_new) + os_like[210:234]):
        ch = (1900, 760)[i] if i < 2 else 0 if rng.chance(0.3) else rng.int(1, 60)
        c, h = split_ch(rng, ch, 0.1)
        curr[n] = {"c": c, "h": h, "m": rng.int(1, 50) + ch // 3, "other": 0}
    return {PREV: prev, CURR: curr}


def package_rows(packages):
    rows = [{"packageAggregation": {"accountId": fm.FAKE_ACCOUNT, "packageName": n,
                                    "severityCounts": counts(p["c"], p["h"], p["m"], p["other"])}}
            for n, p in packages.items()]
    return sorted(rows, key=lambda x: (-x["packageAggregation"]["severityCounts"]["all"],
                                       x["packageAggregation"]["packageName"]))


def make_layers(rng, repos):
    """{date: [layer rows]}, twenty a date as the capture keeps. Layers shared by many
    repos are base images. A digest on both dates with the same image count is a
    held layer; a repo that was rebuilt carries a new digest on the second date."""
    digest = lambda i: f"sha256:{fm._fake_hex(f'layer-{i}', 64)}"  # noqa: E731
    both = sorted(set(repos[PREV]) & set(repos[CURR]), key=lambda k: -(repos[PREV][k]["c"] + repos[PREV][k]["h"]))
    steady = [k for k in both if repos[PREV][k]["images"] == repos[CURR][k]["images"]]
    moved = [k for k in both if repos[PREV][k]["images"] != repos[CURR][k]["images"]]
    kept = steady[:8] + moved[:3]                      # same digest on both dates
    rebuilt = [k for k in both if k not in kept][:6]   # one digest a date
    late = [k for k in both if k not in kept and k not in rebuilt][0]
    out = {PREV: [], CURR: []}

    def own(date, k, i, share):
        r = repos[date][k]
        return {"layer": digest(i), "images": r["images"], "repos": 1, "repo_list": [k],
                "c": int(r["c"] * share), "h": int(r["h"] * share), "m": int(r["m"] * share)}

    def shared(date, i, members, share):
        members = [k for k in members if k in repos[date]]
        tot = lambda f: int(sum(repos[date][k][f] for k in members) * share)  # noqa: E731
        return {"layer": digest(i), "images": sum(repos[date][k]["images"] for k in members), "repos": len(members),
                "repo_list": sorted(members), "c": tot("c"), "h": tot("h"), "m": tot("m")}

    names = sorted(repos[PREV])
    base_a, base_b = names[0:22], [k for k in names[20:42] if k in repos[CURR]]
    new_ns1 = [k for k in repos[CURR] if k not in repos[PREV] and k.startswith("ns-1/")]
    out[PREV].append(shared(PREV, 1, base_a, 0.17))
    out[CURR].append(shared(CURR, 1, base_a + new_ns1, 0.19))
    b = shared(PREV, 2, base_b, 0.11)
    out[PREV].append(b)
    # Held base image: the same images on both dates, more findings against them.
    out[CURR].append({**b, "c": int(b["c"] * 1.12), "h": int(b["h"] * 1.09), "m": int(b["m"] * 1.1)})
    out[PREV].append(shared(PREV, 3, names[42:44], 0.2))  # a small base image retired by the second date
    for j, k in enumerate(kept):
        i = 4 + j
        p = own(PREV, k, i, 0.55)
        out[PREV].append(p)
        # One held layer falls and one does not move, so the held-layer control sees every direction.
        c = {**p, "c": int(p["c"] * 0.9), "h": int(p["h"] * 0.93)} if j == 2 else dict(p) if j == 5 else own(CURR, k, i, 0.58)
        out[CURR].append({**c, "images": repos[CURR][k]["images"]})
    for j, k in enumerate(rebuilt):
        out[PREV].append(own(PREV, k, 15 + j, 0.5))
        out[CURR].append(own(CURR, k, 21 + j, 0.52))
    out[CURR].append(own(CURR, late, 27, 0.6))
    for rows in out.values():
        rows.sort(key=lambda l: (-(l["c"] + l["h"]), l["layer"]))
        assert len(rows) == 20
    return out


def make_amis(rng):
    ami = lambda i: f"ami-{fm._fake_hex(f'ami-{i}', 17)}"  # noqa: E731
    row = lambda i, inst, c, h, m, other: {"amiAggregation": {  # noqa: E731
        "accountId": fm.FAKE_ACCOUNT, "ami": ami(i), "affectedInstances": inst, "severityCounts": counts(c, h, m, other)}}
    # The busiest AMI has critical findings on both dates; the others have none.
    return {PREV: [row(1, 19, 6, 57, 31, 160), row(2, 14, 0, 0, 28, 9), row(3, 3, 0, 0, 6, 0), row(4, 1, 0, 0, 0, 3)],
            CURR: [row(1, 23, 3, 69, 37, 201), row(2, 14, 0, 0, 31, 11), row(5, 2, 0, 0, 0, 4)]}


# Titles whose advisory id Dependabot reports too. The last is on the first date
# only: one fewer advisory seen by both sources on the second.
SEEN_BY_BOTH = (2, 6, 13, 15, 20, 24, 29, 33, 41)


def make_titles(rng, packages, shared_pkgs):
    """{date: [title rows]} and the advisory ids that Dependabot also reports.

    64 advisory titles: 36 on both dates, 14 on each date only. A title counts
    critical or high, never both, as Inspector reports a single severity for one."""
    os_named = [n for n in packages[PREV] if n not in KERNEL and "@" not in n and ".js" not in n][:9]
    pool, overlap = [], []
    for i in range(64):
        cve = f"CVE-0000-{10007 + i * 13}"
        in_both = i in SEEN_BY_BOTH
        pkg = shared_pkgs[len(overlap) % len(shared_pkgs)] if in_both else rng.pick(os_named)
        if in_both:
            overlap.append((cve, pkg))
        elif rng.chance(0.3 if i >= 36 else 0.12):
            pkg = f"{pkg}, {rng.pick([n for n in os_named if n != pkg])}"
        pool.append({"title": f"{cve} - {pkg}", "n": rng.int(118, 236), "critical": i % 9 == 4 or i in (52, 57, 61)})
    out = {}
    for date, picked, f in ((PREV, pool[:50], 1.0), (CURR, pool[:36] + pool[50:], 1.06)):
        rows = [{"title": t["title"], "c": int(t["n"] * f) if t["critical"] else 0,
                 "h": 0 if t["critical"] else int(t["n"] * f), "m": 0} for t in picked]
        out[date] = sorted(rows, key=lambda r: (-(r["c"] + r["h"]), r["title"]))
    return out, overlap


def make_raw(rng, date, repos, packages, layers, amis, titles):
    r = repos[date]
    extra = {PREV: (37, 412, 268, 904), CURR: (9, 96, 133, 517)}[date]  # EC2 and Lambda findings: c, h, m, other
    ch_non_kernel = sum(p["c"] + p["h"] for n, p in packages[date].items() if n not in KERNEL)
    c, h, m = (sum(x[k] for x in r.values()) + e for k, e in zip("chm", extra))
    return {
        "account": fm.FAKE_ACCOUNT, "region": fm.FAKE_REGION,
        "generated_at": CAPTURED[date].strftime("%Y-%m-%d %H:%M UTC"),
        "account_totals": counts(c, h, m, sum(x["other"] for x in r.values()) + extra[3]),
        "coverage": {"AWS_ECR_CONTAINER_IMAGE": sum(x["images"] for x in r.values()) + {PREV: 3, CURR: 2}[date],
                     "AWS_EC2_INSTANCE": {PREV: 41, CURR: 44}[date], "AWS_LAMBDA_FUNCTION": 39},
        "repositories": repo_rows(r), "packages": package_rows(packages[date]),
        "base_layers": layers[date], "amis": amis[date],
        "title_stats": {"unique_count": {PREV: 6412, CURR: 7893}[date],
                        "pkg_count": len(packages[date]) + {PREV: 41, CURR: 44}[date], "top_by_ch": titles[date],
                        "addressable_ch_excl_kernel": int(ch_non_kernel * 0.87)},
    }


# ── GitHub side ───────────────────────────────────────────────────────────────

KINDS = ("unchecked input", "path handling flaw", "resource exhaustion", "unsafe default", "parser confusion",
         "missing bounds check", "weak comparison", "state confusion", "improper escaping", "race in cleanup")


def make_advisories(rng, pkgs_prev, pkgs_new, late_pkgs, overlap):
    """One row per invented advisory. `late` ones are published between the two dates."""
    out = []
    # The advisories both sources see: one reaches many repos, the rest a few.
    for (cve, pkg), weight in zip(overlap, (60.0, 5.0, 5.0, 2.5, 2.5, 0.5, 0.5, 0.5, 0.5)):
        out.append({"package": pkg, "cve": cve, "late": False, "weight": weight, "no_fix": False})
    for pkg in list(pkgs_prev) + list(pkgs_new):
        u = rng.u()
        n = 1 if u < 0.45 else rng.int(2, 4) if u < 0.8 else rng.int(5, 12) if u < 0.95 else rng.int(13, 40)
        abandoned = rng.chance(0.07)  # a package with no fixed release for anything
        for j in range(n):
            # About one advisory in eight is in a dependency most services share.
            out.append({"package": pkg, "cve": None if rng.chance(0.07) else f"CVE-0000-{20011 + len(out) * 7}",
                        "late": pkg in pkgs_new or pkg in late_pkgs or (j > 0 and rng.chance(0.1)),
                        "weight": rng.between(25, 90) if rng.chance(0.13) else rng.u() ** 3 * 6 + 0.2,
                        "no_fix": abandoned or rng.chance(0.02)})
    for k, a in enumerate(out):
        u = rng.u()
        # Critical advisories are rare and never in a dependency every service shares.
        sev = ("CRITICAL" if u < 0.06 and a["weight"] < 25 else "HIGH" if u < 0.45 else "MODERATE" if u < 0.88
               else "LOW")
        lo, hi = {"CRITICAL": (9.0, 10.0), "HIGH": (7.0, 8.9), "MODERATE": (4.0, 6.9), "LOW": (0.1, 3.9)}[sev]
        fixed, floor = version(rng), version(rng)
        u = rng.u()
        patched = None if a["no_fix"] else fixed
        del a["no_fix"]
        a.update({
            "id": k, "severity": sev, "cvss": 0.0 if rng.chance(0.2) else round(rng.between(lo, hi), 1),
            "vuln_range": (f"< {fixed}" if u < 0.4 else f"<= {fixed}" if u < 0.75 else f">= {floor}, < {fixed}"
                           if u < 0.95 else f">= {floor}, <= {fixed}"),
            "patched": patched, "summary": f"Synthetic advisory {k:04d}: {rng.pick(KINDS)} in {a['package']}"})
    return out


def alert(rng, repo, a, start, end):
    return {"repo": repo, "package": a["package"], "severity": a["severity"], "cve": a["cve"], "cvss": a["cvss"],
            "summary": a["summary"], "vuln_range": a["vuln_range"], "patched": a["patched"],
            "fix_available": a["patched"] is not None, "ecosystem": "NPM", "state": "OPEN", "dismissed": None,
            "created": stamp(when(rng, start, end)), "_id": a["id"]}


def make_alerts(rng, advisories, repos_prev, repos_new, big, dropped_pkgs):
    """{date: [alert]} for the whole org. The second date keeps most of the first,
    loses what was fixed (every alert of `dropped_pkgs` among it), and gains new alerts."""
    early = [a for a in advisories if not a["late"]]
    w = lambda a: a["weight"]  # noqa: E731
    prev = []
    for repo in repos_prev:
        u = rng.u()
        n = {big[0]: 128, big[1]: 104}.get(repo) or (
            rng.int(1, 8) if u < 0.4 else rng.int(9, 30) if u < 0.75 else rng.int(31, 52) if u < 0.95 else rng.int(53, 62))
        for a in rng.weighted_take(early, w, n):
            prev.append(alert(rng, repo, a, OLDEST_ALERT, CAPTURED[PREV]))
            if rng.chance(0.012):  # the same advisory in a second manifest
                prev.append(alert(rng, repo, a, OLDEST_ALERT, CAPTURED[PREV]))
    _ensure_every_package(rng, prev, early, repos_prev, OLDEST_ALERT, CAPTURED[PREV])
    # A package Dependabot stops flagging must be seen leaving in the kept detail too.
    first_dropped = next(a for a in early if a["package"] in dropped_pkgs)
    if not any(x["repo"] == big[0] and x["_id"] == first_dropped["id"] for x in prev):
        prev.append(alert(rng, big[0], first_dropped, OLDEST_ALERT, CAPTURED[PREV]))
    # Every advisory both sources see is open somewhere.
    for a in advisories[:9]:
        if not any(x["_id"] == a["id"] for x in prev):
            prev.append(alert(rng, big[1], a, OLDEST_ALERT, CAPTURED[PREV]))

    live = [a for a in advisories if a["package"] not in dropped_pkgs]
    seen_by_both = range(9)  # advisories[:9]: kept open, so the overlap changes only as make_titles sets it
    curr = [dict(x) for x in prev
            if x["package"] not in dropped_pkgs and (x["_id"] in seen_by_both or not rng.chance(0.03))]
    for repo in list(repos_prev) + list(repos_new):
        have = {x["_id"] for x in curr if x["repo"] == repo}
        n_prev = sum(1 for x in prev if x["repo"] == repo)
        n = rng.int(4, 26) if repo in repos_new else int(round(n_prev * rng.between(0.15, 0.55)))
        fresh = [a for a in live if a["id"] not in have]
        for a in rng.weighted_take(fresh, lambda a: a["weight"] * (3 if a["late"] else 1), n):
            # A new advisory lands once per manifest: several times in the two large repos.
            copies = 1 + (rng.int(1, 3) if repo in big and a["late"] and rng.chance(0.3) else int(rng.chance(0.03)))
            for _ in range(copies):
                curr.append(alert(rng, repo, a, CAPTURED[PREV], CAPTURED[CURR]))
    _ensure_every_package(rng, curr, live, list(repos_prev) + list(repos_new), CAPTURED[PREV], CAPTURED[CURR])
    for rows in (prev, curr):
        for x in rows:
            x.pop("_id")
    return {PREV: prev, CURR: curr}


def _ensure_every_package(rng, alerts, advisories, repos, start, end):
    """Each package the date should hold has at least one open alert on it."""
    seen = {x["package"] for x in alerts}
    for a in advisories:
        if a["package"] not in seen:
            seen.add(a["package"])
            alerts.append(alert(rng, rng.pick(repos[2:]), a, start, end))


RULES = [(f"{lang}/synthetic-rule-{i:02d}", "warning" if i % 4 == 0 else "error")
         for i, lang in enumerate(("py", "py", "js", "py", "py", "js", "py", "py", "py", "js", "py", "py"), 1)]


def make_code_scanning(rng, repos):
    def one(repo, start, end):
        rule, sev = RULES[min(int(rng.u() ** 2 * len(RULES)), len(RULES) - 1)]
        return {"repo": repo, "rule_id": rule, "severity": sev, "state": "open", "tool": "CodeQL",
                "created": stamp(when(rng, start, end))}
    prev = []
    for repo in repos:
        u = rng.u()
        for _ in range(rng.int(1, 6) if u < 0.4 else rng.int(7, 25) if u < 0.8 else rng.int(26, 95)):
            prev.append(one(repo, OLDEST_ALERT, CAPTURED[PREV]))
    curr = [dict(x) for x in prev if not rng.chance(0.06)]
    curr += [one(rng.pick(repos), CAPTURED[PREV], CAPTURED[CURR]) for _ in range((len(prev) - len(curr)) // 2)]
    return {PREV: prev, CURR: curr}


def add_single_source_offenders(rng, repos, alerts, code):
    """Code-scanning alerts that put two repos among the offenders for a reason
    only one of the two scanners sees, which the main estate leaves to chance:

    - an image repo with no Dependabot alerts, high in Inspector's ranking: an
      offender on Inspector and code scanning alone, on both dates;
    - a repo with source only and no images, high in Dependabot's ranking: an
      offender on Dependabot and code scanning alone on the second date, where it
      gains a batch of new code-scanning alerts.

    It draws from its own seed, so the rest of the estate is the same with or without it."""
    def ch(rows, repo):
        return sum(1 for x in rows if x["repo"] == repo and x["severity"] in ("CRITICAL", "HIGH"))

    def one(repo, start, end):
        rule, sev = RULES[rng.int(0, len(RULES) - 1)]
        return {"repo": repo, "rule_id": rule, "severity": sev, "state": "open", "tool": "CodeQL",
                "created": stamp(when(rng, start, end))}

    with_alerts = {x["repo"] for rows in alerts.values() for x in rows}
    image_only = sorted((k for k in repos[PREV] if k in repos[CURR] and corr.norm_repo(k) not in with_alerts),
                        key=lambda k: (-(repos[PREV][k]["c"] + repos[PREV][k]["h"]), k))[0]
    image_only = corr.norm_repo(image_only)
    images = {corr.norm_repo(k) for date in repos for k in repos[date]}
    source_only = sorted(with_alerts - images, key=lambda r: (-ch(alerts[CURR], r), r))[0]
    kept = [one(image_only, OLDEST_ALERT, CAPTURED[PREV]) for _ in range(23)]
    code[PREV] += kept
    code[CURR] += kept[:21] + [one(image_only, CAPTURED[PREV], CAPTURED[CURR]) for _ in range(4)]
    code[CURR] += [one(source_only, CAPTURED[PREV], CAPTURED[CURR]) for _ in range(17)]
    return image_only, source_only


def make_secrets(rng, repos):
    """Open on the first date, all resolved by the second: a fall to zero."""
    types = [f"synthetic_{w}_credential" for w in _words(rng, 9)]
    rows = []
    for i, repo in enumerate(repos):
        for _ in range(11 if i == 0 else rng.pick((1, 1, 1, 2, 2, 3, 4))):
            rows.append({"repo": repo, "secret_type": types[min(int(rng.u() ** 2 * 9), 8)], "state": "open",
                         "resolved": None, "created": stamp(when(rng, OLDEST_ALERT, CAPTURED[PREV]))})
    return {PREV: rows, CURR: []}


def make_github(date, alerts, code, secrets):
    agg = gs.aggregate_vuln(alerts[date])
    return {
        "org": fm.FAKE_ORG, "generated_at": (CAPTURED[date] + timedelta(minutes=3)).strftime("%Y-%m-%d %H:%M UTC"),
        "repos_total": {PREV: 76, CURR: 77}[date], "repos_with_vuln_alerts": len(agg["top_repos"]),
        "vuln_agg": agg, "vuln_alerts_detail": alerts[date], "vuln_fetch_failures": [],
        "code_scanning_status": "ok", "code_scanning": code[date],
        "secret_scanning_status": "ok", "secret_scanning": secrets[date],
    }


# ── the files, as the skill writes them ──────────────────────────────────────

def derive(date, raw, github):
    """correlation.json and snapshot.json from the whole estate, by the skill's own code."""
    c = corr.correlate(corr.build_inspector_index(raw), corr.build_github_index(github))
    c["repo_combined_ranking"] = corr.build_repo_combined_ranking(raw, github)
    c["offender_convergence"] = corr.build_offender_convergence(c["repo_combined_ranking"])
    correlation = {"generated_at": (CAPTURED[date] + timedelta(minutes=7)).strftime("%Y-%m-%d %H:%M UTC"),
                   "inputs": {"inspector": "raw.json", "github": "github-raw.json"}, "correlation": c}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / date
        folder.mkdir()
        for name, data in (("raw.json", raw), ("github-raw.json", github), ("correlation.json", correlation)):
            (folder / name).write_text(json.dumps(data))
        snapshot = bd.extract(folder / "correlation.json", Path(tmp))
    return json.loads(json.dumps(correlation)), json.loads(json.dumps(snapshot))


def as_an_older_version_wrote_it(files):
    """The pair stands for snapshots saved by an older version of the skill, which
    the current code must still read. Three differences, all in fields nothing reads
    any more, filled by a made-up rule:

    - vuln_agg had no no_fix_critical_high_total;
    - correlation.json carried package_quickwin, and snapshot.json a pkg_quickwin
      chart built from it.
    (title_stats.addressable_ch_excl_kernel, the third, is written in make_raw.)
    """
    github, correlation, snapshot = files["github-raw.json"], files["correlation.json"], files["snapshot.json"]
    del github["vuln_agg"]["no_fix_critical_high_total"]
    patched = {}
    for a in github["vuln_alerts_detail"]:
        patched.setdefault(a["package"].lower(), []).append(a["patched"])
    rows = []
    for z in correlation["correlation"]["zone_a_pkg_overlap"]:
        fixes = sorted((p for p in patched.get(z["package"], []) if p), key=lambda v: tuple(int(x) for x in v.split(".")))
        effort = 3 if not fixes or z["combined_ch"] == 0 else 2 if z["gh_repos"] > 4 else 1
        rows.append({**z, "fix_available": bool(fixes), "patched": fixes[-1] if fixes else None, "effort": effort,
                     "effort_label": {1: "Trivial", 2: "Bounded", 3: "Phantom"}[effort],
                     "quickwin_score": 0 if effort == 3 else round(z["combined_ch"] * 12 / effort)})
    rows.sort(key=lambda r: (-r["quickwin_score"], r["package"]))
    correlation["correlation"]["package_quickwin"] = rows
    snapshot["correlation"]["pkg_quickwin"] = [
        {"pkg": r["package"], "insp_ch": r["insp_crit"] + r["insp_high"], "gh_ch": r["gh_crit"] + r["gh_high"],
         "repos": r["gh_repos"], "score": r["quickwin_score"], "effort": r["effort"], "label": r["effort_label"],
         "color": "#22c55e" if r["effort"] == 1 else "#3b82f6", "fix": True, "x": r["effort"], "y": r["combined_ch"],
         "r": max(6, round(math.sqrt(r["quickwin_score"]) / 4, 3))}
        for r in [r for r in rows if r["effort"] < 3][:40]]


def build():
    """{date: {file name: data}}, ready to write."""
    rng = Rng(SEED)
    npm, os_like = package_names(rng)
    services = [f"svc-{i:02d}" for i in rng.take(range(1, 81), 80)]
    # Packages by which source names them on which date. `core` is flagged by both
    # sources on both dates; the next four groups are the packages that enter or
    # leave that overlap, the same number each way, so the count holds while the set turns over.
    core, leaving, new_in_images, new_in_source = npm[0:104], npm[104:112], npm[112:116], npm[116:120]
    images_only, source_only, source_only_new = npm[120:150], npm[150:176], npm[176:182]
    repos = make_repos(rng, services)
    packages = make_packages(rng, repos, core + leaving + new_in_source + images_only, new_in_images, os_like)
    layers, amis = make_layers(rng, repos), make_amis(rng)
    titles, overlap = make_titles(rng, packages, core[:5])
    raw = {d: make_raw(rng, d, repos, packages, layers, amis, titles) for d in (PREV, CURR)}

    advisories = make_advisories(rng, core + leaving + new_in_images + source_only + new_in_source,
                                 source_only_new, set(new_in_source), overlap)
    alert_repos = services[10:44] + services[50:66]          # 34 that also have images, 16 with source only
    new_alert_repos = [services[47]] + services[66:69]
    big = (services[12], services[20])
    alerts = make_alerts(rng, advisories, alert_repos, new_alert_repos, big, set(leaving))
    code = make_code_scanning(rng, services[12:28] + services[52:55] + services[69:72])
    secrets = make_secrets(rng, [services[20]] + services[30:38] + services[55:58] + services[72:75])
    add_single_source_offenders(Rng(SEED + 1), repos, alerts, code)

    out = {}
    for d in (PREV, CURR):
        github = make_github(d, alerts, code, secrets)
        correlation, snapshot = derive(d, raw[d], github)
        out[d] = {"raw.json": raw[d], "github-raw.json": github, "correlation.json": correlation, "snapshot.json": snapshot}
        as_an_older_version_wrote_it(out[d])
    out = fm.trim_code_scanning(fm.trim_alert_detail(out, DETAIL_REPOS), CODE_SCANNING_ROWS)
    return out


def render(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"


def remove_stale(out: Path, built: dict) -> None:
    """Delete what an earlier run wrote and this one does not: a dated folder of
    another pair, or a stray file inside one of this pair's folders. Only dated
    folders (eight digits) inside `out` are touched; anything else is left alone."""
    if not out.is_dir():
        return
    for d in sorted(out.iterdir()):
        if not (d.is_dir() and re.fullmatch(r"\d{8}", d.name)):
            continue
        if d.name not in built:
            shutil.rmtree(d)
            continue
        for f in sorted(d.rglob("*"), reverse=True):  # files before the folders that hold them
            if f.is_dir():
                if not any(f.iterdir()):
                    f.rmdir()
            elif f.relative_to(d).as_posix() not in built[d.name]:
                f.unlink()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    built = build()
    remove_stale(args.out, built)
    for date, files in built.items():
        (args.out / date).mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (args.out / date / name).write_text(render(data))
    print(f"Wrote {PREV} and {CURR} to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
