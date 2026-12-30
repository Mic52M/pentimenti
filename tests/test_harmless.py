"""A probe may not change what the app does: the same program prints the same with the recorder and without it."""
import os
import subprocess
import sys

import pytest

INJECT = os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject")
CASES = {
    "sqlite3": """
import sqlite3
c = sqlite3.connect(":memory:")
c.row_factory = sqlite3.Row
show("create", c.execute("create table t (a integer primary key, b)").description)
cur = c.executemany("insert into t (b) values (?)", ((x,) for x in "abc"))
show("many", cur.rowcount, cur.lastrowid, cur.connection is c, isinstance(cur, sqlite3.Cursor))
show("map", c.executemany("insert into t (b) values (?)", map(lambda x: (x,), "de")).rowcount)
show("iter", c.executemany("insert into t (b) values (:b)", iter([{"b": 1}, {"b": 2}])).rowcount)
show("none", c.executemany("insert into t (b) values (?)", iter(())).rowcount)
show("set", c.executemany("insert into t (b) values (?)", {("z",)}).rowcount)
show("rows", [dict(r) for r in c.execute("select * from t")], c.in_transaction, c.total_changes)
show("returning", [tuple(r) for r in c.execute("insert into t (b) values (?) returning a, b", ("r",))])
def broken():
    yield ("ok",)
    raise RuntimeError("in the middle")
attempt("generator that fails", lambda: c.executemany("insert into t (b) values (?)", broken()))
show("kept before it failed", c.execute("select count(*) from t").fetchone()[0])
attempt("rows of another size", lambda: c.executemany("insert into t (b) values (?)", ((1, 2) for _ in "a")))
attempt("no iterable", lambda: c.executemany("insert into t (b) values (?)", 5))
attempt("no parameters", lambda: c.executemany("insert into t (b) values (?)"))
attempt("a select", lambda: c.executemany("select ?", iter([(1,)])))
attempt("syntax", lambda: c.execute("selekt 1"))
attempt("wrong count", lambda: c.execute("select ?", ()))
attempt("a generator for one row", lambda: c.execute("select ?", (x for x in "a")))
attempt("not text", lambda: c.execute(None))
endless = c.executemany("insert into t (b) values (?)", zip(range(3)))
show("zip", endless.rowcount)
c.commit()
with c:
    c.execute("insert into t (b) values ('kept')")
try:
    with c:
        c.execute("insert into t (b) values ('lost')")
        raise KeyError("x")
except KeyError:
    pass
show("with", [r[0] for r in c.execute("select b from t where b in ('kept', 'lost')")], c.in_transaction)
show("script", c.executescript("create table u (x); insert into u values (1); insert into u values (2);").rowcount, c.execute("select count(*) from u").fetchone()[0])
attempt("script that fails", lambda: c.executescript("insert into u values (3); nonsense;"))
show("after it", c.execute("select count(*) from u").fetchone()[0])
class Mine(sqlite3.Connection):
    def cursor(self, *a):
        show("my cursor")
        return super().cursor(*a)
d = sqlite3.connect(":memory:", factory=Mine)
show("factory", type(d).__name__, d.execute("select 1").fetchone(), d.cursor().execute("select 2").fetchone())
class MyCursor(sqlite3.Cursor):
    pass
show("cursor factory", type(c.cursor(MyCursor)).__name__, type(c.cursor(factory=MyCursor)).__name__)
c.create_function("twice", 1, lambda x: x * 2)
c.create_collation("back", lambda a, b: (a < b) - (a > b))
show("function", c.execute("select twice(4)").fetchone()[0], [r[0] for r in c.execute("select x from u order by cast(x as text) collate back")])
e = sqlite3.connect(":memory:"); c.backup(e); show("backup", e.execute("select count(*) from u").fetchone())
show("iterdump", len(list(e.iterdump())))
import datetime, warnings
with warnings.catch_warnings(record=True) as said:
    warnings.simplefilter("always")
    for run in (c.execute, c.cursor().execute):
        run("select ?", (datetime.date(2030, 1, 2),))
show("warnings", [(w.category.__name__, w.filename, w.lineno) for w in said])
c.close(); attempt("closed", lambda: c.execute("select 1")); attempt("closed many", lambda: c.executemany("select ?", iter([(1,)])))
""",
    "files and processes": """
import os, pathlib, shutil, subprocess, tempfile
d = pathlib.Path(tempfile.mkdtemp())
attempt("mkdir twice", lambda: [(d / "a").mkdir(), (d / "a").mkdir()][0].x)
(d / "a").mkdir(exist_ok=True)
attempt("exclusive", lambda: [open(d / "f", "x").close(), open(d / "f", "x")][1])
attempt("missing", lambda: os.remove(d / "none"))
attempt("rmtree", lambda: shutil.rmtree(d / "none"))
with open(d / "f", "w") as f:
    show("write", f.write("abc"), f.tell())
with open(d / "f", "a+") as f:
    f.write("def"); f.seek(0); show("append", f.read())
with open(d / "f", "r+b") as f:
    f.write(b"X"); show("plus", f.read())
os.rename(d / "f", d / "g"); show("renamed", (d / "g").read_text(), (d / "f").exists())
show("run", subprocess.run(["cat"], input="in", capture_output=True, text=True).stdout, subprocess.run("exit 3", shell=True).returncode)
attempt("no program", lambda: subprocess.run(["/no/such"]))
p = subprocess.Popen((x for x in ["echo", "a"]) and ["echo", "a"], stdout=subprocess.PIPE); show("popen", p.communicate()[0], p.wait())
show("system", os.system("exit 2")); shutil.rmtree(d); show("gone", d.exists())
""",
    "network": """
import http.client, http.server, io, socket, smtplib, threading, urllib.error, urllib.request
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = self.headers.get("Content-Length")
        if n: body = self.rfile.read(int(n))
        else:
            body = b""
            while (k := int(self.rfile.readline(), 16)): body += self.rfile.read(k); self.rfile.readline()
            self.rfile.readline()
        self.send_response(200 if b"bad" not in body else 400); self.send_header("X-A", "1"); self.end_headers(); self.wfile.write(b"got " + body)
    do_PUT = do_POST
    def log_message(self, *a): pass
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{s.server_port}/x"
show("bytes", urllib.request.urlopen(url, b"one").read())
show("generator", urllib.request.urlopen(urllib.request.Request(url, (x for x in [b"a", b"b"]), method="PUT")).read())
show("file", urllib.request.urlopen(urllib.request.Request(url, io.BytesIO(b"filed"))).read())
try: urllib.request.urlopen(url, b"bad")
except urllib.error.HTTPError as e: show("error", e.code, e.read())
c = http.client.HTTPConnection("127.0.0.1", s.server_port)
for body in (b"raw", iter([b"i", b"j"]), "text", None):
    c.request("POST", "/", body, {"Content-Length": "0"} if body is None else {}); r = c.getresponse(); show("client", r.status, r.getheader("X-A"), r.read())
attempt("refused", lambda: urllib.request.urlopen("http://127.0.0.1:1/"))
a, b = socket.socketpair(); a.sendall(b"hi"); show("pair", b.recv(9)); a.close(); show("eof", b.recv(9))
class Mail(threading.Thread):
    def run(self):
        l = self.l; k, _ = l.accept(); f = k.makefile("rwb", 0); f.write(b"220 x\\r\\n"); self.seen = []
        while line := f.readline():
            self.seen.append(line)
            if line[:4].lower() == b"data":
                f.write(b"354 go\\r\\n")
                while (t := f.readline()) != b".\\r\\n": self.seen.append(t)
            f.write(b"250 ok\\r\\n" if line[:4].lower() != b"quit" else b"221 bye\\r\\n")
for to in ("a@x.io", ["a@x.io", "b@x.io"], {"c@x.io": 1}.keys(), (x for x in ["d@x.io"])):
    m = Mail(); m.l = socket.create_server(("127.0.0.1", 0)); m.start()
    q = smtplib.SMTP("127.0.0.1", m.l.getsockname()[1], local_hostname="me")
    attempt("mail", lambda: show("refused", q.sendmail("f@x.io", to, "Subject: s\\n\\nbody")))
    try: q.quit()
    except Exception: pass
    m.join(5); show("smtp", [x for x in m.seen if x[:4].lower() != b"quit"])
""",
    "logging": """
import io, logging
out = io.StringIO(); log = logging.getLogger("app"); h = logging.StreamHandler(out)
h.setFormatter(logging.Formatter("%(levelname)s %(funcName)s %(lineno)d %(message)s")); log.addHandler(h); log.setLevel("INFO"); log.propagate = False
asked = []
class Costly:
    def __str__(self): asked.append(1); return "costly"
def go():
    log.info("plain"); log.warning("%s and %d", "a", 3); log.info("%(k)s", {"k": 1}); log.debug("off %s", Costly()); log.info("rows %s", (x for x in "ab").__class__.__name__)
    try: 1 / 0
    except ZeroDivisionError: log.exception("failed")
go(); show(out.getvalue()); show("asked when off", len(asked))
""",
    "loguru": """
import io, logging, re
from loguru import logger
out = io.StringIO(); logger.remove(); logger.add(out, format="{level} {name} {function} {line} {message} {extra} {exception}", level="INFO")
asked = []
def wrapped(*a): logger.opt(depth=1).info("from the caller {}", *a)
@logger.catch(message="caught {record[function]}")
def breaks(): 1 / 0
class Hand(logging.Handler):
    def emit(self, r):
        import inspect
        f, n = inspect.currentframe(), 0
        while f and (n == 0 or f.f_code.co_filename == logging.__file__): f = f.f_back; n += 1
        logger.opt(depth=n, exception=r.exc_info).log(r.levelname, r.getMessage())
def go():
    logger.info("plain"); logger.bind(a=1).warning("{} and {b}", "a", b=3); logger.opt(lazy=True).debug("off {}", lambda: asked.append(1)); wrapped(5)
    logger.opt(colors=True).info("<red>x</red> {}", 1); logger.patch(lambda r: r["extra"].update(p=1)).info("patched"); logger.log("SUCCESS", "done"); logger.opt(raw=True).info("raw\\n")
    try: 1 / 0
    except ZeroDivisionError: logger.exception("failed")
    breaks(); log = logging.getLogger("std"); log.addHandler(Hand()); log.propagate = False; log.warning("handed %s", 1)
    logger.disable("__main__"); logger.info("off"); logger.enable("__main__")
    attempt("level", lambda: logger.log("NOPE", "x")); attempt("format", lambda: logger.info("{x}", 1))
go(); show(re.sub('0x[0-9a-f]+|"<string>", line .*', "", out.getvalue())); show("asked when off", len(asked))
""",
    "structlog": """
import asyncio, io, logging, structlog
from structlog.testing import capture_logs
out = io.StringIO()
def drop(_, name, e):
    if e.get("drop"): raise structlog.DropEvent
    return e
structlog.configure(processors=[drop, structlog.processors.CallsiteParameterAdder({structlog.processors.CallsiteParameter.FUNC_NAME, structlog.processors.CallsiteParameter.LINENO}),
    structlog.processors.format_exc_info, structlog.processors.KeyValueRenderer(sort_keys=True)], logger_factory=structlog.PrintLoggerFactory(out), wrapper_class=structlog.make_filtering_bound_logger(20))
log = structlog.get_logger().bind(shop="a")
def go():
    log.info("plain", n=1); log.debug("off"); log.warning("%s and %d", "a", 3); log.info("gone", drop=True)
    try: 1 / 0
    except ZeroDivisionError: log.exception("failed")
    asyncio.run(log.ainfo("later", n=2))
    with capture_logs() as c: log.info("captured", n=3)
    show(c)
go(); show(out.getvalue())
""",
    "http libraries": """
import asyncio, http.server, io, threading
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = self.headers.get("Content-Length")
        if n: body = self.rfile.read(int(n))
        else:
            body = b""
            while (k := int(self.rfile.readline(), 16)): body += self.rfile.read(k); self.rfile.readline()
            self.rfile.readline()
        self.send_response(200); self.send_header("X-A", "1"); self.end_headers(); self.wfile.write(b"got " + body)
    do_GET = lambda self: (self.send_response(200), self.end_headers(), self.wfile.write(b"one\\ntwo\\n"))
    def log_message(self, *a): pass
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{s.server_port}/x"; parts = lambda: (x for x in [b"a", b"b"])
import requests
show("requests", requests.post(url, data=parts()).content, requests.post(url, data=io.BytesIO(b"file")).content, requests.post(url, data=(p for p in [b"z"])).content)
r = requests.get(url, stream=True); show("requests stream", r.raw._fp_bytes_read, list(r.iter_lines())); attempt("read twice", lambda: r.raw.read())
attempt("requests refused", lambda: type(requests.get("http://127.0.0.1:1/")))
import httpx
show("httpx", httpx.post(url, content=parts()).content, httpx.post(url, files={"f": ("n", io.BytesIO(b"up"))}).status_code)
with httpx.stream("GET", url) as r:
    show("httpx stream", r.is_stream_consumed, list(r.iter_lines())); attempt("httpx read", lambda: r.read())
async def more():
    async def feed():
        for x in (b"m", b"n"): yield x
    async with httpx.AsyncClient() as c:
        show("httpx async", (await c.post(url, content=feed())).content)
        async with c.stream("GET", url) as r: show("async stream", r.is_stream_consumed, [l async for l in r.aiter_lines()])
    import aiohttp
    async with aiohttp.ClientSession() as c:
        async with c.post(url, data=feed()) as r: show("aiohttp", r.status, await r.read())
        async with c.get(url, params=[("q", "1"), ("q", "2")]) as r: show("aiohttp params", str(r.url.query_string), await r.content.readline())
        async with c.get(url, headers=iter([("X-B", "1")])) as r: show("aiohttp headers", dict(r.request_info.headers).get("X-B"))
    rd, wr = await asyncio.open_connection("127.0.0.1", s.server_port)
    wr.writelines(x for x in [b"GET / HTTP/1.0\\r\\n", b"\\r\\n"]); show("streams", (await rd.read())[-8:]); wr.close()
asyncio.run(more())
import urllib3
show("urllib3", urllib3.PoolManager().request("POST", url, body=parts()).data)
r = urllib3.PoolManager().request("GET", url, preload_content=False); show("urllib3 stream", r.tell(), r.read())
""",
    "web frameworks": """
import flask
app = flask.Flask("x"); app.secret_key = "k"; ran = []
@app.get("/stream")
def stream():
    def go():
        for i in range(3): ran.append(i); yield str(i)
    return flask.Response(go())
@app.get("/one")
def one(): flask.session["a"] = 1; return {"a": 1}
c = app.test_client(); r = c.get("/stream"); show("flask", len(ran), next(iter(r.response)), len(ran)); r.close()
r = c.get("/one"); show("flask json", r.json, r.data, "session" in r.headers["Set-Cookie"])
with c: c.get("/one"); show("context", flask.session["a"])
from starlette.applications import Starlette
from starlette.responses import StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient
async def feed():
    for x in "ab": yield x
t = TestClient(Starlette(routes=[Route("/s", lambda request: StreamingResponse(feed()))]))
show("starlette", t.get("/s").text)
with t.stream("GET", "/s") as r: show("starlette stream", list(r.iter_text()))
from django.conf import settings
settings.configure(ROOT_URLCONF="__main__", SECRET_KEY="k", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", ALLOWED_HOSTS=["*"],
                   DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}})
import django; django.setup()
from django.core import mail
from django.http import StreamingHttpResponse
from django.test import Client
from django.urls import path
import sys
given = []
def view(request):
    def go():
        for i in range(3): given.append(i); yield str(i)
    return StreamingHttpResponse(go())
sys.modules["__main__"].urlpatterns = [path("s", view)]
mail.outbox = []
r = Client().get("/s"); show("django", len(given), b"".join(r.streaming_content), r.status_code)
m = mail.EmailMessage("s", "b", "f@x.io", ("a@x.io",), attachments=iter([("n.txt", "text", "text/plain")])); show("mail", m.send(), mail.outbox[0].attachments, mail.outbox[0].to)
from django.db import connection
with connection.cursor() as q:
    q.execute("create table t (a)"); q.executemany("insert into t values (%s)", ([i] for i in range(3))); show("django many", q.rowcount)
    q.execute("select * from t"); show("django rows", q.fetchone(), list(q))
import sqlalchemy as sa
e = sa.create_engine("sqlite://")
with e.begin() as c:
    c.exec_driver_sql("create table t (a)"); show("sqlalchemy", c.execute(sa.text("insert into t values (:a)"), [{"a": 1}, {"a": 2}]).rowcount)
    r = c.execute(sa.text("select a from t")); show("sqlalchemy rows", r.fetchone(), r.all())
import fakeredis
q = fakeredis.FakeRedis(); p = q.pipeline(); p.set("a", 1).incr("a"); show("redis", p.execute(), q.mget(x for x in ["a"]), q.sadd("s", *(str(x) for x in range(2))))
import click
from click.testing import CliRunner
@click.command()
@click.argument("a")
def cmd(a): click.echo(a); raise SystemExit(3)
r = CliRunner().invoke(cmd, (x for x in ["hey"])); show("click", r.output, r.exit_code)
""",
}

