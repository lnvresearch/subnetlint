"""What PyPI will show: every link of the README leads somewhere outside the repository too."""
import os
import re
import runpy

import pytest

import subnetlint

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)


def test_description_for_pypi(monkeypatch):
    setuptools = pytest.importorskip("setuptools")
    given = {}
    monkeypatch.setattr(setuptools, "setup", lambda **kw: given.update(kw))
    monkeypatch.chdir(ROOT)
    runpy.run_path("setup.py")
    text = given["long_description"]
    with open("README.md", encoding="utf-8") as fh:
        readme = fh.read()
    assert not re.search(r"\]\((?!https://)", text)
    assert re.sub(r"\]\([^)\s]*\)", "]()", text) == re.sub(r"\]\([^)\s]*\)", "]()", readme)          # nothing but links has changed
    tag = "lnvresearch/subnetlint/%sv" + subnetlint.__version__
    assert "](https://github.com/%s/docs/FINDINGS.md#highlights)" % (tag % "blob/") in text
    assert "](https://github.com/%s/README.md#before-you-change-something-forecast)" % (tag % "blob/") in text
    assert "](https://raw.githubusercontent.com/%s/docs/overview.png)](https://lnvresearch.github.io/subnetlint/)" % (tag % "") in text


def test_links_of_the_readme_exist():
    if not os.path.isdir(os.path.join(ROOT, "docs", "try")):
        pytest.skip("only part of the repository is here")
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
        links = re.findall(r"\]\((?!https?:|#)([^)#\s]+)", fh.read())
    assert len(links) > 10 and [x for x in links if not os.path.exists(os.path.join(ROOT, x))] == []


def test_version_is_the_same_everywhere():
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as fh:
        assert '\nversion = "%s"\n' % subnetlint.__version__ in fh.read()
