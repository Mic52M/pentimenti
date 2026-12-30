"""Parallel test runs: every run must put the same tests on the same worker, at the same instant."""
import json
import os
import subprocess
import sys
import time

import pytest

pytest.importorskip("xdist")
INJECT = os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject")
TEST = ("import json, os, time\n"
        "def _note(name):\n"
        "    with open(os.path.join(os.environ['NOTES'], name), 'w') as f:\n"
        "        json.dump([os.environ.get('PYTEST_XDIST_WORKER'), time.time()], f)\n")


def run(tmp_path, n, *args):
    notes = tmp_path / f"notes{n}"
    out = tmp_path / f"out{n}"
    notes.mkdir(), out.mkdir()
    clock = int(time.time()) // 86400 * 86400 + 36000
    env = dict(os.environ, PENTIMENTI_OUT=str(out), PENTIMENTI_CLOCK=str(clock), PYTHONPATH=os.path.abspath(INJECT),
               PYTEST_PLUGINS="pentimenti_pytest", NOTES=str(notes))
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:asyncio", "-W", "error", "-n", "2", *args, "."], cwd=tmp_path,
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return {f: json.load(open(notes / f)) for f in os.listdir(notes)}, clock


def test_each_file_runs_whole_on_one_worker_and_every_run_alike(tmp_path):
    pytest.importorskip("time_machine")
    for f in range(4):
        (tmp_path / f"test_f{f}.py").write_text(TEST + "".join(f"def test_{t}():\n    _note('f{f}-{t}')\n" for t in range(5)))
    first, clock = run(tmp_path, 1)
    second, _ = run(tmp_path, 2)
    assert len(first) == 20
    workers = {f: {w for k, (w, _) in first.items() if k.startswith(f"f{f}-")} for f in range(4)}
    assert all(len(w) == 1 for w in workers.values()), workers
    assert {k: w for k, (w, _) in first.items()} == {k: w for k, (w, _) in second.items()}
    # Each scenario starts at its place in the whole collection, whichever worker runs it.
    order = sorted(first, key=lambda k: (k.split("-")[0], int(k.split("-")[1])))
    starts = [first[k][1] for k in order]
    assert starts == sorted(starts), list(zip(order, starts))
    assert abs(starts[-1] - (clock + 5 * 20)) < 5, (starts[-1], clock)



def test_groups_stay_together_and_every_run_is_alike(tmp_path):
    """Kinto runs with `--dist=loadgroup`, which was left to pytest-xdist: 25 false changes in 20 scenarios."""
    for f in range(4):
        (tmp_path / f"test_f{f}.py").write_text("import pytest\n" + TEST + "@pytest.mark.xdist_group('db')\n" + f"def test_db():\n    _note('db-{f}')\n"
                                                + "".join(f"def test_{t}():\n    time.sleep(.01 * ({f} + {t}) % .03)\n    _note('f{f}-{t}')\n" for t in range(5)))
    first, _ = run(tmp_path, 1, "--dist=loadgroup")
    second, _ = run(tmp_path, 2, "--dist=loadgroup")
    assert len(first) == 24 and len({w for k, (w, _) in first.items() if k.startswith("db-")}) == 1
    assert {k: w for k, (w, _) in first.items()} == {k: w for k, (w, _) in second.items()}

def test_a_result_without_lists_still_tells_which_tests_failed(tmp_path):
    """Django's parallel runner gives workers a result whose failures and errors are stand-ins with no length."""
    (tmp_path / "test_x.py").write_text("import unittest\nclass T(unittest.TestCase):\n"
                                        "    def test_ok(self):\n        pass\n    def test_bad(self):\n        self.assertEqual(1, 2)\n")
    (tmp_path / "go.py").write_text(
        "import unittest\nclass Dummy:\n    def append(self, x):\n        pass\n"
        "class Remote(unittest.TestResult):\n    def __init__(self):\n        super().__init__()\n"
        "        self.failures = Dummy()\n        self.errors = Dummy()\n"
        "unittest.defaultTestLoader.loadTestsFromName('test_x').run(Remote())\n")
    out = tmp_path / "out"
    out.mkdir()
    env = dict(os.environ, PENTIMENTI_OUT=str(out), PYTHONPATH=os.path.abspath(INJECT))
    r = subprocess.run([sys.executable, "go.py"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    got = {d["scenario"].rsplit(".", 1)[-1]: (d["ok"], d["error"]) for f in out.glob("*.jsonl") for d in map(json.loads, open(f))}
    assert got["test_ok"] == (True, "") and got["test_bad"][0] is False and "1 != 2" in got["test_bad"][1], got


def test_a_worker_of_another_runner_starts_each_test_at_the_same_instant_whatever_the_order(tmp_path):
    """Django's parallel runner hands whole test classes to whichever worker is free."""
    pytest.importorskip("time_machine")
    (tmp_path / "test_x.py").write_text(
        TEST + "import unittest\n" + "".join(f"class {c}(unittest.TestCase):\n    def test_1(self):\n        _note('{c}1')\n"
                                             f"    def test_2(self):\n        _note('{c}2')\n" for c in "AB"))
    (tmp_path / "go.py").write_text(
        "import multiprocessing, sys, unittest\n"
        "def run(names):\n    for n in names:\n        unittest.defaultTestLoader.loadTestsFromName(n).run(unittest.TestResult())\n"
        "if __name__ == '__main__':\n    p = multiprocessing.get_context('spawn').Process(target=run, args=(sys.argv[1].split(','),))\n"
        "    p.start(); p.join()\n")
    seen = []
    for n, order in enumerate(["test_x.A,test_x.B", "test_x.B,test_x.A"]):
        notes, out = tmp_path / f"notes{n}", tmp_path / f"out{n}"
        notes.mkdir(), out.mkdir()
        env = dict(os.environ, PENTIMENTI_OUT=str(out), PENTIMENTI_CLOCK=str(int(time.time()) // 86400 * 86400 + 36000),
                   PYTHONPATH=os.path.abspath(INJECT), NOTES=str(notes))
        subprocess.run([sys.executable, "go.py", order], cwd=tmp_path, env=env, check=True, capture_output=True)
        seen.append({f: round(json.load(open(notes / f))[1]) for f in os.listdir(notes)})
    assert len(seen[0]) == 4 and seen[0] == seen[1], seen
