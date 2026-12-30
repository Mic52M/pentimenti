import io
import json
import os
import subprocess
import sys
import zipfile

import pytest

os.environ.setdefault("PENTIMENTI_OUT", os.path.join(os.path.dirname(__file__), "_unused"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject"))
import pentimenti_recorder as rec  # noqa: E402

if os.environ.get("PENTIMENTI_OUT", "").endswith("_unused"):
    del os.environ["PENTIMENTI_OUT"]


def zipped(text, when):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("recipe.json", date_time=when), text)
    return buf.getvalue()


def test_a_zip_is_recorded_by_its_content_not_its_bytes():
    a = rec._plain(zipped('{"name": "pie"}', (2026, 1, 1, 10, 0, 0)))
    b = rec._plain(zipped('{"name": "pie"}', (2026, 1, 1, 10, 0, 6)))
    assert a == b and "recipe.json" in a and '"pie"' in a, (a, b)
    assert rec._plain(zipped('{"name": "cake"}', (2026, 1, 1, 10, 0, 0))) != a


def test_other_binary_data_is_recorded_by_size():
    assert rec._plain(bytes([0xFF, 0xD8, 0xFF, 0x00]) * 10) == "<40 bytes of binary data, sha1 9c4f1d74>"


def test_text_bytes_are_still_text():
    assert rec._plain("héllo".encode()) == "héllo"


def test_a_zip_of_mostly_text_is_still_read_as_a_zip():
    text = '{"name": "pie", "notes": "' + "x" * 5000 + '"}'
    a = rec._plain(zipped(text, (2026, 1, 1, 10, 0, 0)))
    assert a == rec._plain(zipped(text, (2026, 1, 1, 10, 0, 6))) and a.startswith("zip ")


def test_vary_is_not_recorded(monkeypatch):
    """Compression middleware adds Vary once a body grows past a size: it says nothing about behaviour."""
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append(f))
    rec._response("GET", "/x", 200, {"vary": "Accept-Encoding", "cache-control": "no-store"}, b"{}")
    assert got[0]["headers"] == {"cache-control": "no-store"}


def test_the_machine_name_is_not_recorded():
    import socket
    host = socket.gethostname()
    assert host not in rec._plain(f"host='{host}' level=40") or len(host) < 4


def test_a_long_failure_keeps_the_line_that_names_it(monkeypatch, tmp_path):
    monkeypatch.setattr(rec, "OUT", str(tmp_path))
    rec.begin("t")
    cur = rec._current
    page = "b'" + "<div>x</div>\\n" * 400 + "'"
    rec.end(False, "Traceback\n  File x\nAssertionError: Couldn't find '/fail' in the following response\n" + page)
    assert "AssertionError: Couldn't find '/fail'" in cur["error"]


def test_email_attachments_are_recorded_by_name_type_and_size(monkeypatch):
    from email.mime.text import MIMEText
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append(f))
    m = MIMEText("hello")
    m.add_header("Content-Disposition", "attachment", filename="ping.eml")
    assert rec._attachments([("report.csv", "a,b\n1,2\n", "text/csv"), m]) == [
        "report.csv (text/csv, 8 bytes)", "ping.eml (text/plain)"]


def test_request_headers_are_recorded_by_fingerprint_not_value():
    h = rec._sent({"Authorization": "Bearer s3cret", "Accept": "application/json"})
    assert set(h) == {"authorization", "accept"} and "s3cret" not in str(h)
    assert h != rec._sent({"Authorization": "Bearer other", "Accept": "application/json"})


def test_request_headers_as_pairs_are_read_too():
    assert set(rec._sent([(b"Authorization", b"Bearer x")])) == {"authorization"}


def test_credentials_are_sent_with_an_authorization_header_or_a_cookie():
    assert rec._creds({"Authorization": "Bearer x"}) == "sent"
    assert rec._creds([(b"cookie", b"session=1")]) == "sent"
    assert rec._creds({"accept": "*/*"}) == "none"
    assert rec._creds({}, cookies={"sessionid": "1"}) == "sent"


def test_a_cookie_the_response_sets_is_not_counted_as_sent_with_the_request(monkeypatch):
    # Django's test client stores the response's cookies before the recorder sees it: the first
    # request of a login carried nothing, though the client's jar holds a session afterwards.
    from django.conf import settings
    if not settings.configured:
        settings.configure()
    from django.http import HttpResponse
    from django.test import client
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append(f))

    def answer(self, **req):
        sent = client.WSGIRequest(self._base_environ(**req))      # built before the answer, as Django does
        r = HttpResponse("ok")
        r.set_cookie("sessionid", "s" * 32)
        self.cookies.update(r.cookies)
        r.wsgi_request = sent
        return r
    monkeypatch.setattr(client.Client, "request", answer)
    rec.p_django_client(client)
    c = client.Client()
    c.get("/api/")
    c.get("/api/")
    assert [g["credentials"] for g in got] == ["none", "sent"], got


