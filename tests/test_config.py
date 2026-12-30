"""What a project keeps in pyproject.toml, the calls it asks to watch, and the demo."""
import json
import subprocess
import sys

import pytest

from pentimenti import config

APP = '''
import asyncio, functools
from dataclasses import dataclass

RATE = 10

def charge(user, amount, *, currency="EUR", **more):
    """Doc."""
    return amount

async def later(amount):
    return amount

class Gateway:
    def pay(self, amount):
        return amount
    @classmethod
    def of(cls, name):
        return cls()
    @staticmethod
    def fee(amount):
        return amount

class Child(Gateway):
    pass

class Order:
    def __init__(self, total):
        self.total = total

def go():
    charge("ada", RATE)
    asyncio.run(later(RATE))
    Gateway().pay(RATE); Gateway.of("a%d" % RATE); Gateway.fee(RATE)
    assert isinstance(Order(RATE), Order)
    return "same"
'''
TEST = "import app\ndef test_go():\n    assert app.go() == 'same'\n    assert app.charge.__doc__ == 'Doc.'\n"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def g(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)

    def commit(**files):
        for name, text in files.items():
            (tmp_path / name.replace("__", ".")).write_text(text)
        g("add", ".")
        g("commit", "-qm", "x", "--allow-empty")

    g("init", "-q")
    monkeypatch.chdir(tmp_path)
    return type("Repo", (), dict(path=tmp_path, commit=staticmethod(commit), write=staticmethod(
        lambda name, text: (tmp_path / name).write_text(text))))


