"""`pentimenti --init`: finds how the project's tests run, tries it, and writes the workflow that comments on its pull requests.
Nothing is written when the tests cannot be collected, and no file that is there already is replaced."""
import json
import os
import re
import shlex
import subprocess
import sys

from . import config
from .demo import COMMAND

WORKFLOW = os.path.join(".github", "workflows", "pentimenti.yml")
_NEEDS = re.compile(r"(^|/)(requirements([-_.]?(dev|develop|development|tests?|testing|ci))?\.txt|(dev|tests?)[-_]requirements\.txt|"
                    r"requirements/(base|dev|develop|development|local|tests?|testing|ci)\.txt)$")
_PYTEST = re.compile(r"^\s*pytest\b", re.I)


def _toml(folder):
    try:
        with open(os.path.join(folder, config.FILE), "rb") as f:
            return config.tomllib.load(f)
    except (OSError, ValueError):
        return {}


def _with_pytest(groups):
    """The names of the groups of packages that hold pytest, also through a group they include."""
    def holds(name, seen=()):
        return name not in seen and any(
            holds(x.get("include-group"), (*seen, name)) if isinstance(x, dict) else bool(_PYTEST.match(str(x)))
            for x in groups.get(name) or [])
    return [g for g in groups if holds(g)]


def install_steps(root, cwd, tracked, pytest=True):
    """The commands that install the project and what its tests need, as its own files say: (folder, commands, from which file)."""
    at = os.path.normpath(cwd)
    folders = [at]
    while at not in ("", "."):
        at = os.path.dirname(at) or "."
        folders.append(at)
    there = lambda d, f: os.path.normpath(os.path.join(d, f)) in tracked
    for d in folders:
        t = _toml(os.path.join(root, d))
        project, poetry = t.get("project", {}), t.get("tool", {}).get("poetry", {})
        extras, groups = _with_pytest(project.get("optional-dependencies", {})), _with_pytest(t.get("dependency-groups", {}))
        main = any(_PYTEST.match(x) for x in project.get("dependencies", []))
        if there(d, "uv.lock"):
            usual = t.get("tool", {}).get("uv", {}).get("default-groups", ["dev"])
            more = [f"--extra {shlex.quote(e)}" for e in extras] + [f"--group {shlex.quote(g)}" for g in groups if usual != "all" and g not in usual]
            return d, ["pip install uv", " ".join(["uv sync", *more])], "uv.lock"
        if there(d, "poetry.lock"):
            kept = [g for g, x in poetry.get("group", {}).items() if x.get("optional") and any(map(_PYTEST.match, x.get("dependencies", {})))]
            more = [f"--with {shlex.quote(g)}" for g in kept] + [f"--extras {shlex.quote(e)}" for e in extras]
            return d, ["pip install poetry", " ".join(["POETRY_VIRTUALENVS_IN_PROJECT=true poetry install", *more])], "poetry.lock"
        if there(d, "Pipfile"):
            return d, ["pip install pipenv", "PIPENV_VENV_IN_PROJECT=1 pipenv install --dev"], "Pipfile"
        files = sorted((f for f in tracked if _NEEDS.search(f) and os.path.dirname(re.sub(r"requirements/[^/]+$", "requirements", f)) == (d if d != "." else "")),
                       key=lambda f: (len(f), f))
        package = "build-system" in t or bool(project) and t.get("tool", {}).get("uv", {}).get("package") is not False or there(d, "setup.py")
        if package and (extras or groups or main or not files):
            what = "." + (f"[{','.join(extras)}]" if extras else "")
            got = [" ".join(["pip install -e", shlex.quote(what), *(f"--group {shlex.quote(g)}" for g in groups)])]
            source, found = config.FILE if t else "setup.py", extras or groups or main
        elif files:
            got = ["pip install " + " ".join("-r " + shlex.quote(os.path.relpath(f, d)) for f in files)]
            source = " and ".join(files)
            found = any(_PYTEST.match(l) for f in files for l in open(os.path.join(root, f), errors="replace"))
        else:
            continue
        return d, got + (["pip install pytest"] if pytest and not found else []), source
    return ".", ["pip install pytest"] if pytest else [], None


def workflow(python, folder, steps, cwd, command=""):
    """The text of the workflow."""
    where = f"\n        working-directory: {json.dumps(folder)}" if folder != "." else ""
    run = "".join(f"\n      - run: {s}{where}" for s in steps)
    args = (f"\n          args: --cwd {cwd}" if cwd != "." else "") + (f"\n          command: {json.dumps(command)}" if command else "")
    args = "\n        with:" + args if args else ""
    return f"""# Runs the tests on the old and the new version of each pull request, and comments what the app does differently.
# https://github.com/Mic52M/pentimenti
name: pentimenti
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  pentimenti:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v7
        with:
          python-version: "{python}"{run}
      - uses: Mic52M/pentimenti@v0{args}
"""


