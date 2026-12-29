"""The pages in docs/ name what the code has, and their links lead somewhere."""
import pathlib
import re
import subprocess
import sys

import pytest

from pentimenti import config
from pentimenti.compare import Edit, compare

ROOT = pathlib.Path(__file__).parents[1]
REFERENCE = (ROOT / "docs" / "REFERENCE.md").read_text()
MAIN = "https://github.com/Mic52M/pentimenti/blob/main/"


def test_the_reference_names_every_option():
    usage = subprocess.run([sys.executable, "-m", "pentimenti", "--help"], capture_output=True, text=True).stdout
    options = set(re.findall(r"^  (?:-\w \S+, )?(--[\w-]+)", usage, re.M)) - {"--version", "--scenario"}
    assert len(options) > 15
    assert not [o for o in options if f"`{o}" not in REFERENCE]


def test_the_reference_names_every_key_of_the_table():
    section = REFERENCE[REFERENCE.index("## Configuration"):REFERENCE.index("## Watch")]
    assert not [k for k in config.TYPES if f"`{k}`" not in section]
    import textwrap
    block = section[section.index("```toml") + 7:]
    assert set(config.table(textwrap.dedent(block[:block.index("```")]))) >= {"command", "watch", "ignore"}


def test_the_reference_names_only_fields_that_exist():
    section = REFERENCE[REFERENCE.index("## The JSON result"):REFERENCE.index("## Exit codes")]
    named = {f for row in re.findall(r"^\| (`[^|]*`) \|", section, re.M) for f in re.findall(r"`(\w+)`", row)}
    run = {"t": {"scenario": "t", "ok": True, "error": "", "effects": []}}
    # Added by the command line, and seen in tests/test_config.py and tests/test_cli.py
    assert named - set(compare(run, run, run)) == {"schema", "pentimenti", "base", "head", "unseen", "warnings"}
    edits = next(l for l in section.splitlines() if l.startswith("| `edits`"))
    assert not [k for k in Edit("sql", "x", "", "", set()).as_dict() if f"`{k}`" not in edits and k != "values_differ_between_scenarios"]


def _anchors(path):
    out = set()
    for title in re.findall(r"^#+ (.*)$", re.sub(r"^```.*?^```", "", path.read_text(), flags=re.M | re.S), re.M):
        out.add(re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-"))
    return out


@pytest.mark.parametrize("page", ["README.md", "CONTRIBUTING.md", "docs/REFERENCE.md", "docs/LIMITS.md", "docs/ACCURACY.md"])
def test_links_inside_the_repository_lead_somewhere(page):
    here = ROOT / page
    for link in re.findall(r"\]\(([^)\s]+)\)", here.read_text()):
        if link.startswith(MAIN):
            target, _, anchor = link[len(MAIN):].partition("#")
            target = ROOT / target
        elif link.startswith("http"):
            continue
        else:
            target, _, anchor = link.partition("#")
            target = here.parent / target if target else here
        assert target.exists(), link
        assert not anchor or anchor in _anchors(target), link