NEEDS = {"loguru": "loguru", "structlog": "structlog", "http libraries": "requests httpx aiohttp urllib3", "web frameworks": "flask starlette django sqlalchemy fakeredis click"}


@pytest.mark.parametrize("case", CASES)
def test_the_same_program_does_the_same_when_recorded(tmp_path, case):
    for library in NEEDS.get(case, "").split():
        pytest.importorskip(library)
    said = []
    for on in (False, True):
        f = tmp_path / "program.py"
        f.write_text(CASES[case])
        env = {k: v for k, v in os.environ.items() if not k.startswith("PENTIMENTI")}
        if on:
            (tmp_path / "out").mkdir()
            env.update(PYTHONPATH=os.path.abspath(INJECT), PENTIMENTI_OUT=str(tmp_path / "out"))
        run = ("import sys\ndef show(*a): print(*a, flush=True)\ndef attempt(what, do):\n    try: show(what, do())\n"
               "    except Exception as e: show(what, type(e).__name__, e)\n"
               + ("import pentimenti_recorder as rec\nrec.begin('one')\n" if on else "")
               + f"exec(compile(open({str(f)!r}).read(), {str(f)!r}, 'exec'))\n" + ("rec.end(True)\n" if on else ""))
        r = subprocess.run([sys.executable, "-c", run], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
        said.append(r.stdout.replace(str(tmp_path), "") + r.stderr[-600:])
    if case != "logging":
        assert any((tmp_path / "out").glob("*.jsonl")), "nothing was recorded"
    import re
    port = lambda t: re.sub(r"/tmp/tmp\w+|0x[0-9a-f]+", "", t)
    assert port(said[0]) == port(said[1])
    assert len(said[0].splitlines()) > 4 and "Traceback (most recent call last):\n  File \"<string>\"" not in said[0], said[0]


NAMES = """
import gc, importlib, inspect, types
import pentimenti_recorder as r
for name in r.PROBES:
    try:
        importlib.import_module(name)
    except Exception:
        pass
seen, wrong = 0, []

def check(what, f, orig, skip):
    c = f.__code__
    try:
        theirs = list(inspect.signature(orig).parameters.values())
    except (TypeError, ValueError):     # written in C: any name may be its own
        theirs = None
    for i, name in enumerate(c.co_varnames[skip:c.co_argcount]):
        if name == "self" or name.startswith("_") or theirs and i < len(theirs) and theirs[i].kind == 0:
            continue
        if not theirs or i >= len(theirs) or theirs[i].name != name:
            wrong.append((what, getattr(orig, "__module__", ""), getattr(orig, "__qualname__", repr(orig)), name))

for f in [o for o in gc.get_objects() if type(o) is types.FunctionType and o.__globals__ is r.__dict__]:
    orig = f.__dict__.get("__wrapped__")
    if orig is not None:
        seen += 1
        check("raises", f, orig, 0)
        hooks = dict(zip(f.__code__.co_freevars, f.__closure__ or ())) if f.__qualname__.startswith("_wrap") else {}
        for hook in ("before", "after", "failed"):
            h = hooks.get(hook) and hooks[hook].cell_contents
            if type(h) is types.FunctionType:
                check("goes unrecorded", h, orig, hook != "before")
print(seen, wrong)
"""


def test_every_argument_can_be_given_by_name(tmp_path):
    """A wrapper whose argument has another name than the original's raises a TypeError when an app gives it by name, as in
    psycopg's `execute(query=...)`; a hook that does loses the effect, as with `sendmail(from_addr=...)`."""
    env = dict(os.environ, PENTIMENTI_OUT=str(tmp_path), PYTHONPATH=os.path.abspath(INJECT))
    r = subprocess.run([sys.executable, "-c", NAMES], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    seen, wrong = r.stdout.strip().split("\n")[-1].split(" ", 1)
    assert int(seen) > 40 and wrong == "[]", r.stdout