def test_the_html_part_of_an_email_is_recorded(monkeypatch):
    from django.conf import settings
    if not settings.configured:
        settings.configure()
    from django.core import mail
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append(f))
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self, *a, **k: 1)      # no real mailer
    rec.p_django_mail(mail)
    m = mail.EmailMultiAlternatives("Invite", "plain", "a@x.io", ["b@x.io"])
    m.attach_alternative("<p>Join <span>x</span></p>", "text/html")
    m.send()
    assert got[0]["html"] == "<p>Join <span>x</span></p>", got


def test_the_steps_inside_rmtree_are_not_recorded_one_by_one(monkeypatch, tmp_path):
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append(ident))
    monkeypatch.setattr(rec, "_current", {"effects": []})
    (tmp_path / "d").mkdir()
    (tmp_path / "x.txt").write_text("x")
    rec._audit("shutil.rmtree", (str(tmp_path / "d"), None))
    rec._audit("os.rmdir", ("images", 7))
    rec._audit("os.remove", ("a.png", 7))
    rec._audit("os.remove", (str(tmp_path / "x.txt"), None))
    assert got == [f"rmtree {tmp_path}/d", f"remove {tmp_path}/x.txt"], got


def test_os_system_and_the_environment_given_to_a_process_are_recorded(monkeypatch):
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append((kind, ident, f)))
    monkeypatch.setattr(rec, "_current", {"effects": []})
    rec._audit("os.system", (b'logger "x"; touch pwn',))
    env = dict(os.environ, NAME="db backup", API_TOKEN="s3cret")
    rec._audit("subprocess.Popen", ("/bin/sh", ["/bin/sh", "-c", 'logger "$NAME"'], None, env))
    assert got[0] == ("process", "sh", {"argv": ["/bin/sh", "-c", 'logger "x"; touch pwn']}), got
    kind, ident, f = got[1]
    assert f["env"]["NAME"] == "db backup" and "s3cret" not in str(f) and "API_TOKEN" in f["env"], f
    assert "PATH" not in f["env"], f            # inherited unchanged: not the code's doing


def test_a_raw_smtp_message_is_recorded_like_any_email():
    # smtplib gets the whole message as text: read its headers, so the report names the email
    # by recipients and subject, as it does for Django's, and a claim about an email finds it.
    from email.message import EmailMessage
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Your flag was accepted", "ctf@x.io", "user@x.io"
    m.set_content("Well done")
    m.add_alternative("<p>Well done</p>", subtype="html")
    e = rec._smtp_email("ctf@x.io", ["user@x.io"], m.as_string())
    assert e == {"subject": "Your flag was accepted", "to": ["user@x.io"], "sender": "ctf@x.io",
                 "body": "Well done\n", "html": "<p>Well done</p>\n"}, e
    assert rec._smtp_email("a@x.y", "b@x.y", "hi") == {"subject": None, "to": ["b@x.y"], "sender": "a@x.y", "body": "hi"}


def test_a_random_generator_made_without_a_seed_is_pinned_too(tmp_path):
    # random.Random() and Faker's own generator seed themselves from the system, not from os.urandom:
    # fake data made outside a scenario (Django's setUpClass) differed run to run (Baby Buddy)
    import os, subprocess, sys
    inject = os.path.dirname(rec.__file__)
    env = dict(os.environ, PYTHONPATH=inject, PENTIMENTI_OUT=str(tmp_path), PENTIMENTI_SEED="1")
    code = "import random; print(random.Random().random(), random.Random(5).random())"
    runs = {subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
            for _ in range(2)}
    assert len(runs) == 1, runs
    import random
    assert runs.pop().split()[1] == str(random.Random(5).random())      # a seed given is kept


