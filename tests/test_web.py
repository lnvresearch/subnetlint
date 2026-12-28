"""The browser page docs/try/ calculates what the Python code calculates, on every subnet it shows.

The tolerance was fixed before the first comparison: every share within 1e-9 for every uid, which is 15,000 times finer than
the smallest step the chain can store, and bonds equal as whole numbers.

SUBNETLINT_SITE names another copy of docs/ to test, the one that tools/refresh.py has just built. Its data change every day, so
what is only true for the data in the repository is left out there.
"""
import glob
import gzip
import importlib.util
import json
import os
import re
import shutil
import subprocess

import numpy as np
import pytest

from subnetlint.findings import Finding
from subnetlint.forecast import MIN_ALPHA_LOW, SETTINGS, check_settings, forecast, parse_setting, split_with_miners
from subnetlint.model import Metagraph
from subnetlint.sim.epoch import U16, next_epoch_block

TOLERANCE = 1e-9
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
REFRESHED = os.environ.get("SUBNETLINT_SITE")
PAGE = os.path.join(REFRESHED or os.path.join(ROOT, "docs"), "try")
FILES = sorted(glob.glob(os.path.join(PAGE, "data", "[0-9]*.js")))
NODE = shutil.which("node")
FIXED = sorted(glob.glob(os.path.join(PAGE, "fixed", "[0-9]*.js")))
if REFRESHED and (not FILES or not NODE):
    raise RuntimeError("no page to test in %s, or no node to test it with" % REFRESHED)
if not FILES:
    pytest.skip("the page is in the repository, not in the source package", allow_module_level=True)
if not NODE and not os.environ.get("CI"):
    pytest.skip("needs node", allow_module_level=True)

spec = importlib.util.spec_from_file_location("webdemo", os.path.join(ROOT, "tools", "webdemo.py"))
webdemo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(webdemo)
FIELDS = webdemo.FIELDS


def javascript(jobs):
    """Results of docs/try/yuma.js, in the order of ``jobs``: (file, settings, epochs, and what else the runner takes)."""
    given = json.dumps([dict({"file": f, "settings": dict(s), "epochs": e}, **(more[0] if more else {})) for f, s, e, *more in jobs])
    done = subprocess.run([NODE, os.path.join(ROOT, "tests", "web_run.js")], input=given, stdout=subprocess.PIPE, universal_newlines=True, check=True)
    lines = done.stdout.splitlines()
    assert len(lines) == len(jobs)
    return map(json.loads, lines)


def compare(js, py, where):
    worst = 0.0
    for k in FIELDS:
        diff = float(np.abs(np.array(js[k]) - getattr(py, k)).max())
        assert diff <= TOLERANCE, "%s: %s differs by %g" % (where, k, diff)
        worst = max(worst, diff)
    for bonds, r in zip(js["bonds"], py.mechanisms or [py]):
        full = np.zeros_like(r.bonds)
        full[np.ix_(js["rows"], js["cols"])] = bonds
        assert (full == r.bonds).all(), "%s: bonds differ" % where
    return worst


def test_the_page_has_every_subnet_of_the_survey():
    index = webdemo.read(os.path.join(PAGE, "data", "index.js"))
    assert len(FILES) == 142 if not REFRESHED else len(FILES) > 100
    assert [s[0] for s in index["subnets"]] == sorted(int(os.path.basename(f)[:-3]) for f in FILES)
    assert index["when"] == webdemo.when(index["time"]) and {webdemo.read(f)["block"] for f in FILES} == {index["block"]}


def test_the_examples_stay_as_they_were():
    """What the page, the README and the video say about them is true for this block. New data must never replace these files."""
    index = webdemo.read(os.path.join(PAGE, "fixed", "index.js"))
    assert (index["block"], index["when"], len(index["subnets"])) == (9785384, "23 December 2026, 12:31 UTC", 142)
    with open(os.path.join(PAGE, "page.js"), encoding="utf-8") as fh:
        shown = {int(n) for n in re.findall(r"\bsn: (\d+)", fh.read())}
    assert {5, 40, 57, 60} == {int(os.path.basename(f)[:-3]) for f in FIXED} == shown
    d = {n: webdemo.read(os.path.join(PAGE, "fixed", "%d.js" % n)) for n in shown}
    assert {x["block"] for x in d.values()} == {9785384}
    assert d[60]["findings"][0]["head"] == "Miners' scores pay nothing here." and d[60]["emission_split"][4] < 0.0005
    assert "Only 2 of 244 miners still have a score" in d[60]["findings"][0]["numbers"]
    assert d[57]["findings"][0]["code"] == "SL201" and "21 days" in d[57]["findings"][0]["head"]
    assert d[40]["findings"][0]["head"].startswith("One miner takes")
    top = max(range(d[5]["n"]), key=lambda u: d[5]["stake"].get(str(u), 0))
    m = webdemo.unpack(d[5])
    assert ["%.0f" % (100 * forecast(m, s, epochs=1).result.dividends[top]) for s in ((), [("yuma3", True)])] == ["75", "97"]
    if not REFRESHED:
        for f in FIXED:
            with open(f, "rb") as a, open(os.path.join(PAGE, "data", os.path.basename(f)), "rb") as b:
                assert a.read() == b.read()


