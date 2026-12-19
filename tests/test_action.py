"""The GitHub Action's manifest and the repository's workflows must load as GitHub reads them."""
import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parent.parent


def test_the_action_manifest_loads_and_declares_every_input_it_uses():
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    assert isinstance(action, dict), action
    assert action["runs"]["using"] == "composite"
    declared = set(action["inputs"])
    for name, spec in action["inputs"].items():
        assert isinstance(spec.get("description"), str) and spec["description"], name
    used = set(re.findall(r"inputs\.([a-z-]+)", (ROOT / "action.yml").read_text()))
    assert used <= declared, used - declared
    assert all("shell" in step for step in action["runs"]["steps"] if "run" in step)


@pytest.mark.parametrize("path", sorted((ROOT / ".github" / "workflows").glob("*.yml")), ids=lambda p: p.name)
def test_every_workflow_loads(path):
    workflow = yaml.safe_load(path.read_text())
    # YAML 1.1 reads the key `on` as True
    assert isinstance(workflow, dict) and (True in workflow or "on" in workflow), path
    assert workflow["jobs"], path


def test_the_readme_workflow_loads_and_uses_the_action():
    text = (ROOT / "README.md").read_text()
    block = text[text.index("```yaml\n# .github/workflows/pentimenti.yml"):]
    block = block[len("```yaml\n"):block.index("```", 7)]
    workflow = yaml.safe_load(block)
    steps = workflow["jobs"]["pentimenti"]["steps"]
    assert any(s.get("uses", "").startswith("Mic52M/pentimenti@") for s in steps), steps
    assert workflow["permissions"]["pull-requests"] == "write"


def _comment(tmp_path, gh_script):
    """Runs action/comment.sh with a fake `gh` that logs its arguments."""
    import os, subprocess
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text("#!/usr/bin/env bash\necho \"$*\" >> \"$GH_LOG\"\n" + gh_script)
    gh.chmod(0o755)
    report = tmp_path / "report.md"
    report.write_text("<!-- pentimenti -->\nreport\n")
    log = tmp_path / "gh.log"
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", GH_LOG=str(log),
               GITHUB_REPOSITORY="o/r", PR="7", REPORT=str(report))
    r = subprocess.run(["bash", str(ROOT / "action" / "comment.sh")], env=env, capture_output=True, text=True)
    return r, log.read_text() if log.exists() else ""


def test_the_first_report_is_a_new_comment(tmp_path):
    r, log = _comment(tmp_path, "exit 0\n")
    assert r.returncode == 0, r.stderr
    assert "-X POST repos/o/r/issues/7/comments" in log, log


def test_a_later_report_updates_the_comment(tmp_path):
    r, log = _comment(tmp_path, '[[ "$*" == *--paginate* ]] && echo 42\nexit 0\n')
    assert r.returncode == 0, r.stderr
    assert "-X PATCH repos/o/r/issues/comments/42" in log and "POST" not in log, log


def test_a_refused_comment_warns_without_failing_the_job(tmp_path):
    # Pull requests from forks get a read-only token: the report is still in the job summary
    r, log = _comment(tmp_path, 'echo "HTTP 403: Resource not accessible by integration" >&2\nexit 1\n')
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "::warning::" in r.stdout and "job summary" in r.stdout, r.stdout
