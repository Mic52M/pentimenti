"""End to end: a small FastAPI-like app in a throwaway git repository."""
import json
import subprocess
import sys
import textwrap

import pytest

APP = '''
import random, sqlite3, time, uuid
from sqlalchemy import create_engine, text
engine = create_engine("sqlite://")
with engine.begin() as c:
    c.execute(text("CREATE TABLE orders (id TEXT, total INT, at REAL)"))

def order(price):
    total = price
    with engine.begin() as c:
        c.execute(text("INSERT INTO orders (id, total, at) VALUES (:i, :t, :a)"), dict(i=str(uuid.uuid4()), t=total, a=time.time()))
    return total

def unused():
    x = 1
    return x
'''
TEST = "import app\ndef test_order():\n    assert app.order(100) > 0\n"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def g(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "app.py").write_text(textwrap.dedent(APP))
    (tmp_path / "test_app.py").write_text(TEST)
    g("init", "-q")
    g("add", ".")
    g("commit", "-qm", "one")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def pentimenti(*args):
    r = subprocess.run([sys.executable, "-m", "pentimenti", *args], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def test_no_change(repo):
    code, out, err = pentimenti("--fail-on-change")
    assert code == 0, err
    assert "No change observed in 1 scenario" in out


def test_uncommitted_change_passes_tests_but_is_reported(repo):
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2").replace("x = 1", "x = 2"))
    before = subprocess.run(["git", "status", "--short"], capture_output=True, text=True).stdout
    code, out, err = pentimenti("--fail-on-change", "--json", "out.json")
    assert code == 1, err
    r = json.load(open("out.json"))
    assert [(e["before"], e["after"]) for e in r["edits"]] == [("total=100", "total=200")] or \
           [(e["before"], e["after"]) for e in r["edits"]] == [("100", "200")]
    assert not r["broken"]
    if sys.version_info >= (3, 12):
        assert "1 of 2 changed lines was never executed" in out
    else:
        assert "Not available: the project runs Python" in out
    (repo / "out.json").unlink()
    assert subprocess.run(["git", "status", "--short"], capture_output=True, text=True).stdout == before
    assert subprocess.run(["git", "worktree", "list"], capture_output=True, text=True).stdout.count("\n") == 1


def test_scenario_file(repo):
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = max(price, 5)"))
    (repo / "scenario_small.py").write_text("import app\ndef test_small():\n    app.order(1)\n")
    code, out, err = pentimenti("-s", "scenario_small.py")
    assert "1 change in behaviour" in out, err


def test_bad_version(repo):
    code, _, err = pentimenti("nope")
    assert code == 2 and "unknown version" in err


def test_temporary_folder_behind_a_symlink(tmp_path, monkeypatch):
    """As on macOS, where /var points to /private/var. The code sits in src/, so it is found through PYTHONPATH."""
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text(textwrap.dedent(APP))
    (repo / "test_app.py").write_text(TEST)
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one"]):
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    f = repo / "src" / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    monkeypatch.chdir(repo)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "link"))
    code, out, err = pentimenti()
    assert code == 0, err
    assert "1 change in behaviour" in out
    if sys.version_info >= (3, 12):
        assert "The 1 changed line inside a function was executed" in out
    else:
        assert "Not available: the project runs Python" in out


def test_not_observed_unavailable_when_head_did_not_record_lines(repo):
    """The section depends on what the head run recorded, not on pentimenti's own Python."""
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    # The project's process never learns which lines to watch, as with a process that cannot record them.
    code, out, err = pentimenti("--", "env", "-u", "PENTIMENTI_WATCH", sys.executable, "-m", "pytest", "-q")
    assert code == 0, err
    assert "1 change in behaviour" in out
    assert "never executed" not in out
    assert "NOT OBSERVED\nNot available: the head run saved no record of which lines ran" in out


def test_recorder_explains_why_it_cannot_record_lines(tmp_path):
    """On Python older than 3.12 there is no sys.monitoring: the recorder says so instead of staying silent."""
    import os
    import pentimenti
    inject = os.path.join(os.path.dirname(pentimenti.__file__), "_inject")
    (tmp_path / "watch.json").write_text('{"app.py": [3]}')
    code = (f"import sys; sys.__dict__.pop('monitoring', None); sys.path.insert(0, {inject!r}); "
            "import pentimenti_recorder; pentimenti_recorder._watch_lines()")
    env = {**os.environ, "PENTIMENTI_OUT": str(tmp_path), "PENTIMENTI_WATCH": str(tmp_path / "watch.json")}
    subprocess.run([sys.executable, "-c", code], env=env, check=True)
    [note] = tmp_path.glob("*.nolines")
    assert "needs Python 3.12" in note.read_text()
    assert not list(tmp_path.glob("*.lines"))


