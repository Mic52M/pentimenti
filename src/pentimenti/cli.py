"""Command line: prepare the two versions, run them, compare."""
import argparse
import ast
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from . import __version__, cache, config, demo, freshdb
from .compare import _reason, compare
from .select import changed_functions, hunks, pick
from .report import render

INJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_inject")
TEST = re.compile(r"(^|/)(tests?|testing)/|(^|/)(test_[^/]*|[^/]*_test|tests|conftest)\.py$")


class Stop(Exception):
    pass


def git(*args, cwd=None, check=True, data=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, input=data)
    if check and r.returncode:
        raise Stop(f"git {' '.join(args[:3])}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def lines(b):
    return [x for x in b.decode(errors="surrogateescape").split("\0") if x]


class Versions:
    """Checks out one version at a time, always at the same path, so paths never differ."""

    def __init__(self, root, base, head, tests, scenarios, copy):
        self.root, self.base, self.head = root, base, head
        self.tests, self.scenarios, self.copy = tests, scenarios, copy
        # The same path on every invocation for a repository: paths end up in what is recorded, and base runs
        # kept from an earlier invocation are compared with a head run of this one.
        # realpath: on macOS the temporary folder is behind a symlink, and paths are compared
        self.tmp = os.path.join(os.path.realpath(tempfile.gettempdir()),
                                "pentimenti-" + hashlib.sha1(os.path.realpath(root).encode()).hexdigest()[:12])
        # A temporary folder of its own for each run, always at the same path: what one run leaves there (beets, a folder that
        # its tests share) would change what the next one finds. A short name: a Unix socket's path holds 104 characters,
        # and on macOS half of them are gone before it.
        self.temp = os.path.join(os.path.dirname(self.tmp), "pt-" + self.tmp[-8:])
        self._lock = None
        try:
            import fcntl
            self._lock = open(self.tmp + ".lock", "w")
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError:
            raise Stop("another pentimenti is running on this repository: two runs at once would share its files")
        git("worktree", "remove", "--force", "--force", os.path.join(self.tmp, "tree"), cwd=root, check=False)
        shutil.rmtree(self.tmp, ignore_errors=True)     # left by a run that was killed
        try:
            os.mkdir(self.tmp, 0o700)       # it holds the project, --copy .env included, and what its tests exchange
        except FileExistsError:
            raise Stop(f"{self.tmp} is left from another run and cannot be removed: remove it and try again")
        self.tree = os.path.join(self.tmp, "tree")

    def empty_temp(self):
        shutil.rmtree(self.temp, ignore_errors=True)
        try:
            os.mkdir(self.temp, 0o700)
        except FileExistsError:
            raise Stop(f"{self.temp} is left from another run and cannot be removed: remove it and try again")

    def files(self, rev):
        if rev is None:
            return [f for f in lines(git("ls-files", "-z", "-co", "--exclude-standard", cwd=self.root))
                    if os.path.lexists(os.path.join(self.root, f))]
        return lines(git("ls-tree", "-r", "-z", "--name-only", rev, cwd=self.root))

    def prepare(self, rev):
        self.drop()
        git("worktree", "add", "-q", "--detach", "--force", self.tree, rev or "HEAD", cwd=self.root)
        if rev is None:
            self._copy_tests_or_all(None, lambda f: True)
        other = self.base if self.tests == "base" else self.head
        if other != rev:
            self._copy_tests_or_all(other, TEST.search)
        for f in self.copy + self.scenarios:
            self._put(f, os.path.join(self.root, f))

    def _copy_tests_or_all(self, rev, want):
        wanted = {f for f in self.files(rev) if want(f)}
        for f in self._tracked():
            if want(f) and f not in wanted:
                os.unlink(os.path.join(self.tree, f))
        if rev is None:
            for f in wanted:
                self._put(f, os.path.join(self.root, f))
        elif wanted:
            git("checkout", "-q", rev, "--pathspec-from-file=-", "--pathspec-file-nul", cwd=self.tree,
                data="\0".join(":(literal)" + f for f in sorted(wanted)).encode(errors="surrogateescape"))

    def _tracked(self):
        return [f for f in lines(git("ls-files", "-z", cwd=self.tree)) if os.path.lexists(os.path.join(self.tree, f))]

    def _put(self, rel, src):
        dst = os.path.join(self.tree, rel)
        if os.path.isdir(src) and not os.path.islink(src):
            if not os.path.isdir(dst):
                shutil.copytree(src, dst, symlinks=True)
            return
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.lexists(dst):
            os.unlink(dst)
        shutil.copy2(src, dst, follow_symlinks=False)

    def drop(self):
        if os.path.exists(self.tree):
            git("worktree", "remove", "--force", "--force", self.tree, cwd=self.root, check=False)
            shutil.rmtree(self.tree, ignore_errors=True)

    def close(self):
        self.drop()
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.temp, ignore_errors=True)
        git("worktree", "prune", cwd=self.root, check=False)
        if self._lock:
            try:
                os.unlink(self.tmp + ".lock")
            except OSError:
                pass
            self._lock.close()