@pytest.mark.parametrize("part", range(6))
def test_same_results_as_python_on_every_subnet(part):
    jobs = []
    for f in FILES[part::6]:
        p = webdemo.unpack(webdemo.read(f)).params
        for rules in webdemo.choices(p):
            null = p.consensus_mode == "null" and not rules
            for kappa in ("",) if null else ("", "kappa=0.3", "kappa=0.8"):
                settings = rules + ((parse_setting(kappa),) if kappa else ())
                jobs += [(f, settings, e) for e in ((1, 4) if not kappa else (1,))]
    for (f, settings, epochs), js in zip(jobs, javascript(jobs)):
        m = webdemo.unpack(webdemo.read(f))
        compare(js, forecast(m, settings, epochs=epochs).result, "subnet %d %s %d epochs" % (m.netuid, settings, epochs))


def test_same_results_far_ahead_and_at_the_ends_of_the_slider():
    by = {int(os.path.basename(f)[:-3]): f for f in FILES}
    if REFRESHED:                                   # these numbers may stand for other subnets by now, so take one of each kind
        ps = {n: webdemo.unpack(webdemo.read(f)).params for n, f in by.items()}
        nets = lambda *kind: [n for n in sorted(ps) if (ps[n].consensus_mode, ps[n].yuma3) == kind]  # noqa: E731
        null = nets("null", False) + nets("null", True)
        far = [(n, (("yuma3", True),), 150) for n in nets("yuma", False)[:3]] + [(n, (("yuma3", False),), 50) for n in nets("yuma", True)[:2]] + [
            (n, (("consensus_mode", "yuma"),), 20) for n in null[:2]]
        five = nets("yuma", False)[-3:] + nets("yuma", True)[-2:]
    else:
        far = [(60, (("yuma3", True),), 150), (5, (("yuma3", True),), 150), (44, (("yuma3", True),), 20), (106, (("yuma3", False),), 50), (2, (), 50),
               (57, (("consensus_mode", "yuma"),), 20)]
        five = [1, 28, 65, 76, 104]
    jobs = [(by[n], s, e) for n, s, e in far + [(n, (("kappa", k),), 2) for n in five for k in (0, 1, 65534, 65535)]]
    assert len(jobs) > 20
    for (f, settings, epochs), js in zip(jobs, javascript(jobs)):
        compare(js, forecast(webdemo.unpack(webdemo.read(f)), settings, epochs=epochs).result, (f, settings, epochs))


def test_same_split_of_the_emission_on_every_subnet():
    jobs, want = [], []
    for f in FILES:
        m = webdemo.unpack(webdemo.read(f))
        for x in (0.0, 0.05, 0.41, 0.6, 0.9, 1.0):
            if x <= sum(m.emission_split):
                changed = check_settings(m, [("miners_share", x)])[0]
                assert abs(sum(changed.emission_split) - sum(m.emission_split)) < 1e-9 and min(changed.emission_split) >= 0
                jobs.append((f, (), 1, {"split": m.emission_split, "miners": x}))
                want.append(changed.emission_split)
    assert len(jobs) > (4 if REFRESHED else 5) * len(FILES)
    for js, split in zip(javascript(jobs), want):
        assert np.abs(np.array(js["split"]) - split).max() <= TOLERANCE


@pytest.mark.skipif(REFRESHED is not None, reason="says what the data in the repository cover")
def test_every_variant_is_among_the_subnets():
    ps = [webdemo.unpack(webdemo.read(f)) for f in FILES]
    seen = {(m.params.consensus_mode, m.params.yuma3, m.params.liquid_alpha, bool(m.mechanisms)) for m in ps}
    assert {("yuma", False, False, False), ("yuma", True, False, False), ("yuma", True, True, False), ("yuma", False, False, True),
            ("yuma", True, False, True)} <= seen
    assert any(s[0] == "null" for s in seen) and all(m.params.alpha_low >= MIN_ALPHA_LOW for m in ps if m.params.liquid_alpha)