def test_not_observed_with_app_in_a_subfolder(tmp_path, monkeypatch):
    """With --cwd, changed lines are named from the repository root but run from the subfolder."""
    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    (repo / "backend" / "app.py").write_text(textwrap.dedent(APP))
    (repo / "backend" / "test_app.py").write_text(TEST)
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one"]):
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    f = repo / "backend" / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2").replace("x = 1", "x = 2"))
    monkeypatch.chdir(repo)
    code, out, err = pentimenti("--cwd", "backend")
    assert code == 0, err
    if sys.version_info < (3, 12):
        assert "Not available: the project runs Python 3.1" in out
        return
    assert "1 of 2 changed lines was never executed" in out
    assert "backend/app.py: 15" in out
    # What a scenario must do to get there: the function, and a test that starts it (none does)
    assert "in unused\n     no test starts that function\nTo see what they do, write a scenario" in out, out


EXPECT_TEST = '''import pentimenti, pytest, app

@pentimenti.expect("change", where="INSERT orders")
def test_total_doubles():
    app.order(100)

@pentimenti.expect("change")
def test_claimed_but_untouched():
    app.unused()

@pytest.mark.pentimenti("same")
def test_must_not_move():
    app.order(100)
'''


def test_expectations_are_checked(repo):
    """A declared change that does not happen, or an unexpected one, is a failure, not an absence."""
    (repo / "scenario_claims.py").write_text(EXPECT_TEST)
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    code, out, err = pentimenti("-s", "scenario_claims.py", "--json", "out.json")
    assert code == 1, err
    r = json.load(open("out.json"))
    got = {c["scenario"].split("::")[1]: c["ok"] for c in r["expectations"]}
    assert got == {"test_total_doubles": True, "test_claimed_but_untouched": False, "test_must_not_move": False}
    assert "EXPECTATIONS" in out and "2 of 3 expectations not met" in out
    assert "expected a change, none observed" in out


def test_all_expectations_met_exit_zero(repo):
    (repo / "scenario_ok.py").write_text('import pentimenti, app\n@pentimenti.expect("change", where="orders")\n'
                                         'def test_t():\n    app.order(100)\n')
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    code, out, err = pentimenti("-s", "scenario_ok.py")
    assert code == 0, err
    assert "1 of 1 expectations met" in out


def test_expectations_under_unittest(repo):
    (repo / "test_claims_ut.py").write_text('import unittest, pentimenti, app\nclass T(unittest.TestCase):\n'
                                            '    @pentimenti.expect("same")\n    def test_t(self):\n        app.order(100)\n')
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    code, out, err = pentimenti("-s", "test_claims_ut.py", "--", sys.executable, "-m", "unittest", "test_claims_ut")
    assert code == 1, err
    assert "1 of 1 expectations not met" in out


def test_nothing_compared_exits_with_two(repo):
    (repo / "scenario_broken.py").write_text("def test_t():\n    raise RuntimeError('needs a file that is not there')\n")
    code, out, err = pentimenti("-s", "scenario_broken.py")
    assert code == 2, (code, out, err)
    assert "Nothing was compared" in out


def test_changed_dependency_files_are_named(repo):
    (repo / "requirements.txt").write_text("requests==2.31\n")
    code, out, err = pentimenti()
    assert "requirements.txt" in out and "installed in this environment" in out, out



def test_a_change_in_reads_only_does_not_fail_the_run(repo):
    import subprocess as sp
    (repo / "db.py").write_text(
        "import sqlalchemy as sa\n"
        "e = sa.create_engine('sqlite://')\n"
        "def names():\n"
        "    with e.connect() as c:\n"
        "        return c.execute(sa.text('SELECT 1 AS a ORDER BY a')).all()\n")
    (repo / "test_db.py").write_text("import db\ndef test_names():\n    assert db.names()\n")
    sp.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], check=True)
    sp.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "db"], check=True)
    (repo / "db.py").write_text((repo / "db.py").read_text().replace("ORDER BY a", "ORDER BY a DESC"))
    code, out, err = pentimenti("--fail-on-change", "-s", "test_db.py")
    assert "database reads only" in out, out
    assert code == 0, (code, out, err)


def test_failing_on_base_counts_only_scenarios_that_still_fail(repo):
    (repo / "test_new.py").write_text("import app\ndef test_new():\n    assert app.order(100) == 200\n")
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    code, out, err = pentimenti("-s", "test_new.py")
    assert "SCENARIOS THAT NOW PASS" in out and "already fail on base" not in out, out