def collect(cmd, where, env):
    """Asks pytest which tests there are, without running them: (how many, how many files it cannot read, the output)."""
    path = [where] + [p for p in (os.path.join(where, "src"),) if os.path.isdir(p)]
    env = {**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(path + [p for p in [os.environ.get("PYTHONPATH")] if p])}
    try:
        r = subprocess.run([*cmd, "--collect-only", "-p", "no:cacheprovider"], cwd=where, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    except OSError as e:
        return 0, 1, f"Error: cannot run {cmd[0]}: {e.strerror}"
    except subprocess.TimeoutExpired:
        return 0, 1, "Error: pytest did not list the tests within 600s"
    out = r.stdout.decode(errors="replace")
    said, bad = re.findall(r"(\d+)(?:/\d+)? tests? collected", out), re.findall(r"\b(\d+) errors?\b", out)
    n = int(said[-1]) if said else len(re.findall(r"^\S+::", out, re.M)) or sum(map(int, re.findall(r"^\S+\.py: (\d+)$", out, re.M)))
    return n, int(bad[-1]) if bad else int(r.returncode not in (0, 5)), out


def _why(out):
    """The error that stopped pytest, out of all it printed."""
    found = re.findall(r"^E\s+([\w.]+: .+)$", out, re.M)[:1] or re.findall(r"^([\w.]*(?:Error|Exception|Exit|Configured): .+)$", out, re.M)[-1:]
    return found[0].strip() if found else out[-1500:].strip()


def run(root, cwd, conf, cmd, typed, settings, hint, tracked, say):
    """Writes what is missing. `settings` finds the project's Django settings, `hint` says what to do about a failure."""
    where, env, table = os.path.join(root, cwd), {}, ""
    django = any(c.endswith("manage.py") for c in cmd)
    near = os.path.relpath(cmd[0], os.path.realpath(root)) if os.sep in cmd[0] else cmd[0]
    shown = cmd[0] if near.startswith("..") else near
    if django:
        say(f"Tests: {' '.join([shown, *cmd[1:]])} (not tried: Django does not list its tests without running them)")
    else:
        n, bad, out = collect(cmd, where, {})
        name = "DJANGO_SETTINGS_MODULE"
        if bad and name in out and name not in os.environ and settings():
            again = collect(cmd, where, {name: settings()})
            if again[0] > n:
                env, (n, bad, out) = {name: settings()}, again
        if not n and not bad:
            return (f"pytest finds no tests in {'this project' if cwd == '.' else cwd}, so nothing was written. Run it from the folder of the app, "
                    f"or give the command that runs the tests: {COMMAND} --init -- python -m pytest FOLDER")
        again = f"{' '.join([shown, *cmd[1:]])} --collect-only"
        if not n:
            why = _why(out)
            if out == why:              # pytest did not even start
                return f"{why.removeprefix('Error: ')}. Nothing was written"
            return f"pytest cannot list the project's tests, so nothing was written:\n{why}" + (hint(out) or f"\nThe whole output: {again}" + (
                f"\nInstall what is missing where the tests run ({shown}), and try again" if "ModuleNotFoundError" in why else
                f"\nIf the tests need a variable, set it and try again: NAME=value {COMMAND} --init"
                "\nTo keep it for everyone, in pyproject.toml:\n[tool.pentimenti]\nenv = { NAME = \"value\" }"))
        say(f"Tests: {n}, listed with {' '.join([shown, *cmd[1:]])}")
        if bad:
            say(f"{bad} test file{'s' * (bad > 1)} cannot be read and will not be compared: {_why(out)} (all of them: {again})")
    wrote = []
    if env:
        table = f"[tool.pentimenti]\nenv = {{ {', '.join(f'{k} = {json.dumps(v)}' for k, v in env.items())} }}\n"
        if conf:
            say(f"Add to [tool.pentimenti], which {config.FILE} already has: {table.splitlines()[1]}")
        else:
            at = os.path.join(where if os.path.isfile(os.path.join(where, config.FILE)) or not os.path.isfile(os.path.join(root, config.FILE)) else root, config.FILE)
            old = open(at, encoding="utf8").read() if os.path.isfile(at) else ""
            new = old + ("" if not old else "\n" if old.endswith("\n") else "\n\n") + table
            config.table(new)           # it must still load
            with open(at, "w", encoding="utf8") as f:
                f.write(new)
            wrote.append((os.path.relpath(at, root), "the variable the tests need: " + ", ".join(f"{k}={v}" for k, v in env.items())))
    target, notes = os.path.join(root, WORKFLOW), []
    folder, steps, source = install_steps(root, cwd, tracked, not django)
    if os.path.lexists(target):
        say(f"{WORKFLOW} is already there, and was left as it is")
    elif " " in cwd:
        say(f"No workflow was written: the GitHub Action does not take a folder with a space in its name ({cwd})")
    else:
        version = subprocess.run([cmd[0], "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], capture_output=True, text=True).stdout.strip()
        # A command that was typed is the workflow's too, with the interpreter that has the packages there
        theirs = os.path.normpath(os.path.join(folder, ".venv/bin/python")) if source in ("uv.lock", "poetry.lock", "Pipfile") else "python"
        command = " ".join([theirs if re.match(r"(python|pypy)[\d.]*$", os.path.basename(cmd[0])) else cmd[0], *cmd[1:]]) if typed else ""
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf8") as f:
            f.write(workflow(version or "%d.%d" % sys.version_info[:2], folder, steps, cwd, command))
        wrote.append((WORKFLOW, "comments on each pull request what it makes the app do differently"))
        notes.append(f"Check how it installs the project, read from {source}: {', then '.join(f'`{s}`' for s in steps)}" if source else
                     "Add the step that installs the project's packages: no file here says which they are")
        texts = {f: open(os.path.join(root, f), errors="replace").read() for f in sorted(tracked)
                 if re.match(r"\.github/workflows/[^/]+\.ya?ml$", f) and os.path.isfile(os.path.join(root, f))}
        theirs = sorted((f for f, t in texts.items() if re.search(r"\bpytest\b|manage\.py test|\btox\b", t)),
                        key=lambda f: ("pull_request" not in texts[f], "test" not in f, len(f)))
        if theirs:
            notes.append(f"If the tests need services, variables or system packages, copy them from {theirs[0]}, which runs them already")
    for f, what in wrote:
        say(f"Written: {f}, {what}")
    for n in notes:
        say(n)
    say(f"Now try it here, on your last commit: {COMMAND} HEAD~1 HEAD")
    return None