@pytest.mark.parametrize("path", sorted(glob.glob(os.path.join(ROOT, "tests", "fixtures", "epoch-sn*.json.gz"))), ids=os.path.basename)
def test_the_javascript_matches_what_the_chain_stored(path, tmp_path):
    with gzip.open(path) as fh:
        d = json.load(fh)
    m, after = Metagraph.from_dict(d), d["after"]
    assert next_epoch_block(m) == after["block"]
    f = tmp_path / "one.js"
    f.write_text("subnetlintData(%s);\n" % webdemo.dump(webdemo.pack(m)))
    js = next(javascript([(str(f), (), 1)]))
    for name, tol in ((("incentive", 1),) if not m.mechanisms else ()) + (("consensus", 1), ("validator_trust", 1), ("dividends", 2)):
        diff = np.abs(np.floor(np.array(js[name]) * U16 + 1e-6) - np.array(after[name]))
        assert diff.max() <= tol, "%s: uid %d is off by %d/65535" % (name, diff.argmax(), diff.max())


def test_every_finding_is_explained_and_no_text_is_broken():
    seen = set()
    for f in FILES + FIXED:
        d = webdemo.read(f)
        assert d["findings"] and abs(sum(d["flows"].values()) - 1) < 1e-4
        for x in d["findings"]:
            seen.add(x["code"])
            for text in (x["head"], x["numbers"], x["fix"]):
                assert text and text == text.strip() and text.endswith((".", "!")) and not re.search(r"  |\.\.|%[sd]|nan|None|\b0 validators|{", text), (d["netuid"], x)
    assert len(seen) >= (10 if REFRESHED else 16)


def test_a_subnet_without_findings_and_one_without_anything_to_take_from():
    """None is like that today, and the page has to live with the first one that is."""
    d = webdemo.read(FIXED[0])
    m = webdemo.unpack(d)

    class Clean:
        metagraph, findings = m, []
    one, = webdemo.findings(Clean, np.zeros(m.n))
    assert set(one) == set(d["findings"][0]) and one["severity"] == "info" and one["head"] == "Nothing found here."
    jobs = [(FIXED[0], (), 1, {"split": s, "miners": x}) for s, x in (([.59, 0, 0, 0, .41], .9), ([.3, .29, 0, 0, .41], 1.0), ([.59 - 1e-12, 0, 0, 0, .41], 1.0))]
    for (_, _, _, want), js in zip(jobs, javascript(jobs)):
        assert np.abs(np.array(js["split"]) - split_with_miners(want["split"], want["miners"])).max() <= TOLERANCE


def test_who_has_stopped_voting_has_no_say():
    """Subnet 60: two validators hold most of the stake, and one of them no longer votes."""
    m = webdemo.unpack(webdemo.read(os.path.join(PAGE, "fixed", "60.js")))
    votes = forecast(m).result.active_stake
    f = Finding("SL101", "medium", "", [79, 191], {"top1_share": 0.4, "nakamoto": 2})
    head, numbers, _ = webdemo.plain(f, m, votes)
    assert head == "Two validators hold more than half of the stake." and "the votes of uid 79 no longer count." in numbers and "uid 191 alone has 52%" in numbers
    everybody = np.full(m.n, 1 / m.n)
    assert webdemo.plain(f, m, everybody)[0] == "Two validators have more say than all others together."
    one = Finding("SL101", "high", "", [79], {"top1_share": 0.6, "nakamoto": 1})
    assert "has stopped voting" in webdemo.plain(one, m, votes)[0] and "more say" in webdemo.plain(one, m, everybody)[0]
    for f in FILES + FIXED:
        d = webdemo.read(f)
        votes = forecast(webdemo.unpack(d)).result.active_stake
        for x in d["findings"]:
            if x["code"] == "SL101" and "more say" in x["head"]:
                few = {"One": 1, "Two": 2, "Three": 3}[x["head"].split()[0]]
                assert min(votes[u] for u in sorted(d["raters"], key=lambda u: -d["stake"].get(str(u), 0))[:few]) > 0, d["netuid"]


def test_a_contest_without_pay_is_not_a_split():
    m = webdemo.unpack(webdemo.read(FIXED[0]))

    def head(*split):
        return webdemo.plain(Finding("SL702", "info", "", [], {"split": list(split)}), m, np.zeros(m.n))[0]
    assert head(0.0, 1.0) == "The subnet has 2 separate contests, and 1 of them pays."
    assert head(0.0, 0.4, 0.6) == "The subnet has 3 separate contests, and 2 of them pay."
    assert head(0.5, 0.5) == "The miners' pay is split over 2 separate contests."