def recorder_version():
    """What the runs depend on in pentimenti itself: a base run kept from another version is not reused."""
    h = hashlib.sha1(__version__.encode())
    for f in [os.path.abspath(__file__)] + [os.path.join(INJECT, f) for f in sorted(os.listdir(INJECT)) if f.endswith(".py")]:
        h.update(open(f, "rb").read())
    return h.hexdigest()


def _content(path):
    h = hashlib.sha1()
    for dirpath, dirs, files in os.walk(path) if os.path.isdir(path) else [("", [], [path])]:
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(dirpath, f)
            h.update(p.encode(errors="surrogateescape"))
            try:
                h.update(open(p, "rb").read())
            except OSError:
                pass
    return h.hexdigest()


def tests_used(v, head):
    """What the base runs take from outside the base commit: head's tests (with --tests head), scenarios, copies."""
    parts = [(f, _content(os.path.join(v.root, f))) for f in v.copy + v.scenarios]
    if v.tests == "head":
        if head:
            listing = git("ls-tree", "-r", "-z", head, cwd=v.root).decode(errors="surrogateescape").split("\0")
            parts += sorted(l for l in listing if l and TEST.search(l.split("\t", 1)[-1]))
        else:
            parts += [(f, _content(os.path.join(v.root, f))) for f in sorted(v.files(None)) if TEST.search(f)]
    return parts


def _text_in(v, f, rev):
    """The text of a file in a version (None: the working files), or None if it has none there."""
    if rev is None:
        try:
            return open(os.path.join(v.root, f), encoding="utf8").read()
        except (OSError, UnicodeDecodeError):
            return None
    r = subprocess.run(["git", "show", f"{rev}:{f}"], cwd=v.root, capture_output=True)
    return r.stdout.decode(errors="replace") if r.returncode == 0 else None


def _only_our_table(v, f, base, head):
    """The change to a pyproject.toml touches [tool.pentimenti] alone: neither the app nor its packages change."""
    return os.path.basename(f) == config.FILE and config.others(_text_in(v, f, base)) == config.others(_text_in(v, f, head))


