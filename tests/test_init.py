"""`pentimenti --init`: the workflow it writes, and when it writes nothing."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pentimenti import init

yaml = pytest.importorskip("yaml")
UV, POETRY, PIPENV = "pip install uv", "pip install poetry", "pip install pipenv"


@pytest.mark.parametrize("files, cwd, folder, steps", [
    ({"uv.lock": "", "pyproject.toml": '[dependency-groups]\ndev = ["pytest"]'}, ".", ".", [UV, "uv sync"]),
    ({"uv.lock": "", "pyproject.toml": '[dependency-groups]\ndev = ["pytest"]\n[tool.uv]\ndefault-groups = []'}, ".", ".", [UV, "uv sync --group dev"]),
    ({"uv.lock": "", "pyproject.toml": '[project]\nname = "x"\n[project.optional-dependencies]\ntest = ["pytest>=8"]\ndocs = ["sphinx"]'}, ".", ".",
     [UV, "uv sync --extra test"]),
    ({"uv.lock": "", "pyproject.toml": '[dependency-groups]\nt = ["Pytest"]\nall = [{include-group = "t"}]'}, ".", ".", [UV, "uv sync --group t --group all"]),
    ({"api/uv.lock": "", "api/pyproject.toml": "", "requirements.txt": "flask"}, "api", "api", [UV, "uv sync"]),
    ({"uv.lock": "", "pyproject.toml": "", "api/app.py": ""}, "api", ".", [UV, "uv sync"]),
    ({"poetry.lock": "", "pyproject.toml": '[tool.poetry.group.test]\noptional = true\n[tool.poetry.group.test.dependencies]\npytest = "*"'}, ".", ".",
     [POETRY, "POETRY_VIRTUALENVS_IN_PROJECT=true poetry install --with test"]),
    ({"Pipfile": ""}, ".", ".", [PIPENV, "PIPENV_VENV_IN_PROJECT=1 pipenv install --dev"]),
    ({"requirements.txt": "flask", "requirements-dev.txt": "pytest", "docs/requirements.txt": "sphinx"}, ".", ".",
     ["pip install -r requirements.txt -r requirements-dev.txt"]),
    ({"requirements/base.txt": "flask", "requirements/prod.txt": "gunicorn", "requirements/test.txt": "pytest"}, ".", ".",
     ["pip install -r requirements/base.txt -r requirements/test.txt"]),
    ({"requirements.txt": "flask"}, ".", ".", ["pip install -r requirements.txt", "pip install pytest"]),
    ({"api/requirements.txt": "pytest-cov\npytest"}, "api", "api", ["pip install -r requirements.txt"]),
    ({"pyproject.toml": '[project]\nname = "x"\n[project.optional-dependencies]\ntest = ["pytest"]', "requirements.txt": "x"}, ".", ".",
     ["pip install -e '.[test]'"]),
    ({"pyproject.toml": '[project]\nname = "x"\n[dependency-groups]\ndev = ["pytest"]'}, ".", ".", ["pip install -e . --group dev"]),
    ({"setup.py": ""}, ".", ".", ["pip install -e .", "pip install pytest"]),
    ({"app.py": ""}, ".", ".", ["pip install pytest"]),
], ids=lambda x: "+".join(x) if isinstance(x, dict) else "")
def test_how_a_project_is_installed(tmp_path, files, cwd, folder, steps):
    for f, text in files.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(text)
    got = init.install_steps(str(tmp_path), cwd, set(files))
    assert got[:2] == (folder, steps)
    wf = yaml.safe_load(init.workflow("3.10", folder, steps, cwd, "python -m pytest -k 'a: b'"))
    runs = [s for s in wf["jobs"]["pentimenti"]["steps"] if "run" in s]
    assert [s["run"] for s in runs] == steps and {s.get("working-directory", ".") for s in runs} == {folder}
    used = wf["jobs"]["pentimenti"]["steps"]
    assert used[1]["with"]["python-version"] == "3.10"                  # not the number 3.1
    assert used[-1]["with"] == {**({"args": "--cwd " + cwd} if cwd != "." else {}), "command": "python -m pytest -k 'a: b'"}


def test_the_workflow_is_the_one_of_the_readme():
    root = Path(__file__).resolve().parent.parent
    block = re.search(r"```yaml\n(# \.github/workflows/pentimenti\.yml.*?)```", (root / "README.md").read_text(), re.S)[1]
    ours, readme = yaml.safe_load(init.workflow("3.12", ".", [], ".")), yaml.safe_load(block)
    assert ours["permissions"] == readme["permissions"] and ours[True] == readme[True]
    uses = lambda wf: [s["uses"] for s in wf["jobs"]["pentimenti"]["steps"] if "uses" in s]
    assert uses(ours) == uses(readme)


@pytest.fixture
def project(tmp_path):
    def make(files, *args, **env):
        for f, text in files.items():
            (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / f).write_text(text)
        for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one", "--allow-empty"]):
            subprocess.run(["git", *a], cwd=tmp_path, check=True)
        clean = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE" and not k.startswith("PYTEST_")}
        r = subprocess.run([sys.executable, "-m", "pentimenti", "--init", *args], cwd=tmp_path, env={**clean, **env}, capture_output=True, text=True)
        return r, r.stdout + r.stderr
    return make


def test_init_writes_the_workflow_once(tmp_path, project):
    files = {"test_it.py": "def test_a():\n    pass\ndef test_b():\n    pass\n", "requirements.txt": "pytest\n",
             ".github/workflows/lint.yml": "on: push\n", ".github/workflows/ci.yml": "on: [pull_request]\n# runs pytest\n"}
    r, out = project(files)
    wf = tmp_path / ".github" / "workflows" / "pentimenti.yml"
    assert r.returncode == 0 and "Tests: 2, listed with" in out and "`pip install -r requirements.txt`" in out and ".github/workflows/ci.yml" in out, out
    assert "%d.%d" % sys.version_info[:2] == yaml.safe_load(wf.read_text())["jobs"]["pentimenti"]["steps"][1]["with"]["python-version"]
    assert not (tmp_path / "pyproject.toml").exists() and not (tmp_path / ".pytest_cache").exists()
    wf.write_text("mine")
    r, out = project({})
    assert r.returncode == 0 and "left as it is" in out and wf.read_text() == "mine"


def test_init_writes_a_typed_command_in_the_workflow(tmp_path, project):
    r, out = project({"tests/test_it.py": "def test_a():\n    pass\n"}, "--", sys.executable, "-m", "pytest", "-q", "tests")
    assert r.returncode == 0, out
    wf = yaml.safe_load((tmp_path / ".github" / "workflows" / "pentimenti.yml").read_text())
    assert wf["jobs"]["pentimenti"]["steps"][-1]["with"]["command"] == "python -m pytest -q tests"


def test_init_finds_the_settings_of_django(tmp_path, project):
    pytest.importorskip("django")
    before = '[tool.pytest.ini_options]\naddopts = "-q"'
    r, out = project({"shop.py": "SECRET_KEY = 'x'\n", "tox.ini": "[testenv]\nsetenv =\n    DJANGO_SETTINGS_MODULE = shop\n", "pyproject.toml": before,
                      "test_it.py": "from django.conf import settings\nassert settings.SECRET_KEY\ndef test_it():\n    pass\n"})
    assert r.returncode == 0 and "DJANGO_SETTINGS_MODULE=shop" in out, out
    assert (tmp_path / "pyproject.toml").read_text() == before + '\n\n[tool.pentimenti]\nenv = { DJANGO_SETTINGS_MODULE = "shop" }\n'


@pytest.mark.parametrize("test, args, said", [
    ("", [], "pytest finds no tests in this project"),
    ("", [], "runs the tests: pentimenti --init -- python -m pytest FOLDER"),
    ("import os\nos.environ['SHOP_KEY']\ndef test_a():\n    pass\n", [], "KeyError: 'SHOP_KEY'"),
    ("import os\nos.environ['SHOP_KEY']\ndef test_a():\n    pass\n", [], "NAME=value pentimenti --init"),
    ("import a_missing_one\ndef test_a():\n    pass\n", [], "Install what is missing"),
    ("def test_a():\n    pass\n", ["--", "nopython", "-m", "pytest"], "cannot run nopython"),
])
def test_init_writes_nothing_when_the_tests_cannot_be_listed(tmp_path, project, test, args, said):
    r, out = project({"test_it.py": test}, *args)
    assert r.returncode == 2 and said in out and "othing was written" in out, out
    assert not (tmp_path / ".github").exists() and not (tmp_path / "pyproject.toml").exists()


def test_init_goes_on_when_only_some_files_cannot_be_read(tmp_path, project):
    r, out = project({"test_a.py": "def test_a():\n    pass\n", "test_b.py": "import a_missing_one\n"})
    assert r.returncode == 0 and "Tests: 1," in out and "1 test file cannot be read" in out and "a_missing_one" in out, out