def _leaky_mailer(repo):
    (repo / "mailer.py").write_text(
        "import smtplib\n"
        "def notify():\n"
        "    try:\n"
        "        smtplib.SMTP().sendmail('a@x.y', ['ops@x.y'], 'hi')\n"
        "    except smtplib.SMTPException:\n"
        "        pass\n")
    (repo / "test_mail.py").write_text("import mailer\ndef test_n():\n    mailer.notify()\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "m"], check=True)
    f = repo / "mailer.py"
    f.write_text(f.read_text().replace("['ops@x.y']", "['ops@x.y', 'leak@else.where']"))


def test_fail_on_risk(repo):
    _leaky_mailer(repo)
    code, out, err = pentimenti("--fail-on-risk", "-s", "test_mail.py")
    assert "emails a new recipient: leak@else.where" in out, out
    assert code == 1, (code, out, err)


def test_tests_the_change_edits_are_named(repo):
    (repo / "test_app.py").write_text(TEST + "def test_new():\n    assert app.order(1) == 1\n")
    code, out, err = pentimenti()
    assert "test_app.py was changed, but the tests of base ran on both versions" in out, out
    assert "--tests head" in out, out


def test_a_new_test_that_passes_on_base_too_is_named(repo):
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = max(price, 0)"))
    (repo / "test_app.py").write_text(TEST + "def test_negative_is_zero():\n    assert app.order(-5) == 0\n"
                                             "def test_positive_kept():\n    assert app.order(5) == 5\n")
    code, out, err = pentimenti("--tests", "head")
    assert "NEW TESTS THAT PASS ON BASE TOO" in out, out
    assert "test_app.py::test_positive_kept" in out, out
    assert "test_negative_is_zero" not in out.split("NEW TESTS THAT PASS ON BASE TOO")[1], out
    assert "1 new test passes on base too" in out, out


def test_added_tests_match_pytest_and_django_names():
    from pentimenti.cli import is_added
    added = {("api/tests/test_x.py", "test_y")}
    assert is_added("tests/test_x.py::test_y[1-2]", added)
    assert is_added("tests/test_x.py::Case::test_y", added)
    assert is_added("tests.test_x.Case.test_y", added)
    assert not is_added("tests/test_x.py::test_z", added)
    assert not is_added("other.test_x.Case.test_y", added)


def test_the_action_fails_on_risk(repo, tmp_path_factory):
    import os
    _leaky_mailer(repo)
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    out = tmp_path_factory.mktemp("gh") / "output"
    env = dict(os.environ, PENTIMENTI_BASE="HEAD", PENTIMENTI_SCENARIOS="test_mail.py", PENTIMENTI_FAIL_ON="risk",
               GITHUB_OUTPUT=str(out), RUNNER_TEMP=str(out.parent),
               PATH=os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])
    r = subprocess.run(["bash", str(root / "action" / "run.sh")], env=env, capture_output=True, text=True)
    assert "exit-code=1" in out.read_text(), (r.stdout, r.stderr)
    assert "--fail-on-risk" in r.stdout, r.stdout


def test_a_change_outside_python_functions_is_named(repo):
    (repo / "run.sh").write_text("gunicorn app\n")
    (repo / "NOTES.md").write_text("notes\n")
    code, out, err = pentimenti()
    assert "coverage of 1 changed file not tracked" in out, out
    assert "is not tracked: run.sh" in out, out


def test_a_test_whose_signature_changed_is_not_added(tmp_path):
    from types import SimpleNamespace
    from pentimenti.cli import added_tests
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "test_x.py").write_text("def test_kept(mock_a):\n    pass\n")
    g("init", "-q"); g("add", "."); g("commit", "-qm", "one")
    (tmp_path / "test_x.py").write_text("def test_kept(mock_b):\n    pass\n\n\ndef test_new():\n    pass\n")
    g("commit", "-qam", "two")
    assert added_tests(SimpleNamespace(root=str(tmp_path)), "HEAD~1", "HEAD") == {("test_x.py", "test_new")}


def test_expect_called_inside_the_test_counts_too(repo):
    (repo / "scenario_call.py").write_text('import pentimenti, app\ndef test_t():\n    pentimenti.expect("same")\n    app.order(100)\n')
    f = repo / "app.py"
    f.write_text(f.read_text().replace("total = price", "total = price * 2"))
    code, out, err = pentimenti("-s", "scenario_call.py")
    assert code == 1, err
    assert "1 of 1 expectations not met" in out