def test_a_call_made_with_the_standard_library_is_recorded_once(monkeypatch):
    # urllib.request and http.client went unrecorded (Baby Buddy's webhooks); requests goes through
    # urllib3, itself built on http.client, and must still show once
    import http.client, threading, urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import requests

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/hook?x=1"
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append((kind, ident, f.get("status"), f.get("body"))))
    monkeypatch.setattr(http.client.HTTPConnection, "request", http.client.HTTPConnection.request)
    monkeypatch.setattr(http.client.HTTPConnection, "getresponse", http.client.HTTPConnection.getresponse)
    monkeypatch.setattr(requests.Session, "send", requests.Session.send)
    rec.p_http_client(http.client)
    rec.p_requests(requests.sessions)
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=b'{"a":1}', method="POST")).read()
        requests.post(url, data=b'{"b":2}')
        try:
            urllib.request.urlopen("http://127.0.0.1:1/down", timeout=2)
        except OSError:
            pass
    finally:
        server.shutdown()
    assert got == [("http", "POST 127.0.0.1/hook", 201, b'{"a":1}'), ("http", "POST 127.0.0.1/hook", 201, b'{"b":2}'),
                   ("http", "GET 127.0.0.1/down", "raised ConnectionRefusedError", None)], got


def _run(tmp_path, body, setup=""):
    """The effects of a pytest file, as (text, undone), recorded in a process of its own."""
    (tmp_path / "test_x.py").write_text(setup + body)
    inject = os.path.dirname(rec.__file__)
    env = {**os.environ, "PYTHONPATH": inject, "PENTIMENTI_OUT": str(tmp_path / "out")}
    (tmp_path / "out").mkdir()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "pentimenti_pytest", "-p", "no:cacheprovider", "test_x.py"],
                       cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    out = {}
    for f in (tmp_path / "out").glob("*.jsonl"):
        for line in f.read_text().splitlines():
            d = json.loads(line)
            out[d["scenario"].split("::")[-1]] = [
                bool(e[2].get("undone")) for e in d["effects"] if e[0] == "sql" and e[2]["text"].startswith("INSERT")]
    return out


def test_sqlalchemy_writes_undone_by_a_rollback_are_marked(tmp_path):
    out = _run(tmp_path, '''
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
engine = create_engine("sqlite:///x.db")
with engine.begin() as c:
    c.execute(text("CREATE TABLE t (a INTEGER)"))
add = lambda s, n: s.execute(text("INSERT INTO t VALUES (:n)"), {"n": n})

def test_commit():
    with Session(engine) as s:
        add(s, 1); s.commit(); s.rollback()

def test_rollback():
    with Session(engine) as s:
        add(s, 1); s.commit(); add(s, 2); s.rollback(); add(s, 3); s.commit()

def test_never_committed():
    with Session(engine) as s:
        add(s, 1)

def test_savepoint():
    with Session(engine) as s:
        add(s, 1)
        n = s.begin_nested(); add(s, 2); n.rollback()
        n = s.begin_nested(); add(s, 3); n.commit()
        s.commit()

def test_autocommit():
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        add(c, 1); c.rollback()

@pytest.fixture
def undone_after():
    with engine.connect() as c:
        tx = c.begin()
        yield c
        tx.rollback()

def test_a_fixture_that_rolls_back(undone_after):
    add(undone_after, 1)
''')
    assert out == {"test_commit": [False], "test_rollback": [False, True, False], "test_never_committed": [True],
                   "test_savepoint": [False, True, False], "test_autocommit": [False],
                   "test_a_fixture_that_rolls_back": [False]}


def test_django_writes_undone_by_a_rollback_are_marked(tmp_path):
    pytest.importorskip("django")
    out = _run(tmp_path, '''
class Scenarios:
    def test_commit(self):
        with transaction.atomic():
            add(1)

    def test_rollback(self):
        add(1)
        try:
            with transaction.atomic():
                add(2)
                raise KeyError
        except KeyError:
            pass
        add(3)

    def test_inner(self):
        with transaction.atomic():
            add(1)
            try:
                with transaction.atomic():
                    add(2)
                    raise KeyError
            except KeyError:
                pass

class TestInside(Scenarios, TestCase): pass
class TestReal(Scenarios, TransactionTestCase):
    test_real_commit, test_real_rollback, test_real_inner = Scenarios.test_commit, Scenarios.test_rollback, Scenarios.test_inner
''', '''
import django
from django.conf import settings
settings.configure(DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "x.db"}})
django.setup()
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
with connection.cursor() as c:
    c.execute("CREATE TABLE t (a INTEGER)")
def add(n):
    with connection.cursor() as c:
        c.execute("INSERT INTO t VALUES (%s)", [n])
''')
    want = {"commit": [False], "rollback": [False, True, False], "inner": [False, True]}
    assert out == {f"test_{r}{k}": v for r in ("", "real_") for k, v in want.items()}