def functions_changed(v, base, head):
    """The functions whose body the change edits, or why every test must run."""
    args = ["diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base] + ([head] if head else [])
    changes = hunks(git(*args, cwd=v.root).decode(errors="replace"))
    names = lines(git("diff", "--name-only", "-z", "--no-renames", base, *([head] if head else []), cwd=v.root))
    if head is None:
        tracked = set(lines(git("ls-files", "-z", cwd=v.root)))
        names += [f for f in v.files(None) if f not in tracked]
    for f in names:
        changes.setdefault(f, [(0, 0, 1, 1)])      # no hunk: a new, binary or mode-only change
    if v.tests == "base":
        # Both versions run base's tests: what the change does to them never runs.
        changes = {f: h for f, h in changes.items() if not TEST.search(f)}
    changes = {f: h for f, h in changes.items() if not _only_our_table(v, f, base, head)}
    if not changes:
        return set(), "the two versions do not differ"
    return changed_functions(changes, lambda f, side: _text_in(v, f, base if side == "base" else head))


DEPS = re.compile(r"(^|/)(pyproject\.toml|setup\.(py|cfg)|requirements[^/]*\.(txt|in)|[^/]*\.lock|Pipfile|constraints[^/]*\.txt)$")


def changed_deps(v, base, head):
    """Dependency files that differ: both versions still run with the packages installed here."""
    names = lines(git("diff", "--name-only", "-z", "--no-renames", base, *([head] if head else []), cwd=v.root))
    if head is None:
        tracked = set(lines(git("ls-files", "-z", cwd=v.root)))
        names += [f for f in v.files(None) if f not in tracked]
    return sorted({f for f in names if DEPS.search(f) and not _only_our_table(v, f, base, head)})


def added_tests(v, base, head):
    """(file, function) for each test function the change adds."""
    args = ["diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base] + ([head] if head else [])
    out, cur = set(), None
    for l in git(*args, "--", "*.py", cwd=v.root).decode(errors="replace").splitlines():
        if l.startswith("+++ "):
            cur = l[6:] if l.startswith("+++ b/") and TEST.search(l[6:]) else None
        m = re.match(r"^\+\s*(?:async\s+)?def\s+(test\w*)", l)
        if m and cur:
            out.add((cur, m[1]))
    old = {}                                            # a test already in the file is changed, not added
    for f in {f for f, _ in out}:
        src = git("show", f"{base}:{f}", cwd=v.root, check=False).decode(errors="replace")   # empty if new
        old[f] = set(re.findall(r"^\s*(?:async\s+)?def\s+(test\w*)", src, re.M))
    out = {(f, n) for f, n in out if n not in old[f]}
    if head is None:
        tracked = set(lines(git("ls-files", "-z", cwd=v.root)))
        for f in v.files(None):
            if f.endswith(".py") and f not in tracked and TEST.search(f):
                try:
                    src = open(os.path.join(v.root, f)).read()
                except OSError:
                    continue
                out |= {(f, n) for n in re.findall(r"^\s*(?:async\s+)?def\s+(test\w*)", src, re.M)}
    return out


def only_on_head(root, cwd, arg, base, head):
    """Whether a command argument names a file the change adds."""
    path = arg.split("::")[0]
    if not path.endswith(".py") and os.sep not in path:
        return False
    f = os.path.relpath(os.path.join(cwd, path), root).replace(os.sep, "/")
    if f.startswith("../"):
        return False
    on = lambda rev: subprocess.run(["git", "cat-file", "-e", f"{rev}:{f}"], cwd=root, capture_output=True).returncode == 0
    return not on(base) and (on(head) if head else os.path.exists(os.path.join(root, f)))


def weak_tests(base_runs, head_runs, added):
    """Added tests that pass on both versions. A parametrized case is weak only if every case of its
    function passes on base: when some fail, the function tests the change and the others are its edge cases."""
    fn = lambda k: re.sub(r"\[.*\]$", "", k)
    tests_change = {fn(k) for k, d in base_runs.items() if not d["ok"] and is_added(k, added)}
    return sorted(k for k, d in base_runs.items() if d["ok"] and head_runs.get(k, {}).get("ok")
                  and is_added(k, added) and fn(k) not in tests_change)


def is_added(name, added):
    """Whether a scenario name (pytest node id or Django dotted name) is one of the added tests."""
    if "::" in name:                                    # pytest: path/to/test_x.py::Class::test_y[param]
        where, last = name.split("::", 1)[0], re.sub(r"\[.*\]$", "", name.rsplit("::", 1)[-1])
        return any(fn == last and ("/" + f).endswith("/" + where) for f, fn in added)
    last = name.rsplit(".", 1)[-1]                      # Django: package.tests.test_x.Class.test_y
    return any(fn == last and any(name.startswith(m + ".") for m in _suffixes(f[:-3].split("/"))) for f, fn in added)


def _suffixes(parts):
    return [".".join(parts[i:]) for i in range(len(parts))]


DOCS = re.compile(r"\.(md|rst|txt|adoc)$|(^|/)(LICENSE|AUTHORS|CHANGELOG|CHANGES|NEWS)[^/]*$", re.I)


def changed_files(v, base, head):
    """Files the change touches, other than tests, scenarios, documentation and dependency files."""
    names = lines(git("diff", "--name-only", "-z", "--no-renames", "--diff-filter=d", base, *([head] if head else []),
                      cwd=v.root))
    if head is None:
        tracked = set(lines(git("ls-files", "-z", cwd=v.root)))
        names += [f for f in v.files(None) if f not in tracked]
    return sorted({f for f in names if not TEST.search(f) and not DOCS.search(f) and not DEPS.search(f)
                   and f not in v.scenarios and f not in v.copy})


def _code_lines(src):
    """Lines that hold code Python runs: `if (` alone on a line holds none and never reports running."""
    found, todo = set(), [compile(src, "<changed>", "exec")]
    while todo:
        c = todo.pop()
        found.update(n for _, _, n in c.co_lines() if n)
        todo.extend(k for k in c.co_consts if hasattr(k, "co_lines"))
    return found


def watched_statements(src, tree, wanted):
    """For each statement inside a function whose first lines changed, the first of them that holds code."""
    code, keep = _code_lines(src), set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for s in ast.walk(fn):
                if s is fn or not isinstance(s, ast.stmt) or isinstance(s, (ast.Global, ast.Nonlocal)):
                    continue
                if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
                    continue            # docstring
                if isinstance(s, ast.Try) or type(s).__name__ == "TryStar":
                    continue
                head_end = s.body[0].lineno - 1 if getattr(s, "body", None) and isinstance(s.body, list) else s.end_lineno
                head = range(s.lineno, max(s.lineno, head_end) + 1)
                if wanted & set(head):
                    keep.add(next((n for n in head if n in code), s.lineno))
    return keep


def changed_lines(v, base, head):
    """Changed lines of head that sit inside a function and start a statement, and the files that do not parse."""
    args = ["diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base] + ([head] if head else [])
    out, cur = {}, None
    for l in git(*args, "--", "*.py", cwd=v.root).decode(errors="replace").splitlines():
        if l.startswith("+++ "):
            cur = l[6:] if l.startswith("+++ b/") else None
        m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", l)
        if m and cur and not TEST.search(cur):
            a, k = int(m[1]), int(m[2] or 1)
            out.setdefault(cur, set()).update(range(a, a + k))
    if head is None:
        tracked = set(lines(git("ls-files", "-z", cwd=v.root)))
        for f in v.files(None):
            if f.endswith(".py") and f not in tracked and not TEST.search(f) and f not in v.scenarios:
                out[f] = set(range(1, 100_000))
    result, unread = {}, []
    for f, wanted in out.items():
        try:
            src = open(os.path.join(v.root, f)).read() if head is None else git("show", f"{head}:{f}", cwd=v.root).decode()
            tree = ast.parse(src)
        except SyntaxError:
            unread.append(f)
            continue
        except (Stop, OSError, UnicodeDecodeError):
            continue
        keep = watched_statements(src, tree, wanted)
        if keep:
            result[f] = sorted(keep)
    return result, unread


def detect(root, cwd):
    """The command that runs the tests, when the user gives none."""
    where = os.path.join(root, cwd)
    cfg = "".join(open(os.path.join(where, f), errors="replace").read() for f in
                  ("pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini") if os.path.isfile(os.path.join(where, f)))
    if os.path.isfile(os.path.join(where, "manage.py")) and "pytest" not in cfg:
        return [sys.executable, "manage.py", "test", "--noinput"]
    return [sys.executable, "-m", "pytest", "-q"]


_TOOLS = re.compile(r"(^|/)(\.?venv|env|node_modules|__pycache__|\.tox|\.nox|\.git|\.idea|\.vscode|build|dist|htmlcov|\.coverage[^/]*|"
                    r"\.DS_Store|[^/]*\.egg-info|\.[a-z_]+_cache|[^/]*\.(?:pyc|log))/?$")


def _first_steps(v, cmd, code, log):
    """What to do when no test ran, for the reasons a first run meets most often."""
    m = re.search(r"No module named '?(pytest|django)\b", log)
    if m:
        return (f"\n{m[1]} is not installed for {cmd[0]}, the Python that runs pentimenti. Install pentimenti in the project's own "
                "environment, or give the command that runs your tests: pentimenti -- .venv/bin/python -m pytest")
    if code == 5 and any("pytest" in c for c in cmd):       # pytest found no tests
        new = [f for f in lines(git("ls-files", "-z", "--others", "--exclude-standard", cwd=v.root, check=False))
               if re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", f)]
        if new and v.tests == "base":
            return (f"\nThe old version has no tests. Run the ones not committed yet on both versions: pentimenti -s {new[0]}")
        return ("\npytest found no tests. Give a file that uses the code you changed: pentimenti -s FILE\n"
                "or the command that runs your tests: pentimenti -- python -m pytest FOLDER")
    return ""


def _left_out(v):
    """The ignored files of the project that the copy lacks: often what a command that cannot start is missing."""
    found = lines(git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", cwd=v.root, check=False))
    found = [f for f in found if not _TOOLS.search(f) and f.rstrip("/") not in map(os.path.normpath, v.copy)]
    if not found:
        return ""
    return ("\nThe tests run in a copy of the repository, which leaves out what git ignores. Here that is: "
            + ", ".join(found[:8]) + (f" and {len(found) - 8} more" if len(found) > 8 else "")
            + ".\nIf the tests need one of them, add for example: --copy " + found[0].rstrip("/"))


def run(v, cwd, cmd, out, seed, clock, watch, timeout, verbose, extra=None, allow_empty=False):
    os.makedirs(out)
    where = os.path.join(v.tree, cwd)
    v.empty_temp()
    path = [INJECT, where] + [p for p in (os.path.join(where, "src"),) if os.path.isdir(p)]
    # Run from inside a test, the tests observed are not themselves in one of its workers
    outer = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_XDIST_", "PYTEST_CURRENT_TEST"))}
    env = {**outer, "PENTIMENTI_OUT": out, "PENTIMENTI_SEED": seed, "PENTIMENTI_CLOCK": str(clock), "PYTHONHASHSEED": "0",
           "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": v.temp,
           "PYTHONPATH": os.pathsep.join(path + [p for p in [os.environ.get("PYTHONPATH")] if p]),
           "PYTEST_PLUGINS": ",".join(p for p in [os.environ.get("PYTEST_PLUGINS"), "pentimenti_pytest"] if p)}
    if watch:
        env["PENTIMENTI_WATCH"] = watch
    env["PENTIMENTI_ROOT"] = v.tree
    env.update(extra or {})
    log = out + ".log"
    with open(log, "wb") as f:
        try:
            r = subprocess.run(cmd, cwd=where, env=env, stdin=subprocess.DEVNULL,
                               stdout=None if verbose else f, stderr=None if verbose else f, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Stop(f"the command did not finish within {timeout}s")
        except OSError as e:
            raise Stop(f"cannot run {cmd[0]}: {e}")
    data, clash = {}, 0
    for p in sorted(glob.glob(os.path.join(out, "*.jsonl"))):
        for l in open(p, encoding="utf8"):
            d = json.loads(l.replace(v.temp, os.path.dirname(v.temp)))     # as if it were the one it stands in for
            clash += d["scenario"] in data
            data[d["scenario"]] = d
    saved = glob.glob(os.path.join(out, "*.lines"))
    hits = {(f, n) for p in saved for f, n in json.load(open(p))} if saved else None
    if not saved and watch:
        why = [open(p, errors="replace").read() for p in sorted(glob.glob(os.path.join(out, "*.nolines")))]
        hits = why[0] if why else "the head run saved no record of which lines ran"
    if not data and not allow_empty:
        tail = "" if verbose else open(log, errors="replace").read()[-1500:]
        raise Stop(f"no test ran (exit code {r.returncode}). Output:\n{tail}"
                   + (_first_steps(v, cmd, r.returncode, tail) or _left_out(v)))
    calls = {}
    for p in glob.glob(os.path.join(out, "*.calls")):
        for l in open(p, encoding="utf8"):
            name, why = json.loads(l)
            calls[name] = why if calls.get(name) != "" else ""      # "" is watched
    meta = {"calls": calls, "env": next((open(p, errors="replace").read() for p in sorted(glob.glob(os.path.join(out, "*.env")))), None),
            "map": merge_maps(glob.glob(os.path.join(out, "*.map"))),
            "nomap": next((open(p, errors="replace").read() for p in glob.glob(os.path.join(out, "*.nomap"))), None),
            "autovacuum": any(open(p, errors="replace").read().strip() == "on" for p in glob.glob(os.path.join(out, "*.pg")))}
    if meta["map"] is not None:
        meta["map"]["all"] = sorted(data)
    return data, hits, open(log, errors="replace").read() if not verbose else "", meta


def merge_maps(paths):
    """One map from the maps of each process of a run (test runners may fork workers)."""
    if not paths:
        return None
    names, index, scenarios, outside = [], {}, {}, set()
    for p in paths:
        try:
            m = json.load(open(p))
        except ValueError:
            continue
        local = [index.setdefault(n, len(index)) for n in m["names"]]
        for s, used in m["scenarios"].items():
            scenarios.setdefault(s, set()).update(local[i] for i in used)
        outside.update(local[i] for i in m["outside"])
    names = sorted(index, key=index.get)
    return {"names": names, "scenarios": {s: sorted(u) for s, u in scenarios.items()}, "outside": sorted(outside)}


def _keep(folder, runs):
    """One file per run, with a scenario on each line, for this user only."""
    os.makedirs(folder, 0o700)
    for n, scenarios in enumerate(runs):
        os.mkdir(os.path.join(folder, f"run{n}"))
        with open(os.path.join(folder, f"run{n}", "all.jsonl"), "w", encoding="utf8") as f:
            f.writelines(json.dumps({"scenario": k, **d}, ensure_ascii=False) + "\n" for k, d in scenarios.items())


def _rules(root, base, head, folder, conf, notes):
    """The ignore rules of the old version: were they the new one's, a change could hide itself. Says what the change does to
    the table."""
    if folder is None:
        return []               # no table here, or --no-config
    path = os.path.relpath(os.path.join(folder, config.FILE), os.path.realpath(root))

    def of(rev):
        text = git("show", f"{rev}:{path}", cwd=root, check=False).decode(errors="replace")
        try:
            return config.table(text, path) or {}
        except config.Bad:
            return {}           # an old version may hold a mistake: the one in use was checked

    old, new = of(base), of(head) if head else conf
    rules = lambda t: t.get("ignore", [])
    if rules(old) != rules(new):
        notes.append(f"the change edits the ignore rules of {path}. The old version's were used, so that a change cannot hide itself.")
    edited = sorted(k for k in old.keys() | new.keys() if k != "ignore" and old.get(k) != new.get(k)) if old else []
    if edited:
        notes.append(f"the change edits {', '.join(edited)} in [tool.pentimenti] of {path}, which says how this check runs.")
    return rules(old)


def _unwatched(asked, base, head):
    """What `watch` names and was not recorded, with the reason."""
    out = []
    for w in asked:
        b, h = base.get(w, "its module was not imported"), head.get(w, "its module was not imported")
        if b and h:
            out.append(f"{w} was not watched: {h}.")
        elif b or h:
            out.append(f"{w} was watched on {'head' if b else 'base'} only: on {'base' if b else 'head'}, {b or h}.")
    return out


def _works(run):
    """False when every test fails: a service that is down, a wrong setting. Such a run is not kept, so the next one,
    with that put right, starts afresh."""
    return any(d["ok"] for d in run[0].values())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    p = argparse.ArgumentParser(prog="pentimenti", description="Show what a change makes your app do differently.",
                                usage="pentimenti [BASE] [HEAD] [options] [-- COMMAND]")
    p.add_argument("base", nargs="?", help="version to compare against (default: HEAD)")
    p.add_argument("head", nargs="?", help="version to check (default: your working files, uncommitted changes included)")
    p.add_argument("-s", "--scenario", action="append", default=[], metavar="FILE",
                   help="test file to run on both versions instead of the whole suite; repeatable")
    p.add_argument("--tests", choices=["base", "head"], help="whose tests to run (default: base, or head with --scenario)")
    p.add_argument("--copy", action="append", default=[], metavar="PATH", help="ignored file the app needs, such as .env")
    p.add_argument("--cwd", help="folder of the app inside the repository")
    p.add_argument("--json", metavar="FILE", help="also write the full result as JSON")
    p.add_argument("--markdown", action="store_true", help="print Markdown, for a pull request comment")
    p.add_argument("--limit", type=int, help="changes shown per section (default: 12)")
    p.add_argument("--timeout", type=int, help="seconds allowed for each run (default: 1800)")
    p.add_argument("--fail-on-change", action="store_true", help="exit with 1 when behaviour changed")
    p.add_argument("--fail-on-risk", action="store_true",
                   help="exit with 1 when the report lists a risk (a route open without credentials, a new host, ...)")
    p.add_argument("--confirm", action="store_true",
                   help="when something changed, run head once more and count only the changes that show again")
    p.add_argument("--all-tests", action="store_true",
                   help="run every test, not only those that reach the functions the change edits")
    p.add_argument("--no-cache", action="store_true", help="run base again even if an earlier run of it was kept")
    p.add_argument("--keep-recordings", metavar="FOLDER",
                   help="save what the runs recorded in a new folder; it holds what the tests send and receive")
    p.add_argument("--fresh-db", action="append", default=[], metavar="URL",
                   help="PostgreSQL database the tests use, emptied before each run (postgresql://user:password@host/name). "
                        "pentimenti creates it, and refuses one it did not create; repeatable")
    p.add_argument("--watch", action="append", default=[], metavar="MODULE:FUNCTION",
                   help="also record the calls to this function, such as billing.gateway:Gateway.charge; repeatable")
    p.add_argument("--no-config", action="store_true", help="leave out [tool.pentimenti] of pyproject.toml")
    p.add_argument("--demo", action="store_true", help="show what pentimenti does, on a small app made for it")
    p.add_argument("--verbose", action="store_true", help="show the output of the tests")
    p.add_argument("--version", action="version", version=__version__)
    o = p.parse_args(argv)
    if o.demo:
        return demo.run(main)
    v = None
    say = lambda s: print(s, file=sys.stderr, flush=True)
    try:
        here = os.getcwd()
        root = git("rev-parse", "--show-toplevel", check=False).decode().strip()
        if not root:
            raise Stop("this folder is not in a git repository. pentimenti compares two versions of a project kept in git: "
                       "run it from inside one")
        rel = lambda f: os.path.relpath(os.path.realpath(f), os.path.realpath(root))
        folder, conf = (None, {}) if o.no_config else config.find(here, root)
        notes = []
        if conf:
            for k in ("base", "tests", "limit", "timeout"):         # what is typed wins over what the project keeps
                if k in conf and getattr(o, k) is None:
                    setattr(o, k, conf[k])
            if o.cwd is None:
                o.cwd = os.path.join(folder, conf.get("cwd", "."))
            for f in conf.get("copy", []):
                if os.path.exists(os.path.join(folder, f)):
                    o.copy.append(os.path.join(folder, f))
                else:
                    notes.append(f"{f}, which {config.FILE} says to copy, is not here.")
            o.fresh_db += [u for u in conf.get("fresh-db", []) if u not in o.fresh_db]
            o.watch += [w for w in conf.get("watch", []) if w not in o.watch]
            o.confirm, o.all_tests = o.confirm or conf.get("confirm", False), o.all_tests or conf.get("all-tests", False)
            o.fail_on_risk, o.fail_on_change = o.fail_on_risk or "risk" in conf["fail-on"], o.fail_on_change or "change" in conf["fail-on"]
            cmd = cmd or config.command(conf, folder)
        for k, usual in (("base", "HEAD"), ("cwd", "."), ("limit", 12), ("timeout", 1800)):
            if getattr(o, k) is None:
                setattr(o, k, usual)
        for w in o.watch:
            if not re.fullmatch(r"[\w.]+:[\w.]+", w):
                raise Stop(f"--watch takes module:function or module:Class.method, not {w!r}")
        cwd = rel(os.path.join(here, o.cwd))
        for f in o.scenario + o.copy:
            if not os.path.exists(f):
                raise Stop(f"{f} does not exist")
        if o.keep_recordings and os.path.lexists(o.keep_recordings):
            raise Stop(f"{o.keep_recordings} already exists: name a new folder for the recordings")
        resolve = lambda r: git("rev-parse", "--verify", "--quiet", r + "^{commit}", check=False).decode().strip()
        base, head = resolve(o.base), resolve(o.head) if o.head else None
        if not base or (o.head and not head):
            if not resolve("HEAD"):
                raise Stop("this repository has no commits yet, so there is no old version to compare with")
            raise Stop(f"unknown version: {o.head if base else o.base}")
        if not head and not o.scenario and not git("status", "--porcelain", cwd=root) and base == resolve("HEAD"):
            say("Note: there are no uncommitted changes, so the two versions are the same. "
                "To see what a branch changes, name the version it started from: pentimenti main")
        rules = _rules(root, base, head, folder, conf, notes)
        scen = [rel(f) for f in o.scenario]
        v = Versions(root, base, head, o.tests or ("head" if scen else "base"), scen, [rel(f) for f in o.copy])
        cmd = cmd or detect(root, cwd)
        if os.sep in cmd[0] and os.path.exists(os.path.join(here, cmd[0])):
            cmd[0] = os.path.abspath(os.path.join(here, cmd[0]))
        django = any(c.endswith("manage.py") for c in cmd)
        for f in scen:
            f = os.path.relpath(f, cwd)
            cmd.append(f[:-3].replace(os.sep, ".") if django else f)
        watch, unread = changed_lines(v, base, head)
        wfile = os.path.join(v.tmp, "watch.json")
        json.dump(watch, open(wfile, "w"))
        clock = int(time.time()) // 86400 * 86400 + 36000     # today, 10:00 UTC
        for url in o.fresh_db:
            freshdb.name(url)

        def go(label, rev, seed, w, extra=None, n=0):
            say(f"{label}")
            v.prepare(rev)
            for url in o.fresh_db:
                freshdb.empty(url)
            try:
                # The second base run starts ten seconds later, so that what depends on the clock shows that it does.
                # One second would not do: a test a second faster gives the same second, and the value looks fixed.
                return run(v, cwd, list(cmd), os.path.join(v.tmp, f"run{n}"), seed, clock + 10 * (seed == "2"), w, o.timeout, o.verbose,
                           {**(extra or {}), **({"PENTIMENTI_CALLS": json.dumps(o.watch)} if o.watch else {})}, allow_empty=bool(extra and "PENTIMENTI_SKIP" in extra))
            except Stop as e:
                new = [a for a in cmd[1:] if rev == base and v.tests == "base" and only_on_head(root, cwd, a, base, head)]
                if not new:
                    raise
                raise Stop(f"no test ran on base: {', '.join(new)} does not exist on base (the change adds it). "
                           "Add --tests head to run the new tests on both versions.") from e

        use_cache, choose = not o.no_cache, not o.all_tests and not scen
        kmap = cache.key("map", recorder_version(), base, cwd, cmd, v.tests, tests_used(v, head), o.fresh_db, *([o.watch] if o.watch else []))
        functions, why = functions_changed(v, base, head) if choose else (set(), None)
        kept_map = cache.load(kmap) if use_cache and choose else None
        test_map = kept_map
        first = None            # a base run with every test, made to learn which tests reach which functions
        if choose and why is None and test_map is None:
            # With seed 2: when every test runs after all, it is the second base run. Watching which functions
            # start can change what a program does (timing), so it must never be the run head is compared with.
            first = go("[map] running base once with every test, to learn which tests reach which functions",
                       base, "2", None, {"PENTIMENTI_MAP": "1"}, n=9)
            test_map = first[3]["map"]
            if test_map is None:
                why = first[3]["nomap"] or "the run saved no map of which tests reach which functions"
            elif not _works(first):
                why = "every test fails on base, so which functions they reach is not known"
            elif use_cache:
                cache.save(kmap, test_map)
        skip, selection = None, None
        if choose and why is None:
            picked, why = pick(test_map, functions)
            total = len(test_map["all"])
            if picked is not None and len(picked) <= 0.6 * total:
                skip = sorted(set(test_map["all"]) - picked)
                selection = dict(ran=len(picked), of=total)
            elif picked is not None:
                why = f"{len(picked)} of {total} tests reach the change"
        if choose and selection is None:
            selection = dict(why=why)
        extra = {}
        if skip is not None:
            sfile = os.path.join(v.tmp, "skip.txt")
            open(sfile, "w", encoding="utf8").write("\n".join(skip))
            extra["PENTIMENTI_SKIP"] = sfile
        kbase = cache.key("base", kmap, skip, clock, cache.env_key())
        kept = cache.load(kbase) if use_cache else None

        def base_runs():
            one = go("[1/3] running base", base, "1", None, extra, n=0)
            if first is not None and skip is None:
                two = first
            else:
                # Every test runs: learn the map on the way, for the next change on this base.
                learn = use_cache and choose and kept_map is None and first is None and skip is None
                two = go("[2/3] running base again, to learn what varies by itself", base, "2", None,
                         {**extra, **({"PENTIMENTI_MAP": "1"} if learn else {})}, n=1)
                if learn and two[3]["map"] is not None and _works(two):
                    cache.save(kmap, two[3]["map"])
            if use_cache and _works(one) and _works(two):
                cache.save(kbase, {"runs": [one[0], two[0]], "env": one[3]["env"], "calls": one[3]["calls"], "at": cache.now()})
            return [one, two]

        if kept:
            reused = cache.age(cache.now() - kept["at"])
            say(f"[1-2/3] base: reusing the runs made {reused} ago (--no-cache runs them again)")
            got = [(d, None, "", {"env": kept["env"], "calls": kept.get("calls", {})}) for d in kept["runs"]]
        else:
            reused, got = None, base_runs()
        got.append(go("[3/3] running head", head, "1", wfile, extra, n=2))
        if kept and got[2][3]["env"] != kept["env"]:
            say("the installed packages differ from those of the kept base runs: running base again")
            reused, got = None, base_runs() + [got[2]]
        if o.keep_recordings:
            _keep(os.path.join(here, o.keep_recordings), [g[0] for g in got[:3]])
        r = compare(got[0][0], got[1][0], got[2][0], ignore=rules)
        if o.confirm and r["edits"]:
            twice = go("[confirm] running head again, to set aside what does not repeat", head, "1", None, extra, n=3)
            r = compare(got[0][0], got[1][0], got[2][0], twice[0], ignore=rules)
        r["selection"], r["reused"] = selection, reused
        r["autovacuum"] = got[2][3].get("autovacuum", False)
        r["base"] = base[:9]
        r["head"] = head[:9] if head else "working files"
        hits = got[2][1]
        total = sum(map(len, watch.values()))
        untracked = [f for f in changed_files(v, base, head) if f not in watch]
        if isinstance(hits, str):
            r["unseen"] = dict(total=total, unavailable=hits, untracked=untracked)
        else:
            seen = set(hits or ())
            missed = {f: [n for n in ns if (f, n) not in seen] for f, ns in watch.items()}
            r["unseen"] = dict(total=total, files={f: n for f, n in missed.items() if n}, untracked=untracked)
        if unread:
            r["unseen"]["unread"] = unread
            r["unseen"]["python"] = "%d.%d" % sys.version_info[:2]
        r["warnings"] = notes + _unwatched(o.watch, got[0][3]["calls"], got[2][3]["calls"])
        if not any("time_machine" in g for g in [subprocess.run(
                [cmd[0] if "python" in os.path.basename(cmd[0]) else sys.executable, "-c", "import time_machine; print('time_machine')"],
                capture_output=True, text=True).stdout]):
            r["warnings"].append("time-machine is not installed in the project's environment, so the clock is not pinned "
                                 "and times may show up as changes.")
        deps = changed_deps(v, base, head)
        if deps:
            r["warnings"].append(f"{', '.join(deps[:3])}{' and others' if len(deps) > 3 else ''} changed, but both versions "
                                 "ran with the packages installed in this environment: what new package versions do "
                                 "is not observed.")
        if v.tests == "base" and not scen:
            tests = [f for f in lines(git("diff", "--name-only", "-z", "--no-renames", base, *([head] if head else []),
                                         cwd=root)) if TEST.search(f) and f.endswith(".py")]
            if head is None:
                tracked = set(lines(git("ls-files", "-z", cwd=root)))
                tests += [f for f in v.files(None) if f not in tracked and TEST.search(f) and f.endswith(".py")]
            tests = sorted(set(tests))
            if tests:
                r["warnings"].append(f"{', '.join(tests[:3])}{f' and {len(tests) - 3} more' if len(tests) > 3 else ''} "
                                     f"{'was' if len(tests) == 1 else 'were'} changed, but the tests of base ran on both "
                                     "versions, so an edited test cannot hide a change. Add --tests head to run the new "
                                     "tests on both.")
        if v.tests == "head" and not scen:
            added = added_tests(v, base, head)
            r["weak_tests"] = weak_tests(got[0][0], got[2][0], added)
        bad = r["failing_base"] = sum(not d["ok"] for k, d in got[0][0].items() if k not in r.get("uncollected", {}))
        head_runs = got[-1][0]
        both = r["failing_both"] = [k for k, d in got[0][0].items() if not d["ok"] and not head_runs.get(k, {}).get("ok", True)]
        if both:
            r["failing_why"] = _reason(got[0][0][both[0]].get("error") or "")
            r["warnings"].append(f"{len(both)} scenario(s) fail on both versions: they are compared only up to where they fail. "
                                 f"{', '.join(both[:3])}{f' and {len(both) - 3} more (--json names them all)' if len(both) > 3 else ''}. "
                                 "If they pass without pentimenti, it is pentimenti that breaks them: please report it.")
        print(render(r, o.markdown, o.limit), end="")
        if o.json:
            with open(os.path.join(here, o.json), "w", encoding="utf8") as f:
                json.dump({"schema": 1, "pentimenti": __version__, **r, "edits": [e.as_dict() for e in r["edits"]]}, f, indent=1, ensure_ascii=False)
        if not r["scenarios"] and (r.get("uncollected") or (selection or {}).get("ran") == 0):
            return 2
        if r["scenarios"] and not r["edits"] and not r["fixed"] and bad >= r["scenarios"]:
            return 2        # a green result here would mean nothing
        unmet = any(not x["ok"] for x in r["expectations"])
        return 1 if unmet or (o.fail_on_risk and r["risks"]) or (o.fail_on_change and (any(not e.is_read for e in r["edits"]) or r["broken"])) else 0
    except (Stop, freshdb.Refused, config.Bad) as e:
        say(f"pentimenti: {e}")
        return 2
    except KeyboardInterrupt:
        return 130
    finally:
        if v:
            v.close()
