"""pentimenti installed outside the project, as with uvx or pipx: it finds the project's own environment."""
import importlib.util
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from pentimenti import cli

SITE = f"lib/python{sys.version_info[0]}.{sys.version_info[1]}/site-packages"


def environment(at, *modules):
    """An environment that has these modules and nothing else."""
    venv.create(at, with_pip=False, symlinks=True)
    for m in modules:
        found = importlib.util.find_spec(m)
        if found is None:
            continue            # tomli and exceptiongroup, on a Python that does without
        src = Path(found.submodule_search_locations[0] if found.submodule_search_locations else found.origin)
        (at / SITE / src.name).symlink_to(src)
    return at / "bin" / "python"


PYTEST = ("pytest", "py", "_pytest", "pluggy", "iniconfig", "packaging", "pygments", "exceptiongroup", "tomli", "typing_extensions")
CLOCK = ("time_machine", "_time_machine", "dateutil", "six")
APP = "import time\ndef note():\n    open('note.txt', 'w').write(f'{time.time():.1f} one')\n"


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with its environment in .venv, and pentimenti in another."""
    here = tmp_path / "project"
    (here / "sub").mkdir(parents=True)
    (here / ".gitignore").write_text(".venv\nnote.txt\n")
    (here / "app.py").write_text(APP)
    (here / "test_app.py").write_text("import app\ndef test_note():\n    app.note()\n")
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one"]):
        subprocess.run(["git", *a], cwd=here, check=True)
    for k in ("VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONPATH"):
        monkeypatch.delenv(k, raising=False)
    tool = environment(tmp_path / "tool", "pentimenti", "tomli", *CLOCK)

    def run(*args, cwd=here):
        r = subprocess.run([tool, "-m", "pentimenti", *args], capture_output=True, text=True, cwd=cwd)
        return r.returncode, r.stdout, r.stderr
    return type("Project", (), dict(path=here, run=staticmethod(run), tool=tool))


def test_the_tests_run_in_the_project_s_environment(project):
    environment(project.path / ".venv", *PYTEST)
    code, out, err = project.run("--no-cache")
    assert "Running the tests with .venv/bin/python" in err, err
    assert "No change observed in 1 scenario" in out and "not pinned" not in out, out
    (project.path / "app.py").write_text(APP.replace("one", "two"))
    code, out, err = project.run("--cwd", "..", cwd=project.path / "sub")
    assert "1 change in behaviour" in out and "two" in out, out + err
    code, out, err = project.run(cwd=project.path / "sub")
    assert code == 2 and "the folder sub is not in this version" in err, err


def test_without_an_environment_the_first_step_is_told(project, monkeypatch, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))           # with no Python: this machine's own may have pytest
    (project.path / "uv.lock").write_text("")
    code, out, err = project.run()
    assert code == 2 and "pytest is not installed" in err and "`uv sync` creates one" in err, err


def test_a_clock_built_for_another_python_is_told(project, tmp_path):
    environment(project.path / ".venv", *PYTEST)
    built = next((tmp_path / "tool" / SITE).glob("_time_machine*"))
    built.rename(built.with_name("_time_machine.cpython-39-other.so"))
    code, out, err = project.run("--no-cache")
    assert "The clock is not pinned" in out and "uvx --python %d.%d pentimenti" % sys.version_info[:2] in out, out + err


def test_which_environment(tmp_path, monkeypatch):
    """The nearest one, up to the top of the repository; the one that runs pentimenti when it has what the tests need."""
    ask = lambda module, at: cli.python_for(str(at), str(tmp_path), module)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "api").mkdir()
    (tmp_path / "only_there.py").write_text("")
    top, near = (environment(d / ".venv") for d in (tmp_path, tmp_path / "api"))
    assert ask("only_there", tmp_path / "api") is None
    (tmp_path / ".venv" / SITE / "only_there.py").write_text("")
    assert ask("only_there", tmp_path / "api") == str(top)
    (tmp_path / "api" / ".venv" / SITE / "only_there.py").write_text("")
    assert ask("only_there", tmp_path / "api") == str(near) and ask("only_there", tmp_path) == str(top)
    assert ask("pytest", tmp_path) == sys.executable
    # the project's own environment comes before another one that happens to have pytest, unless that is the active one
    for m in PYTEST:
        for src in filter(None, [importlib.util.find_spec(m)]):
            at = Path(src.submodule_search_locations[0] if src.submodule_search_locations else src.origin)
            (tmp_path / ".venv" / SITE / at.name).symlink_to(at)
    assert ask("pytest", tmp_path) == str(top)
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    assert ask("pytest", tmp_path) == sys.executable


def test_the_settings_a_django_project_needs_are_told(tmp_path):
    django = pytest.importorskip("django")
    assert django
    (tmp_path / "shop.py").write_text("SECRET_KEY = 'x'\n")
    (tmp_path / "tox.ini").write_text("[testenv]\nsetenv =\n    DJANGO_SETTINGS_MODULE = shop\n")
    (tmp_path / "test_it.py").write_text("from django.conf import settings\nassert settings.SECRET_KEY\ndef test_it():\n    pass\n")
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one"]):
        subprocess.run(["git", *a], cwd=tmp_path, check=True)
    env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    run = lambda **more: subprocess.run([sys.executable, "-m", "pentimenti", "--no-cache"], cwd=tmp_path, env={**env, **more}, capture_output=True, text=True)
    r = run()
    assert 'env = { DJANGO_SETTINGS_MODULE = "shop" }' in r.stdout + r.stderr, r.stdout + r.stderr
    (tmp_path / "pyproject.toml").write_text('[tool.pentimenti]\nenv = { DJANGO_SETTINGS_MODULE = "shop" }\n')
    assert "No change observed in 1 scenario" in run().stdout