def test_sqlite3_writes_undone_by_a_rollback_are_marked(tmp_path):
    out = _run(tmp_path, '''
import sqlite3
def db(**k):
    c = sqlite3.connect(":memory:", **k)
    c.execute("CREATE TABLE t (a INTEGER)")
    return c
INS = "INSERT INTO t VALUES (1)"

def test_methods():
    c = db(); c.execute(INS); c.commit(); c.execute(INS); c.rollback(); c.rollback()

def test_with():
    c = db()
    with c:
        c.execute(INS)
    try:
        with c:
            c.execute(INS)
            raise KeyError
    except KeyError:
        pass

def test_statements():
    c = db(isolation_level=None)
    c.execute(INS); c.execute("BEGIN"); c.execute(INS)
    c.execute("SAVEPOINT a"); c.execute(INS); c.execute("ROLLBACK TO a"); c.execute("COMMIT")
    c.execute(INS); c.rollback()
''')
    assert out == {"test_methods": [False, True], "test_with": [False, True], "test_statements": [False, False, True, False]}


STREAM = """from flask import Flask
app = Flask(__name__)
pulled = []
@app.get('/endless')
def endless():
    def gen():
        while len(pulled) < 100000:     # a stream read ahead fails the test instead of never ending
            pulled.append(1)
            yield 'V event;'
    return app.response_class(gen(), mimetype='text/event-stream')
@app.get('/export')
def export():
    return app.response_class((f'row {i} V;' for i in range(3)), mimetype='text/csv')
"""
STREAM_TESTS = """import app
get = lambda path: app.app.test_client().get(path)
def test_not_read():
    app.pulled.clear()
    assert get('/endless').status_code == 200
    assert len(app.pulled) <= 1     # the test client reads the first piece itself
def test_read_in_part():
    r = get('/endless')
    next(r.response), next(r.response)
    r.close()
def test_read_whole():
    assert get('/export').text.startswith('row 0')
"""


def test_a_streamed_response_is_recorded_as_far_as_the_test_reads_it(tmp_path):
    pytest.importorskip("flask")
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text(STREAM.replace("V", "old"))
    (tmp_path / "test_app.py").write_text(STREAM_TESTS)
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(STREAM.replace("V", "new"))
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--json", "o.json"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    data = json.load(open(tmp_path / "o.json"))
    assert not data["broken"] and not data["failing_base"], r.stdout
    edits = {e["title"]: e for e in data["edits"]}
    assert set(edits) == {"GET /endless: body", "GET /export: body"}, r.stdout
    assert "new event;new event;" in json.dumps(edits["GET /endless: body"]), edits


def test_a_log_shared_by_parallel_workers_is_not_one_test_s(tmp_path, monkeypatch):
    """CTFd's workers add to the same log files: 94 of its 760 tests changed with the code left as it was."""
    log = tmp_path / "app.log"
    log.write_text("before\n")

    def written(appends):
        effect = {}
        note = rec._Written(str(log), effect, appends)
        log.write_text(log.read_text() + "mine\nof another worker\n")
        note.settle()
        return effect.get("content")
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    assert written(True) == "mine\nof another worker\n"          # alone, all that was added is the test's
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    assert written(True) is None
    assert written(False).startswith("before")                  # a file written whole belongs to who writes it


def test_names_left_in_the_temporary_folder_do_not_run_out(tmp_path):
    """The same seed draws the same names: after 20 runs that left a file behind, datasette's tests got no name."""
    import subprocess
    inject = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject"))
    code = ("import os, tempfile\nf, a = tempfile.mkstemp(); os.close(f)\nb = tempfile.mktemp(); open(b, 'w').close()\n"
            "print(os.path.basename(a), os.path.basename(b), os.path.basename(tempfile.mkdtemp()))")
    seen = []
    for i in range(50):
        (tmp_path / "out").mkdir(exist_ok=True), (tmp_path / "tmp").mkdir(exist_ok=True)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={
            **os.environ, "PYTHONPATH": inject, "PENTIMENTI_OUT": str(tmp_path / "out"), "PENTIMENTI_SEED": "1", "TMPDIR": str(tmp_path / "tmp")})
        assert r.returncode == 0, (i, r.stderr[-500:])
        seen += r.stdout.split()
    assert len(set(seen)) == 150
    empty = {**os.environ, "PYTHONPATH": inject, "PENTIMENTI_OUT": str(tmp_path / "out"), "PENTIMENTI_SEED": "1"}
    first = []
    for d in "ab":
        (tmp_path / d).mkdir()
        first.append(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**empty, "TMPDIR": str(tmp_path / d)}).stdout)
    assert first[0] == first[1] != ""       # where nothing was left, the names repeat