def test_a_new_test_file_that_does_not_import_on_base_does_not_stop_the_run(repo):
    f = repo / "app.py"
    f.write_text(f.read_text() + "\ndef refund(x):\n    return -x\n")
    (repo / "test_refund.py").write_text("from app import refund\ndef test_refund():\n    assert refund(1) == -1\n"
                                         "def test_refund_zero():\n    assert refund(0) == 0\n")
    code, out, err = pentimenti("--tests", "head", "--all-tests", "--json", "out.json")
    assert code == 0, (out, err)
    assert "No change observed in 1 scenario" in out, out
    assert "2 new tests cannot run on base" in out, out
    assert "test_refund.py: ImportError: cannot import name 'refund' from 'app'" in out, out
    assert "changes are seen only" not in out, out
    r = json.load(open("out.json"))
    assert r["missing"] == [] and sorted(r["head_only"]) == ["test_refund.py::test_refund", "test_refund.py::test_refund_zero"]


def test_cases_of_a_new_test_that_fails_on_base_elsewhere_are_not_weak():
    from pentimenti.cli import weak_tests
    added = {("tests/test_x.py", "test_tools"), ("tests/test_x.py", "test_old_way")}
    base = {"tests/test_x.py::test_tools[a]": {"ok": False}, "tests/test_x.py::test_tools[none]": {"ok": True},
            "tests/test_x.py::test_old_way[a]": {"ok": True}, "tests/test_x.py::test_old_way[b]": {"ok": True}}
    head = {k: {"ok": True} for k in base}
    assert weak_tests(base, head, added) == ["tests/test_x.py::test_old_way[a]", "tests/test_x.py::test_old_way[b]"]


def test_a_test_file_that_only_head_has_is_named_with_the_way_out(repo):
    (repo / "test_new.py").write_text("import app\ndef test_new():\n    assert app.order(1)\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "new test"], cwd=repo, check=True)
    code, out, err = pentimenti("HEAD~1", "HEAD", "--", sys.executable, "-m", "pytest", "-q", "test_new.py")
    assert code == 2, (out, err)
    assert "test_new.py does not exist on base (the change adds it). Add --tests head" in err, err


def test_nothing_compared_when_every_test_is_new_and_cannot_run_on_base(repo):
    f = repo / "app.py"
    f.write_text(f.read_text() + "\ndef refund(x):\n    return -x\n")
    (repo / "test_app.py").write_text("from app import refund\ndef test_refund():\n    assert refund(1) == -1\n")
    code, out, err = pentimenti("--tests", "head")
    assert code == 2, (out, err)
    assert "Nothing was compared: the 1 test cannot run on base" in out, out
    assert "Verdict" not in out, out


TWO = '''
def order(price):
    total = price
    return total


def refund(x):
    return -x
'''
TWO_TESTS = "import app\ndef test_order():\n    assert app.order(100) == 100\ndef test_refund():\n    assert app.refund(1) == -1\n"


@pytest.fixture
def two(repo):
    import sys as _s
    if _s.version_info < (3, 12):
        pytest.skip("mapping tests to functions needs Python 3.12")
    (repo / "app.py").write_text(TWO)
    (repo / "test_app.py").write_text(TWO_TESTS)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "two"], cwd=repo, check=True)
    return repo


def test_only_the_tests_that_reach_the_changed_function_run(two):
    f = two / "app.py"
    f.write_text(f.read_text().replace("return -x", "return -x * 2"))
    code, out, err = pentimenti("--json", "out.json")
    assert "Only the 1 of 2 tests that reach the functions the change edits ran" in out, out
    assert "now fails" in out and "test_refund" in out and "test_order" not in out, out


def test_a_change_that_runs_on_import_runs_every_test(two):
    f = two / "app.py"
    f.write_text("RATE = 1\n" + f.read_text())
    code, out, err = pentimenti()
    assert "Every test ran: app.py:1 (head) changes code that runs on import." in out, out
    assert "No change observed in 2 scenarios" in out, out