def test_what_remains_of_a_change():
    """Subnet 60 with 41% for miners and Yuma3: miner 15 gets 1,137 alpha a day instead of 0, and still does after 150 payouts."""
    cases = [((1137 / 2952, 1137 / 2952), "all"), ((-276 / 2952, -276 / 2952), "all"), ((0.22, 0.004), "over"), ((0.17, -0.02), "turned"),
             ((0.3, 0.05), "little"), ((0.3, 0.2), "part")]
    assert next(javascript([(FILES[0], (), 1, {"remains": [c for c, _ in cases]})])) == [want for _, want in cases]


def test_the_page_can_tell_when_another_miner_leads_by_now():
    """The findings speak of the last payout and the rows of the next one. The page reads the uid from the text of the finding."""
    with open(os.path.join(PAGE, "page.js"), encoding="utf-8") as fh:
        assert "/^Uid (\\d+) is the largest/" in fh.read()
    named = {}
    for f in FILES + FIXED:
        d = webdemo.read(f)
        for x in d["findings"]:
            if x["code"] == "SL102":
                named[d["netuid"]] = uid = int(re.match(r"Uid (\d+) is the largest", x["numbers"]).group(1))
                assert uid < d["n"] and uid not in d["owner_uids"]
    assert named
    if not REFRESHED:
        f, = [f for f in FILES if f.endswith(os.sep + "117.js")]
        js = next(javascript([(f, (), 1)]))
        assert named[117] == 156 and js["incentive"][156] < 0.0001 and js["incentive"][157] > 0.8


def test_the_texts_count_the_settings_right():
    with open(os.path.join(PAGE, "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
        readme = fh.read()
    listed = re.search(r"\* `--set NAME=VALUE`, repeatable, 12 settings:(.*?)\.\n", readme, re.S).group(1)
    assert len(SETTINGS) == 12 and set(re.findall(r"`(\w+)`", listed)) == set(SETTINGS) and ">12</a>" in page


def test_the_commands_work_with_the_package():
    with open(os.path.join(PAGE, "index.html"), encoding="utf-8") as fh, open(os.path.join(PAGE, "page.js"), encoding="utf-8") as js:
        text = fh.read() + js.read()
    assert "pip install subnetlint<" in text and "git+" not in text and "score \" + s[2]" not in text


def test_the_page_is_self_contained_and_small():
    names = [os.path.join(PAGE, n) for n in ("index.html", "style.css", "yuma.js", "page.js")]
    text = "".join(open(n, encoding="utf-8").read() for n in names)
    loads = re.findall(r"(?:src|<link[^>]*href)=\"([^\"]+)\"", text) + re.findall(r"url\(([^)]+)\)|@import (.+)", text)
    assert set(loads) == {"data:,", "style.css", "yuma.js", "page.js"}
    assert not re.search(r"fetch\(|XMLHttpRequest|sendBeacon|WebSocket|innerHTML|document\.write|cookie|localStorage", text)
    assert sum(os.path.getsize(n) for n in names + FILES + FIXED + [os.path.join(PAGE, x, "index.js") for x in ("data", "fixed")]) < 3_500_000


def test_the_page_prints_the_btcli_lines_of_the_command_line():
    """``ownerCommands`` in page.js is ``command_for`` in btcli.py."""
    from subnetlint import btcli

    with open(os.path.join(PAGE, "page.js"), encoding="utf-8") as fh:
        code = re.search(r"  function ownerCommands\(set\) \{.*?\n  \}\n", fh.read(), re.S).group()
    jobs, want = [], []
    for f in FILES:
        m = webdemo.unpack(webdemo.read(f))
        sets = [[["miners_share", s]] for s in (0.0, 0.07, 0.3, 0.41, 0.5) if s <= sum(m.emission_split)]
        sets += [[["yuma3", True]], [["yuma3", False]], [["consensus_mode", "yuma"], ["yuma3", True]], [["kappa", 30000]]]
        for changes in sets:
            jobs.append([m.netuid, m.emission_split, changes])
            lines = [btcli.command_for(m, "emission_split", split_with_miners(m.emission_split, v)) if k == "miners_share" else
                     btcli.command_for(m, k, v) for k, v in changes]
            want.append([x for x in lines if x])
    script = """var Yuma = require(process.argv[1]), now;
function total(a) { return a.reduce(function (x, y) { return x + y; }, 0); }
%s
console.log(JSON.stringify(JSON.parse(require("fs").readFileSync(0)).map(function (j) {
  now = { netuid: j[0], emission_split: j[1] }; return ownerCommands(j[2]); })));""" % code
    done = subprocess.run([NODE, "-e", script, os.path.abspath(os.path.join(PAGE, "yuma.js"))], input=json.dumps(jobs), stdout=subprocess.PIPE,
                          universal_newlines=True, check=True)
    assert json.loads(done.stdout) == want and sum(map(len, want)) > len(FILES)