def pentimenti(*args):
    r = subprocess.run([sys.executable, "-m", "pentimenti", *args], capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def table(text):
    return config.table("[tool.pentimenti]\n" + text)


@pytest.mark.parametrize("text, says", [
    ('comand = "x"', "no option 'comand'"), ("confirm = 1", "confirm must be true or false"), ("limit = true", "limit must be a number"),
    ('copy = [1]', "copy must be a list of strings"), ('tests = "new"', "tests must be"), ('fail-on = "all"', "fail-on takes"),
    ('watch = ["app.charge"]', "module:function"), ('ignore = [{where = "POST /x"}]', "and `why`"),
    ("env = {DEBUG = true}", "DEBUG = true needs quotes"), ('env = {PYTHONPATH = "x"}', "cannot set PYTHONPATH"), ('env = "A=1"', "env must be a table"),
    ('ignore = [{where = "*", why = "noise"}]', "almost anything"), ('ignore = ["POST /x"]', "each ignore rule"),
])
def test_a_mistake_in_the_table_is_named(text, says):
    with pytest.raises(config.Bad, match=says.replace("(", r"\(")):
        table(text)


def test_a_file_without_the_table_is_left_alone():
    assert config.table("[tool.other]\nx = 1") is None and config.table("not toml [") is None
    assert table("")["fail-on"] == []


def test_the_command_may_be_a_text_or_a_list(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "py").touch()
    assert config.command({"command": "bin/py -m 'a b'"}, tmp_path) == [str(tmp_path / "bin" / "py"), "-m", "a b"]
    assert config.command({"command": ["py", "-m"]}, tmp_path) == ["py", "-m"]


WATCH = ["app:charge", "app:later", "app:Gateway.pay", "app:Gateway.of", "app:Gateway.fee", "app:Order"]


def test_the_project_options_are_used_and_the_typed_ones_win(repo):
    conf = "[tool.pentimenti]\nbase = 'HEAD~1'\nwatch = %s\nfail-on = 'change'\ncommand = ['%s', '-m', 'pytest', '-q']\n" % (
        json.dumps(WATCH), sys.executable)
    repo.commit(app__py=APP, test_app__py=TEST, pyproject__toml=conf)
    repo.commit(app__py=APP.replace("RATE = 10", "RATE = 20"))
    code, out, err = pentimenti("--json", "r.json", "--no-cache")
    assert code == 1, out + err
    r = json.load(open(repo.path / "r.json"))
    assert r["schema"] == 1 and not r["warnings"], r["warnings"]
    assert sorted((e["title"], e["before"], e["after"]) for e in r["edits"]) == [
        ("Gateway.fee: amount", "10", "20"), ("Gateway.of: name", "a10", "a20"), ("Gateway.pay: amount", "10", "20"),
        ("Order: total", "10", "20"), ("charge: amount", "10", "20"), ("later: amount", "10", "20")]
    assert "WATCHED CALLS" in out
    code, out, err = pentimenti("HEAD", "--no-cache")               # what is typed wins
    assert code == 0 and "No change observed" in out, out + err
    code, out, err = pentimenti("--no-config", "HEAD~1", "--no-cache")
    assert code == 0 and "charge" not in out, out + err
    code, out, err = pentimenti("--no-config", "HEAD~1", "--watch", "app:charge", "--watch", "app:gone", "--watch", "nothere:f")
    assert "charge: amount" in out and "app:gone was not watched: app has no gone." in out, out + err
    assert "nothere:f was not watched: its module was not imported" in out


def test_a_change_cannot_ignore_itself(repo):
    conf = "[tool.pentimenti]\nwatch = ['app:charge', 'app:later']\nignore = [%s]\n"
    late, charge = "{where = 'later: amount', why = 'known'}", ", {where = 'charge: amount', why = 'trust me'}"
    repo.commit(app__py=APP, test_app__py=TEST, pyproject__toml=conf % late)
    repo.write("app.py", APP.replace("RATE = 10", "RATE = 20"))
    code, out, err = pentimenti("--no-cache")
    assert "1 change in behaviour" in out and "by the project's own rule 'later: amount' (known): later: amount." in out, out + err
    repo.write("pyproject.toml", conf % (late + charge))
    code, out, err = pentimenti("--no-cache")
    assert "charge: amount" in out and "the change edits the ignore rules of pyproject.toml" in out, out + err


def test_a_table_added_by_the_change_ignores_nothing(repo):
    repo.commit(app__py=APP, test_app__py=TEST)
    repo.write("app.py", APP.replace("RATE = 10", "RATE = 20"))
    repo.write("pyproject.toml", "[tool.pentimenti]\nwatch = ['app:charge']\nignore = [{where = 'charge', why = 'x y'}]\n")
    code, out, err = pentimenti("--no-cache")
    assert "charge: amount" in out and "the change edits the ignore rules" in out, out + err
    # The table says how the check runs: the app and its packages are the same
    assert "installed in this environment" not in out and "pyproject.toml changed" not in out
    repo.write("pyproject.toml", "[project]\nname = 'x'\nversion = '1'\n[tool.pentimenti]\nwatch = ['app:charge']\n")
    assert "pyproject.toml changed, but both versions ran" in pentimenti("--no-cache")[1]


def test_a_mistake_stops_before_any_run(repo):
    repo.commit(app__py=APP, test_app__py=TEST, pyproject__toml="[tool.pentimenti]\nbse = 'main'\n")
    code, out, err = pentimenti()
    assert code == 2 and "no option 'bse'" in err and "[1/3]" not in err


def test_the_table_is_found_from_a_folder_below(repo, monkeypatch):
    (repo.path / "deep").mkdir()
    repo.commit(app__py=APP, test_app__py=TEST, pyproject__toml="[tool.pentimenti]\nwatch = ['app:charge']\ncopy = ['.env']\n")
    repo.write("app.py", APP.replace("RATE = 10", "RATE = 20"))
    monkeypatch.chdir(repo.path / "deep")
    code, out, err = pentimenti("--no-cache")
    assert "charge: amount" in out and ".env, which pyproject.toml says to copy, is not here" in out, out + err


def test_the_demo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, out, err = pentimenti("--demo")
    assert code == 0, out + err
    for line in ("6 changes in behaviour, seen in 2 of 2 scenarios.", "emails a new recipient: orders@old-partner.example",
                 "INSERT orders: total has a new value", "UPDATE stock: left_ has a new value"):
        assert line in out, out
    assert not list(tmp_path.iterdir())


def test_what_is_not_a_plain_function_stays_what_it_is(repo):
    app = """
import functools
class Task:
    def __call__(self, n): return n
    def delay(self, n): return self(n)
task = Task()
@functools.lru_cache
def cached(n): return n
class QuerySet:
    query = "SELECT 1"
    def _fetch_all(self): pass
    def __repr__(self): raise SystemExit("the query ran")
def show(rows, more): return 1
def go():
    task.delay(1); cached(1); cached.cache_clear(); show(QuerySet(), [QuerySet()])
    show()
"""
    test = "import app, pytest\ndef test_go():\n    with pytest.raises(TypeError, match='missing 2 required'):\n        app.go()\n"
    repo.commit(app__py=app, test_app__py=test)
    repo.write("app.py", app.replace("SELECT 1", "SELECT 2"))
    code, out, err = pentimenti("--no-cache", *[x for n in ("task", "cached", "show", "Task.__init__") for x in ("--watch", f"app:{n}")])
    assert "app:task was not watched: it is not a plain function but an object of type Task" in out, out + err
    assert "app:cached was not watched: it is not a plain function but an object of type _lru_cache_wrapper" in out
    assert "was: <QuerySet SELECT 1>" in out and "now: <QuerySet SELECT 2>" in out


def test_an_argument_with_a_secret_name_is_a_fingerprint(repo):
    app = "def login(user, password, more=None): return 1\ndef go(): login('ada', 'hunter2', {'n': 1})\n"
    repo.commit(app__py=app, test_app__py="import app\ndef test_go():\n    app.go()\n")
    repo.write("app.py", app.replace("hunter2", "hunter3"))
    code, out, err = pentimenti("--no-cache", "--watch", "app:login", "--json", "r.json")
    assert "login: password" in out and "was: sha1:" in out, out + err
    assert "hunter" not in out + open(repo.path / "r.json").read()


def test_the_variables_the_tests_need(repo, monkeypatch):
    app = APP.replace('return "same"', "return os.environ['GREETING']").replace("import asyncio", "import os, asyncio")
    table = '[tool.pentimenti]\nenv = {GREETING = "same"}\n'
    repo.commit(app__py=app, test_app__py=TEST, pyproject__toml=table)
    assert "No change observed in 1 scenario" in pentimenti()[1]
    monkeypatch.setenv("GREETING", "other")             # what is set already wins
    code, out, err = pentimenti()
    assert "every scenario fails on base" in out and "reusing" not in err, out + err
