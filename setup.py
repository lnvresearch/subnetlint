"""Everything about the package is in pyproject.toml. This only makes the README fit for PyPI, which does not know the files of the
repository: links to them become links to GitHub, at the tag of this version."""
import re

from setuptools import setup

REPOSITORY = "lnvresearch/subnetlint"


def for_pypi(readme, version):
    def link(match):
        opening, path = match.groups()
        if path.startswith("#"):                # on PyPI the anchors of headings have other names
            path = "README.md" + path
        if opening.startswith("!"):
            return "%shttps://raw.githubusercontent.com/%s/v%s/%s)" % (opening, REPOSITORY, version, path)
        return "%shttps://github.com/%s/blob/v%s/%s)" % (opening, REPOSITORY, version, path)
    return re.sub(r"(!\[[^\]]*\]\(|\]\()(?!https?:)([^)\s]+)\)", link, readme)


with open("pyproject.toml", encoding="utf-8") as fh:
    version = re.search(r'^version = "(.+)"$', fh.read(), re.M).group(1)
with open("README.md", encoding="utf-8") as fh:
    setup(long_description=for_pypi(fh.read(), version), long_description_content_type="text/markdown")