def test_no_test_reaches_the_change(two):
    f = two / "app.py"
    f.write_text(f.read_text() + "\n\ndef unused():\n    return 1\n")
    code, out, err = pentimenti()
    assert code == 2 and "Nothing was compared: no test reaches" in out, out     # a new function nobody calls
    f.write_text(TWO + "\n\ndef unused():\n    return 1\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "unused"], cwd=two, check=True)
    f.write_text(f.read_text().replace("return 1", "return 2"))
    code, out, err = pentimenti()
    assert code == 2, (out, err)
    assert "Nothing was compared: no test reaches the functions the change edits" in out, out


def test_a_second_run_reuses_the_base_runs(two):
    f = two / "app.py"
    f.write_text(f.read_text().replace("return -x", "return -x * 2"))
    code, first, err = pentimenti()
    assert "[map]" in err and "reusing" not in err, err
    f.write_text(f.read_text().replace("return -x * 2", "return -x * 3"))
    code, second, err = pentimenti()
    assert "[map]" not in err and "[1-2/3] base: reusing the runs made" in err, err
    assert "Base results reused from a run" in second, second
    assert first.split("Verdict")[1].split("\n")[0] == second.split("Verdict")[1].split("\n")[0]
    code, third, err = pentimenti("--no-cache")
    assert "reusing" not in err, err


def test_a_full_run_learns_the_map_for_the_next_change(two):
    f = two / "app.py"
    f.write_text("RATE = 1\n" + f.read_text())
    code, out, err = pentimenti()
    assert "Every test ran" in out and "[map]" not in err, (out, err)
    f.write_text(TWO.replace("return -x", "return -x * 2"))
    code, out, err = pentimenti()
    assert "[map]" not in err and "Only the 1 of 2 tests" in out, (out, err)


def test_selection_with_unittest(two):
    (two / "test_app.py").write_text("import unittest, app\nclass T(unittest.TestCase):\n"
                                     "    def test_order(self):\n        self.assertEqual(app.order(100), 100)\n"
                                     "    def test_refund(self):\n        self.assertEqual(app.refund(1), -1)\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "unittest"], cwd=two, check=True)
    f = two / "app.py"
    f.write_text(f.read_text().replace("return -x", "return -x * 2"))
    code, out, err = pentimenti("--", sys.executable, "-m", "unittest", "test_app")
    assert "Only the 1 of 2 tests" in out, (out, err)
    assert "test_refund" in out and "test_order" not in out, out


def test_kept_base_runs_are_not_used_with_other_packages(two):
    import gzip, os
    f = two / "app.py"
    f.write_text(f.read_text().replace("return -x", "return -x * 2"))
    pentimenti()
    folder = os.environ["PENTIMENTI_CACHE"]
    for p in os.listdir(folder):
        d = json.load(gzip.open(os.path.join(folder, p), "rt"))
        if "runs" in d:
            d["env"] = "another Python\nsome-package==1.0"
            with gzip.open(os.path.join(folder, p), "wt") as out:
                json.dump(d, out)
    code, out, err = pentimenti()
    assert "the installed packages differ from those of the kept base runs: running base again" in err, err
    assert "Base results reused" not in out, out


def test_edited_tests_do_not_stop_the_selection_when_base_tests_run(two):
    f = two / "app.py"
    f.write_text(f.read_text().replace("return -x", "return -x * 2"))
    (two / "test_app.py").write_text(TWO_TESTS.replace("== -1", "== -2") + "def test_more():\n    assert app.refund(2) == -4\n")
    code, out, err = pentimenti()
    assert "Only the 1 of 2 tests" in out, (out, err)
    code, out, err = pentimenti("--tests", "head")
    assert "Every test ran: 2 of 3 tests reach the change." in out, (out, err)  # head's tests, mapped on base


def test_the_map_is_never_learned_on_the_run_head_is_compared_with(two):
    # A test that behaves differently while the map is recorded, as timing-dependent code can.
    (two / "test_watch.py").write_text("import sys\ndef test_watch():\n"
                                       "    assert not any(sys.monitoring.get_tool(i) == 'pentimenti-map' for i in range(6))\n")
    subprocess.run(["git", "add", "-A"], cwd=two, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "watch"], cwd=two, check=True)
    f = two / "app.py"
    f.write_text("RATE = 1\n" + f.read_text())
    code, out, err = pentimenti()
    assert "No change observed in 3 scenarios" in out, (out, err)
    f.write_text(TWO.replace("return -x", "return -x * 2"))
    code, out, err = pentimenti("--no-cache")       # the map is learned in a run of its own
    assert "test_watch" not in out, (out, err)


def test_nothing_is_left_in_the_temporary_folder(repo):
    import glob, hashlib, os, tempfile
    pentimenti()
    name = "pentimenti-" + hashlib.sha1(os.path.realpath(repo).encode()).hexdigest()[:12]
    assert glob.glob(os.path.join(os.path.realpath(tempfile.gettempdir()), name + "*")) == []


def test_the_agent_claims_example_runs_with_a_relative_python(tmp_path):
    # run.sh moves to a throwaway repository before it calls $PYTHON, so a relative path must still work
    import os
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    try:
        rel = os.path.relpath(sys.executable, root)
    except ValueError:
        pytest.skip("python on another drive")
    pytest.importorskip("fastapi"), pytest.importorskip("httpx"), pytest.importorskip("sqlalchemy")
    r = subprocess.run(["sh", "examples/agent-claims/run.sh"], cwd=root, env={**os.environ, "PYTHON": rel},
                       capture_output=True, text=True, timeout=300)
    assert "2 of 3 claims not met" in r.stdout, (r.stdout[-2000:], r.stderr[-2000:])


def test_a_condition_split_over_lines_is_watched_where_its_code_is():
    # `if (` alone on its line holds no code, so Python never reports it ran: watching it made a
    # condition that was evaluated show as never executed (Baby Buddy 59742df4, core/forms.py)
    import ast
    from pentimenti.cli import watched_statements
    src = textwrap.dedent("""\
        def f(fields, data):
            for name, field in fields:
                if (
                    isinstance(field, float)
                    and data.get(name)
                ):
                    data[name] = 1
        """)
    first = 4 if sys.version_info >= (3, 12) else 3        # older Pythons do give code to the `if (` line
    assert watched_statements(src, ast.parse(src), set(range(1, 8))) == {2, first, 7}


def test_a_value_signed_with_the_time_is_not_taken_for_a_fixed_one(tmp_path):
    """Were both base runs started together, a hash of the time would look fixed, and change whenever head is a little
    slower. Here the second one is a second faster than the first: a start one second later would not tell either."""
    code = ("import hashlib, os, time\nfrom unittest import mock\nsend = mock.Mock(name='send')\n"
            "faster = os.environ.get('PENTIMENTI_SEED') == '2'\n"
            "def go():\n    send(hashlib.md5(str(int(time.time()) - faster + WAIT).encode()).hexdigest())\n")
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text(code.replace("WAIT", "0"))
    (tmp_path / "test_app.py").write_text("import app\ndef test_go():\n    app.go()\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(code.replace("WAIT", "3"))        # as if head were three seconds slower
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--json", "o.json"], cwd=tmp_path, capture_output=True, text=True)
    assert json.load(open(tmp_path / "o.json"))["edits"] == [], r.stdout


def test_base_runs_kept_by_another_version_of_the_tool_are_not_reused(tmp_path, monkeypatch):
    from pentimenti import cli
    before = cli.recorder_version()
    other = tmp_path / "cli.py"
    other.write_text(open(cli.__file__, encoding="utf8").read() + "# changed", encoding="utf8")
    monkeypatch.setattr(cli, "__file__", str(other))
    assert cli.recorder_version() != before


@pytest.mark.parametrize("command", [["-m", "pytest", "-q"], ["-m", "unittest", "-q"]])
def test_a_test_that_draws_more_random_numbers_does_not_change_the_ones_after_it(tmp_path, command):
    """Baby Buddy makes its users with Faker in setUpClass: one more number drawn in a test gave every class after it
    other names."""
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    app = "import random\nfrom unittest import mock\nsend = mock.Mock(name='send')\ndef draw():\n    for _ in range(TIMES):\n        random.random()\n"
    (tmp_path / "app.py").write_text(app.replace("TIMES", "1"))
    (tmp_path / "test_app.py").write_text(
        "import random, unittest, app\n"
        "class A(unittest.TestCase):\n    def test_a(self):\n        app.draw()\n"
        "class B(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n        cls.name = random.choice(['Ann', 'Bob', 'Cy', 'Di'] * 9) + str(random.randrange(3))\n"
        "    def test_b(self):\n        app.send(len(self.name) * random.random() and self.name[0])\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(app.replace("TIMES", "7"))
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--all-tests", "--json", "o.json", "--", sys.executable, *command],
                       cwd=tmp_path, capture_output=True, text=True)
    runs = json.load(open(tmp_path / "o.json"))
    assert runs["scenarios"] == 2 and runs["edits"] == [], r.stdout


def test_when_no_test_runs_the_ignored_files_left_out_are_named(tmp_path):
    """linkding keeps its database in data/, which git ignores: the copy lacked it and nothing said so."""
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "conftest.py").write_text("open('data/settings').close()\n")
    (tmp_path / "test_app.py").write_text("def test_a():\n    pass\n")
    (tmp_path / ".gitignore").write_text("data/\n.venv/\n__pycache__/\n")
    for d in ("data", ".venv"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "settings").write_text("x")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    run = lambda *a: subprocess.run([sys.executable, "-m", "pentimenti", "HEAD", "HEAD", *a], cwd=tmp_path, capture_output=True, text=True)
    r = run()
    assert r.returncode and "--copy data" in r.stdout + r.stderr and ".venv" not in (r.stdout + r.stderr).split("git ignores")[1]
    assert "No change observed" in run("--copy", "data").stdout


def test_scenarios_that_fail_on_both_versions_are_named(tmp_path):
    """A probe broke 40 tests of datasette on both versions, and the report gave only their number."""
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "test_app.py").write_text("def test_a():\n    pass\ndef test_b():\n    assert 0\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    r = subprocess.run([sys.executable, "-m", "pentimenti", "HEAD", "HEAD"], cwd=tmp_path, capture_output=True, text=True)
    assert "1 scenario(s) fail on both versions" in r.stdout and "test_app.py::test_b. If they pass without pentimenti" in r.stdout, r.stdout


def test_the_errors_of_a_first_run_say_what_to_do(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    code, _, err = pentimenti()
    assert code == 2 and "not in a git repository" in err
    g("init", "-q")
    code, _, err = pentimenti()
    assert code == 2 and "no commits yet" in err
    (tmp_path / "app.py").write_text("x = 1\n")
    g("add", ".")
    g("commit", "-qm", "one")
    (tmp_path / "app.py").write_text("x = 2\n")
    code, _, err = pentimenti()
    assert code == 2 and "pytest found no tests" in err
    (tmp_path / "test_new.py").write_text("def test_x(): pass\n")
    code, _, err = pentimenti()
    assert code == 2 and "pentimenti -s test_new.py" in err
    code, _, err = pentimenti("--", sys.executable, "-c", "raise ModuleNotFoundError(\"No module named 'pytest'\")")
    assert code == 2 and "pytest is not installed" in err


def test_nothing_uncommitted_is_said_at_once(repo):
    code, out, err = pentimenti()
    assert code == 0 and "there are no uncommitted changes" in err
    (repo / "app.py").write_text((repo / "app.py").read_text() + "\n# more\n")
    assert "no uncommitted changes" not in pentimenti()[2]


def test_what_is_recorded_is_for_this_user_only(repo, tmp_path_factory, monkeypatch):
    """The temporary copy can hold a .env, and the recordings hold what the tests send and receive."""
    cache = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("PENTIMENTI_CACHE", str(cache))
    (repo / "look.py").write_text("import os, stat\nd = os.path.dirname(os.environ['PENTIMENTI_OUT'])\n"
                                  "open(os.environ['SEEN'], 'a').write(oct(stat.S_IMODE(os.stat(d).st_mode)) + ' ')\n")
    seen = tmp_path_factory.mktemp("seen") / "modes"
    monkeypatch.setenv("SEEN", str(seen))
    (repo / "test_look.py").write_text("import look, app\ndef test_order():\n    app.order(1)\n")
    code, _, err = pentimenti("--all-tests", "-s", "test_look.py", "--copy", "look.py")
    assert code == 0, err
    assert set(seen.read_text().split()) == {"0o700"}
    kept = list(cache.glob("*.json.gz"))
    assert kept and all(p.stat().st_mode & 0o777 == 0o600 for p in kept)


def test_keep_recordings(repo, tmp_path_factory):
    """What is saved compares as the runs did, whether base ran now or was kept, and only this user can read it."""
    from pentimenti.compare import compare
    d = tmp_path_factory.mktemp("kept")
    (repo / "app.py").write_text((repo / "app.py").read_text().replace("total = price", "total = price * 2"))
    for name in ("one", "two"):
        code, out, err = pentimenti("--keep-recordings", str(d / name))
        assert code in (0, 1), err
        assert (d / name).stat().st_mode & 0o777 == 0o700
        runs = [{r["scenario"]: r for r in map(json.loads, open(d / name / f"run{n}" / "all.jsonl"))} for n in range(3)]
        assert runs[0] and runs[0].keys() == runs[2].keys()
        again = compare(*runs)
        assert again["scenarios"] == len(runs[0]) and again["edits"] and all(e.title in out for e in again["edits"])
    code, _, err = pentimenti("--keep-recordings", str(d / "one"))
    assert code == 2 and "already exists" in err


def test_confirm_runs_head_again_only_when_something_changed(repo, tmp_path_factory):
    code, out, err = pentimenti("--confirm")
    assert code == 0 and "[confirm]" not in err
    app, runs = repo / "app.py", tmp_path_factory.mktemp("runs") / "n"
    app.write_text(app.read_text().replace("total = price", "total = price * 2"))
    code, out, err = pentimenti("--confirm")
    assert "[confirm]" in err and "1 change in behaviour" in out and "not counted" not in out
    # Head does something else in the first of its runs only
    app.write_text(f"import os\nFIRST = not os.path.exists({str(runs)!r})\nopen({str(runs)!r}, 'w').close()\n"
                   + app.read_text().replace("price * 2", "price + FIRST"))
    code, out, err = pentimenti("--confirm", "--fail-on-change")
    assert code == 0 and "No change observed" in out and "1 change not counted" in out, out


def test_each_run_has_a_temporary_folder_of_its_own(tmp_path):
    """What the run before left in /tmp was there for the next: beets has a folder there that its tests make and remove."""
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text("import os, tempfile\ndef go():\n    d = os.path.join(tempfile.gettempdir(), 'pentimenti-test-shared')\n"
                                     "    new = not os.path.isdir(d)\n    os.makedirs(d, exist_ok=True)\n    return new, d\n")
    (tmp_path / "test_app.py").write_text("import app\ndef test_go():\n    new, d = app.go()\n    assert new\n    open(d + '/x.txt', 'w').write(d)\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    r = subprocess.run([sys.executable, "-m", "pentimenti", "HEAD", "HEAD", "--all-tests", "--no-cache", "--keep-recordings", str(tmp_path / "kept")],
                       cwd=tmp_path, capture_output=True, text=True)
    assert "No change observed in 1 scenario" in r.stdout and "fail on both" not in r.stdout, r.stdout
    kept = (tmp_path / "kept" / "run0" / "all.jsonl").read_text()
    import os
    import tempfile
    base = os.path.realpath(tempfile.gettempdir())
    assert f"{base}/pentimenti-test-shared" in kept             # in the recording it is the folder it stands in for
    assert not os.path.exists(f"{base}/pentimenti-test-shared")


def test_a_scenario_can_import_pentimenti_from_outside_the_environment(tmp_path):
    """The command may live elsewhere (uvx): -S leaves this environment's packages out."""
    from pathlib import Path

    import pentimenti as package

    code = "import sitecustomize, pentimenti; print(pentimenti.__file__)"
    inject = Path(package.__file__).parent / "_inject"
    r = subprocess.run([sys.executable, "-S", "-c", code], capture_output=True, text=True, cwd=tmp_path,
                       env={"PYTHONPATH": str(inject), "PENTIMENTI_OUT": str(tmp_path), "PATH": "/usr/bin:/bin"})
    assert Path(r.stdout.strip()) == Path(package.__file__), r.stderr


def test_when_nothing_works_on_base_the_reason_is_told(repo):
    (repo / "scenarios.py").write_text("import not_there\ndef test_it():\n    pass\n")
    code, out, err = pentimenti("-s", "scenarios.py")
    assert "every scenario fails on base" in out
    assert "The first one: ModuleNotFoundError: No module named 'not_there'" in out


@pytest.mark.parametrize("choose", [True, False])
def test_a_base_where_everything_failed_is_not_kept(repo, tmp_path_factory, choose):
    """The database was down: once it is up again, the next run must not compare with what failed."""
    up = tmp_path_factory.mktemp("service") / "up"
    (repo / "test_app.py").write_text(f"import app, os\ndef test_order():\n    assert os.path.exists({str(up)!r}), 'down'\n    app.order(1)\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "needs a service"], check=True)
    (repo / "app.py").write_text((repo / "app.py").read_text().replace("total = price", "total = price * 2"))
    args = [] if choose else ["--all-tests"]
    code, out, err = pentimenti(*args)
    assert "Nothing was compared" in out and "The first one: AssertionError: down" in out, out
    up.write_text("")
    code, out, err = pentimenti(*args)
    assert "reusing" not in err and "now pass" not in out and "1 change in behaviour" in out, out
    code, out, err = pentimenti(*args)
    assert "reusing" in err and "1 change in behaviour" in out, out


def test_a_test_that_compares_the_clock_of_the_database_is_explained(repo):
    """Redash keeps a query's result for a minute, and asks PostgreSQL whether it has passed."""
    (repo / "test_time.py").write_text(
        "import app, time\nfrom sqlalchemy import text\ndef test_it():\n    with app.engine.begin() as c:\n"
        "        got = c.execute(text(\"SELECT strftime('%s', 'now') - :t\"), dict(t=int(time.time()))).scalar()\n"
        "    assert got == 1234\ndef test_other():\n    with app.engine.begin() as c:\n        c.execute(text('SELECT 1'))\n    assert 0\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "two"], cwd=repo, check=True)
    code, out, err = pentimenti("HEAD", "HEAD")
    assert "1 of the scenarios that fail on both versions asks the database for the time (test_time.py::test_it)" in out, out + err
    assert "2 scenario(s) fail on both versions" in out


def test_what_happens_by_itself_makes_head_run_again(repo, tmp_path_factory):
    """Without `--confirm` too: a write that the old version already makes more or fewer times by chance."""
    runs = tmp_path_factory.mktemp("runs") / "n"
    (repo / "test_app.py").write_text(
        f"import os, app, pytest\nRUNS = {str(runs)!r}\nN = os.path.getsize(RUNS) if os.path.exists(RUNS) else 0\nopen(RUNS, 'a').write('x')\n"
        "@pytest.mark.parametrize('i', range(40))\ndef test_order(i):\n    if i == 10 * N:\n        app.order(100)\n    assert app.unused()\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "two"], cwd=repo, check=True)
    code, out, err = pentimenti("HEAD", "HEAD", "--fail-on-change", "--json", str(runs.parent / "r.json"))
    assert "[confirm] running head again, since this can vary by itself: INSERT orders" in err, err
    assert code == 0 and "No change observed" in out and "not counted, because a second run of the new version did not show" in out, out
    assert "doubtful" not in json.loads((runs.parent / "r.json").read_text())