def test_which_django_scenarios_move_the_ids_on_sqlite(tmp_path):
    """TestCase takes them back with its rollback, TransactionTestCase empties the tables and the counters go on."""
    pytest.importorskip("django")
    (tmp_path / "test_it.py").write_text("""
import django
from django.conf import settings
settings.configure(DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "x.db"}})
django.setup()
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
with connection.cursor() as c:
    c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, a INTEGER)")
class Inside(TestCase):
    def test_it(self):
        with transaction.atomic(), connection.cursor() as c:
            c.execute("INSERT INTO t (a) VALUES (1)")
class Real(TransactionTestCase):
    def test_it(self):
        with transaction.atomic(), connection.cursor() as c:
            c.execute("INSERT INTO t (a) VALUES (1)")
    def test_reads(self):
        with connection.cursor() as c:
            c.execute("SELECT a FROM t")
""")
    out = tmp_path / "out"
    out.mkdir()
    inject = os.path.dirname(rec.__file__)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "pentimenti_pytest", "test_it.py"], cwd=tmp_path, capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": inject, "PENTIMENTI_OUT": str(out), "PENTIMENTI_SEED": "1"})
    got = {d["scenario"].split("::", 1)[1]: d.get("ids_grow", False) for f in out.glob("*.jsonl") for d in map(json.loads, f.open())}
    assert got == {"Inside::test_it": False, "Real::test_it": True, "Real::test_reads": False}, r.stdout


def test_an_elapsed_time_padded_to_a_width():
    """`{took:6.2f}ms` writes a space less when the number is a digit longer."""
    assert rec._untimed("  5.21ms / 12 queries") == rec._untimed(" 10.21ms / 12 queries") == "<n>ms / 12 queries"
    assert rec._untimed("took   5 ms") == rec._untimed("took 100 ms") == "took <n> ms"
    assert rec._untimed("a  3 b") == "a  3 b"


def test_a_mocked_clock_is_not_an_effect(tmp_path):
    """changedetection.io puts a mock in place of time.monotonic, and its threads read it too, now and then."""
    (tmp_path / "test_it.py").write_text(
        "import time\nfrom unittest import mock\n"
        "@mock.patch('time.perf_counter', return_value=5)\n"
        "def test_it(clock):\n"
        "    with mock.patch('time.monotonic', return_value=7), mock.patch('time.time', mock.Mock(return_value=8)), mock.patch('time.sleep') as wait:\n"
        "        assert (time.monotonic(), time.time(), time.perf_counter()) == (7, 8, 5)\n"
        "        time.sleep(3)\n"
        "    assert clock.call_count == 1 and wait.call_count == 1\n"
        "    class shop: time = None\n"
        "    with mock.patch.object(shop, 'time') as own:\n        shop.time(4)\n")
    env = dict(os.environ, PENTIMENTI_OUT=str(tmp_path / "out"), PYTHONPATH=os.path.dirname(rec.__file__), PYTEST_PLUGINS="pentimenti_pytest")
    (tmp_path / "out").mkdir()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_it.py"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    said = [json.loads(l) for p in (tmp_path / "out").glob("*.jsonl") for l in open(p)]
    assert [(name, f["args"]) for s in said for kind, name, f, *_ in s.get("effects", []) if kind == "mock"] == [("sleep", ["3"]), ("time", ["4"])]


def test_two_copies_on_the_path_start_once(tmp_path):
    """The tests of a project that run pentimenti themselves: each copy ran the other's start-up file, a thousand times over."""
    import shutil
    one, two, own = os.path.dirname(os.path.abspath(rec.__file__)), tmp_path / "two", tmp_path / "own"
    shutil.copytree(one, two)
    own.mkdir()
    (own / "sitecustomize.py").write_text("import sys\nsys.own = getattr(sys, 'own', 0) + 1\n")
    (tmp_path / "out").mkdir()
    env = dict(os.environ, PENTIMENTI_OUT=str(tmp_path / "out"), PYTHONPATH=os.pathsep.join([one, str(two), str(own)]))
    code = "import sys, pentimenti_recorder as r; print(r.__file__, sum(type(f).__name__ == '_Hook' for f in sys.meta_path), sys.own)"
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert r.stdout.split() == [os.path.join(one, "pentimenti_recorder.py"), "1", "1"] and not r.stderr, (r.stdout, r.stderr)
