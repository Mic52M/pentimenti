"""Each probe, in a real process: the change must show up in the report."""
import json
import subprocess
import sys

import pytest

SERVER = '''
import threading, http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.send_response(200); self.send_header("content-length", "2"); self.end_headers(); self.wfile.write(b"ok")
    do_GET = do_POST
    def log_message(self, *a): pass
def url():
    s = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"
'''

CASES = {
    "requests": ("import requests, server\ndef go():\n    requests.post(server.url() + '/pay', json={'total': V})", "V", "10", "20",
                 "POST 127.0.0.1/pay: total"),
    "httpx": ("import httpx, server\ndef go():\n    httpx.post(server.url() + '/pay', json={'total': V})", "V", "10", "20",
              "POST 127.0.0.1/pay: total"),
    "httpx_async": ("import asyncio, httpx, server\nasync def a():\n    async with httpx.AsyncClient() as c:\n        await c.post(server.url() + '/pay', json={'total': V})\ndef go():\n    asyncio.run(a())",
                    "V", "10", "20", "POST 127.0.0.1/pay: total"),
    "aiohttp": ("import asyncio, aiohttp, server\nasync def a():\n    async with aiohttp.ClientSession() as c:\n        async with c.post(server.url() + '/pay', json={'total': V}) as r:\n            await r.read()\ndef go():\n    asyncio.run(a())",
                "V", "10", "20", "POST 127.0.0.1/pay: total"),
    "pycurl": ("import io, json, pycurl, server\ndef go():\n    c = pycurl.Curl()\n    c.setopt(pycurl.URL, server.url() + '/pay')\n    c.setopt(pycurl.POSTFIELDS, json.dumps({'total': V}))\n    c.setopt(pycurl.WRITEDATA, io.BytesIO())\n    c.perform()\n    assert c.getinfo(pycurl.RESPONSE_CODE) == 200",
               "V", "10", "20", "POST 127.0.0.1/pay: total"),
    "pycurl_header": ("import io, pycurl, server\ndef go():\n    c = pycurl.Curl()\n    c.setopt(c.URL, server.url().encode() + b'/pay')\n    c.setopt(c.HTTPHEADER, [b'X-Foo:' + V])\n    c.setopt(c.UPLOAD, 1)\n    c.setopt(c.INFILESIZE, 2)\n    c.setopt(c.READDATA, io.BytesIO(b'hi'))\n    c.setopt(c.WRITEDATA, io.BytesIO())\n    c.perform()",
                      "V", "b'a'", "b'b'", "PUT 127.0.0.1/pay: headers.x-foo"),
    "socket": ("import socket, server\nfrom urllib.parse import urlsplit\ndef go():\n    port = urlsplit(server.url()).port\n    with socket.create_connection(('127.0.0.1', port)) as s:\n        s.sendall(b'GET /V')\n        s.sendall(b' HTTP/1.0\\r\\n\\r\\n')\n        assert s.recv(10)",
               "V", "one", "two", "connect 127.0.0.1: sent"),
    "socket_connect": ("import socket, server\nfrom urllib.parse import urlsplit\ndef go():\n    port = urlsplit(server.url()).port\n    s = socket.socket()\n    s.connect(('127.0.0.1', port))\n    s.sendall(b'GET /V HTTP/1.0\\r\\n\\r\\n')\n    s.close()",
                       "V", "one", "two", "connect 127.0.0.1: sent"),
    "socket_udp": ("import socket\ndef go():\n    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n    s.sendto(b'signups:V|c', ('127.0.0.1', 8125))\n    s.close()",
                   "V", "1", "2", "connect 127.0.0.1: sent"),
    "asyncio_stream": ("import asyncio, server\nfrom urllib.parse import urlsplit\nasync def a():\n    r, w = await asyncio.open_connection('127.0.0.1', urlsplit(server.url()).port)\n    w.write(b'GET /V HTTP/1.0\\r\\n\\r\\n')\n    await w.drain()\n    await r.read()\n    w.close()\ndef go():\n    asyncio.run(a())",
                       "V", "one", "two", "connect 127.0.0.1: sent"),
    'typer': ("import typer\nfrom typer.testing import CliRunner\napp = typer.Typer()\n@app.command()\ndef bill(n: int):\n    typer.echo(f'charged {n} V')\ndef go():\n    CliRunner().invoke(app, ['7'])",
        'V', 'euro', 'dollars', 'bill *: output'),
    'typer_by_name': ("import typer\nfrom typer.testing import CliRunner\napp = typer.Typer()\n@app.command()\ndef bill(n: int):\n    typer.echo(f'charged {n} V')\ndef go():\n    CliRunner().invoke(app=app, args=['7'])",
        'V', 'euro', 'dollars', 'bill *: output'),
    'click': ("import click\nfrom click.testing import CliRunner\n@click.command()\n@click.argument('n')\ndef bill(n):\n    click.echo(f'charged {n} V')\ndef go():\n    CliRunner().invoke(bill, ['7'])",
        'V', 'euro', 'dollars', 'bill *: output'),
    'sqlite_script': ("import sqlite3\ndef go():\n    c = sqlite3.connect(':memory:')\n    c.executescript(\"CREATE TABLE t (a TEXT); INSERT INTO t (a) VALUES ('§; x');\")",
        '§', 'one', 'two', 'INSERT t: a has a new value'),
    'sqlite_many_rows': ("import sqlite3\ndef go():\n    c = sqlite3.connect(':memory:')\n    c.execute('CREATE TABLE t (a INTEGER)')\n    c.executemany('INSERT INTO t (a) VALUES (?)', [(i,) for i in range(150)] + [(§,)])",
        '§', '1000', '2000', 'INSERT t: a has a new value'),
    'file_content': ("def go():\n    with open('out.txt', 'w') as f:\n        f.write('total: V')",
        'V', '10', '99', 'write out.txt: content'),
    'file_appended': ("def go():\n    with open('out.log', 'a') as f:\n        f.write('V')",
        'V', 'ok', 'failed', 'write out.log: content'),
    'file_moved': ("import os\ndef go():\n    with open('a.tmp', 'w') as f:\n        f.write('x')\n    os.replace('a.tmp', 'V.txt')",
        'V', 'one', 'two', 'rename a.tmp: to'),
    'file_content_before_a_move': ("import os\ndef go():\n    with open('a.tmp', 'w') as f:\n        f.write('V')\n    os.replace('a.tmp', 'b.txt')",
        'V', 'one', 'two', 'write a.tmp: content'),
    'file_mode': ("import os\ndef go():\n    open('k', 'w').close()\n    os.chmod('k', V)",
        'V', '0o600', '0o644', 'chmod k: mode'),
    'binary_response': ("from flask import Flask, request, session, make_response\napp = Flask(__name__)\napp.secret_key = 'k'\n@app.get('/x')\ndef x():\n    return b'\\xff\\xfe' + V * 20\ndef go():\n    app.test_client().get('/x')",
        'V', "b'\\x81'", "b'\\x82'", 'GET /x: body'),
    'response_header': ("from flask import Flask, request, session, make_response\napp = Flask(__name__)\napp.secret_key = 'k'\n@app.get('/x')\ndef x():\n    r = make_response('x'); r.headers['X-Total-Count'] = 'V'; return r\ndef go():\n    app.test_client().get('/x')",
        'V', '10', '20', 'GET /x: headers.x-total-count'),
    'flask_session': ("from flask import Flask, request, session, make_response\napp = Flask(__name__)\napp.secret_key = 'k'\n@app.get('/x')\ndef x():\n    session['role'] = 'V'; return 'x'\ndef go():\n    app.test_client().get('/x')",
        'V', 'user', 'admin', 'GET /x: data.role'),
    'django_session': ("import django\nfrom django.conf import settings\nsettings.configure(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['*'], SECRET_KEY='x', SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies', MIDDLEWARE=['django.contrib.sessions.middleware.SessionMiddleware'])\ndjango.setup()\nfrom django.http import HttpResponse\nfrom django.urls import path\ndef x(request):\n    request.session['role'] = 'V'\n    return HttpResponse('x')\nurlpatterns = [path('x', x)]\ndef go():\n    from django.test import Client\n    Client().get('/x')",
        'V', 'user', 'admin', 'GET /x: data.role'),
    'starlette_session': ("from fastapi import FastAPI, Request\nfrom fastapi.testclient import TestClient\nfrom starlette.middleware.sessions import SessionMiddleware\napp = FastAPI()\napp.add_middleware(SessionMiddleware, secret_key='k')\n@app.get('/x')\ndef x(request: Request):\n    request.session['role'] = 'V'\n    return {}\ndef go():\n    TestClient(app).get('/x')",
        'V', 'user', 'admin', 'GET /x: data.role'),
    'redis': ("import fakeredis\ndef go():\n    fakeredis.FakeRedis().set('k', 'v', ex=V)",
        'V', '60', '600', 'SET k: args[]'),
    'redis_pipeline': ("import fakeredis\ndef go():\n    p = fakeredis.FakeRedis().pipeline()\n    p.lpush('jobs', 'V')\n    p.execute()",
        'V', 'one', 'two', 'LPUSH jobs: args[]'),
    'redis_async': ("import asyncio, fakeredis\ndef go():\n    async def a():\n        await fakeredis.FakeAsyncRedis().set('k', 'V')\n    asyncio.run(a())",
        'V', 'one', 'two', 'SET k: args[]'),
    'celery': ("from celery import Celery\napp = Celery('app')\napp.conf.task_always_eager = True\n@app.task(name='bill')\ndef bill(n):\n    pass\ndef go():\n    bill.delay(V)",
        'V', '10', '20', 'bill: args[]'),
    'celery_countdown': ("from celery import Celery\napp = Celery('app')\napp.conf.task_always_eager = True\n@app.task(name='bill')\ndef bill(n):\n    pass\ndef go():\n    bill.apply_async((1,), countdown=V)",
        'V', '10', '20', 'bill: countdown'),
    'botocore': ("import botocore.session\nfrom botocore.stub import Stubber\ndef go():\n    c = botocore.session.get_session().create_client('sqs', region_name='us-east-1', aws_access_key_id='a', aws_secret_access_key='b')\n    with Stubber(c) as s:\n        s.add_response('send_message', {})\n        c.send_message(QueueUrl='https://q', MessageBody='V')",
        'V', 'one', 'two', 'sqs SendMessage: MessageBody'),
    'urllib3': ("import urllib3, server\ndef go():\n    urllib3.PoolManager().request('POST', server.url() + '/pay', json={'total': V})",
        'V', '10', '20', 'POST 127.0.0.1/pay: total'),
    'logging': ("import logging\nlog = logging.getLogger('app')\ndef go():\n    log.warning('charged %s in 0.%s s', V, id(log) % 1000)",
        'V', '10', '20', 'warning app: message'),
    'loguru': ("from loguru import logger\nlog = logger.bind(shop=1)\ndef go():\n    log.debug('nothing {}', id(log))\n    log.warning('charged {} in 0.{} s', V, id(log) % 1000)",
        'V', '10', '20', 'warning app: message'),
    'loguru_from_logging': ("import inspect, logging, sys\nfrom loguru import logger\nclass Hand(logging.Handler):\n    def emit(self, r):\n        logger.opt(depth=6, exception=r.exc_info).log(r.levelname, r.getMessage())\nlog = logging.getLogger('app')\nlog.handlers = [Hand()]\ndef go():\n    log.warning('charged V')",
        'V', '10', '20', 'warning app: message'),
    'structlog': ("import structlog\nlog = structlog.get_logger().bind(shop='a')\ndef go():\n    log.debug('start')\n    log.info('charged', total=V)",
        'V', '10', '20', 'info: fields.total'),
    'structlog_stdlib': ("import logging, structlog\nlogging.basicConfig(level='INFO')\nstructlog.configure(processors=[structlog.stdlib.filter_by_level, structlog.processors.JSONRenderer()], logger_factory=structlog.stdlib.LoggerFactory(), wrapper_class=structlog.stdlib.BoundLogger)\nlog = structlog.get_logger('shop')\ndef go():\n    log.debug('off V')\n    log.warning('charged V')",
        'V', '10', '20', 'warning shop: message'),
    'structlog_async': ("import asyncio, structlog\nlog = structlog.get_logger()\ndef go():\n    asyncio.run(log.ainfo('charged', total=V))",
        'V', '10', '20', 'info: fields.total'),
    "file": ("def go():\n    open('V.txt', 'w').write('x')", "V", "one", "two", "write two.txt now also happens"),
    "process": ("import subprocess, sys\ndef go():\n    subprocess.run(['echo', 'V'], capture_output=True)", "V", "one", "two", "echo: argv[]"),
    "smtplib": ("import smtplib\nfrom unittest import mock\ndef go():\n    s = smtplib.SMTP()\n    with mock.patch.object(s, 'ehlo_or_helo_if_needed'), mock.patch.object(s, 'mail', return_value=(250, b'')), mock.patch.object(s, 'rcpt', return_value=(250, b'')), mock.patch.object(s, 'data', return_value=(250, b'')):\n        s.sendmail('a@x.y', ['V@x.y'], 'hi')",
                "V", "bob", "eve", "email to bob@x.y: to[]"),
    "smtplib_by_name": ("import smtplib\nfrom unittest import mock\ndef go():\n    s = smtplib.SMTP()\n    with mock.patch.object(s, 'ehlo_or_helo_if_needed'), mock.patch.object(s, 'mail', return_value=(250, b'')), mock.patch.object(s, 'rcpt', return_value=(250, b'')), mock.patch.object(s, 'data', return_value=(250, b'')):\n        s.sendmail(from_addr='a@x.y', to_addrs=['V@x.y'], msg='hi')",
                "V", "bob", "eve", "email to bob@x.y: to[]"),
    "mock_keyword": ("from unittest import mock\ndef go():\n    send = mock.Mock(name='send')\n    send('http://x', headers={'X-Foo': V}, kind=1, args=2)",
                     "V", "'a\\nb'", "'a b'", "send: headers"),
    "mock_patched": ("import time\nfrom unittest import mock\ndef go():\n    with mock.patch('time.sleep', mock.Mock()):\n        time.sleep(V)",
                     "V", "1", "2", "time.sleep: args[]"),
    "mock_patched_object": ("from unittest import mock\nclass Clock:\n    def pause(self): pass\ndef go():\n    with mock.patch.object(Clock, 'pause', mock.Mock()):\n        Clock().pause(V)\n        Clock().pause.child(V)",
                            "V", "1", "2", "Clock.pause.child: args[]"),
    "flask": ("from flask import Flask\napp = Flask('x')\n@app.get('/total')\ndef total():\n    return {'total': V}\ndef go():\n    app.test_client().get('/total')",
              "V", "10", "20", "GET /total: total"),
    "fastapi": ("from fastapi import FastAPI\nfrom fastapi.testclient import TestClient\napp = FastAPI()\n@app.get('/total')\ndef total():\n    return {'total': V}\ndef go():\n    TestClient(app).get('/total')",
                "V", "10", "20", "GET /total: total"),
    "fastapi_cookie": ("from fastapi import FastAPI, Response\nfrom fastapi.testclient import TestClient\napp = FastAPI()\n@app.get('/c')\ndef c(response: Response):\n    response.set_cookie('sid', 'a-long-session-value-0123456789', httponly=V)\n    return {}\ndef go():\n    TestClient(app).get('/c')",
                       "V", "True", "False", "GET /c: headers.set-cookie.sid"),
    "fastapi_header": ("from fastapi import FastAPI\nfrom fastapi.responses import JSONResponse\nfrom fastapi.testclient import TestClient\napp = FastAPI()\n@app.get('/a')\ndef a():\n    return JSONResponse({}, status_code=401, headers=V)\ndef go():\n    TestClient(app).get('/a')",
                       "V", "{'WWW-Authenticate': 'Basic'}", "{}", "GET /a: field removed headers.www-authenticate"),
    "flask_redirect": ("from flask import Flask, redirect\napp = Flask('x')\n@app.get('/r')\ndef r():\n    return redirect(V)\ndef go():\n    app.test_client().get('/r')",
                       "V", "'/home?ref=1'", "'https://evil.example/home'", "GET /r: location"),
    "django_cookie": ("import django\nfrom django.conf import settings\nsettings.configure(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['*'], SECRET_KEY='x', MIDDLEWARE=[])\ndjango.setup()\nfrom django.http import JsonResponse\nfrom django.urls import path\ndef c(request):\n    r = JsonResponse({})\n    r.set_cookie('sid', 'a-long-session-value-0123456789', httponly=V)\n    return r\nurlpatterns = [path('c', c)]\ndef go():\n    from django.test import Client\n    Client().get('/c')",
                      "V", "True", "False", "GET /c: headers.set-cookie.sid"),
    "fastapi_websocket": ("from fastapi import FastAPI, WebSocket\nfrom fastapi.testclient import TestClient\napp = FastAPI()\n@app.websocket('/ws')\nasync def ws(w: WebSocket):\n    await w.accept()\n    n = await w.receive_json()\n    await w.send_json({'score': n['x'] * V})\ndef go():\n    with TestClient(app).websocket_connect('/ws') as c:\n        c.send_json({'x': 2})\n        c.receive_json()",
                          "V", "10", "20", "WS /ws: score"),
    "fastapi_websocket_refused": ("from fastapi import FastAPI, WebSocket\nfrom fastapi.testclient import TestClient\napp = FastAPI()\n@app.websocket('/ws')\nasync def ws(w: WebSocket):\n    if V:\n        await w.close(code=1008)\n        return\n    await w.accept()\n    await w.send_json({'ok': True})\ndef go():\n    try:\n        with TestClient(app).websocket_connect('/ws') as c:\n            c.receive_json()\n    except Exception:\n        pass",
                                  "V", "False", "True", "WS /ws: status"),
    "django_server_error": ("import django\nfrom django.conf import settings\nsettings.configure(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['*'], SECRET_KEY='x', MIDDLEWARE=[])\ndjango.setup()\nfrom django.http import JsonResponse\nfrom django.urls import path\ndef x(request):\n    assert V\n    return JsonResponse({})\nurlpatterns = [path('x', x)]\ndef go():\n    from django.test import Client\n    try:\n        Client().get('/x')\n    except AssertionError:\n        pass",
                            "V", "False", "True", "GET /x: status"),
    "fastapi_server_error": ("from fastapi import FastAPI\nfrom fastapi.testclient import TestClient\napp = FastAPI()\n@app.get('/x')\ndef x():\n    assert V\n    return {}\ndef go():\n    try:\n        TestClient(app).get('/x')\n    except AssertionError:\n        pass",
                             "V", "False", "True", "GET /x: status"),
    "flask_server_error": ("from flask import Flask\napp = Flask(__name__)\napp.testing = True\n@app.get('/x')\ndef x():\n    assert V\n    return {}\ndef go():\n    try:\n        app.test_client().get('/x')\n    except AssertionError:\n        pass",
                           "V", "False", "True", "GET /x: status"),
}
NEEDS = {"loguru": "loguru", "loguru_from_logging": "loguru", "structlog": "structlog", "structlog_stdlib": "structlog", "structlog_async": "structlog", "typer": "typer", "typer_by_name": "typer", "click": "click", "redis": "fakeredis", "redis_pipeline": "fakeredis", "redis_async": "fakeredis", "celery": "celery", "celery_countdown": "celery", "botocore": "botocore", "urllib3": "urllib3",
         "flask_session": "itsdangerous", "binary_response": "flask", "response_header": "flask", "django_session": "django", "starlette_session": "itsdangerous", "aiohttp": "aiohttp", "pycurl": "pycurl", "pycurl_header": "pycurl", "django_server_error": "django", "fastapi_server_error": "fastapi", "flask_server_error": "flask", "fastapi_websocket": "fastapi", "fastapi_websocket_refused": "fastapi", "django_cookie": "django", "fastapi_cookie": "fastapi", "fastapi_header": "fastapi", "flask_redirect": "flask", "requests": "requests", "httpx": "httpx", "httpx_async": "httpx", "flask": "flask", "fastapi": "fastapi"}


@pytest.mark.parametrize("name", CASES)
def test_probe(name, tmp_path):
    if name in NEEDS:
        pytest.importorskip(NEEDS[name])
    code, mark, old, new, expected = CASES[name]
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "server.py").write_text(SERVER)
    (tmp_path / "app.py").write_text(code.replace(mark, old) + "\n", encoding="utf8")
    (tmp_path / "test_app.py").write_text("import app\ndef test_go():\n    app.go()\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(code.replace(mark, new) + "\n")
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--json", "o.json"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    data = json.load(open(tmp_path / "o.json"))
    assert not data["broken"], r.stdout
    assert expected in [e["title"] for e in data["edits"]], r.stdout
    if "log" in name:
        assert len(data["edits"]) == 1, r.stdout         # once, and nothing from the levels that are off


def test_a_call_made_through_a_library_is_recorded_once(tmp_path):
    """The sockets under an HTTP client are not the app's own."""
    pytest.importorskip("requests")
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    code = "import requests, urllib.request, server\ndef go():\n    requests.get(server.url() + '/V')\n    urllib.request.urlopen(server.url() + '/V').read()\n"
    (tmp_path / "server.py").write_text(SERVER)
    (tmp_path / "app.py").write_text(code.replace("V", "one"))
    (tmp_path / "test_app.py").write_text("import app\ndef test_go():\n    app.go()\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(code.replace("V", "two"))
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--json", "o.json"], cwd=tmp_path, capture_output=True, text=True)
    data = json.load(open(tmp_path / "o.json"))
    assert {e["kind"] for e in data["edits"]} == {"http"}, r.stdout


def test_an_attempt_that_does_nothing_is_not_an_effect(tmp_path, monkeypatch):
    """With the same seed tempfile draws the names of the run before: the first attempt finds the folder there
    (HTTPie, one more mkdir on head)."""
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject"))
    monkeypatch.setenv("PENTIMENTI_OUT", str(tmp_path))
    import pentimenti_recorder as rec
    got = []
    monkeypatch.setattr(rec, "emit", lambda kind, ident, **f: got.append(ident.split(" ")[0]) or {})
    monkeypatch.setattr(rec, "_current", {})
    monkeypatch.setattr(rec, "OUT", "/nowhere")
    there, missing = tmp_path / "there", tmp_path / "missing"
    there.write_text("x")
    excl = os.O_RDWR | os.O_CREAT | os.O_EXCL
    for event, args in (("os.mkdir", (str(there), 0o777, -1)), ("os.remove", (str(missing), -1)), ("open", (str(there), None, excl)),
                        ("open", (str(there), "x", excl))):
        rec._audit(event, args)
    assert got == []
    for event, args in (("os.mkdir", (str(missing), 0o777, -1)), ("os.remove", (str(there), -1)), ("open", (str(missing), None, excl))):
        rec._audit(event, args)
    assert got == ["mkdir", "remove", "write"]


def test_a_sqlite_file_is_not_recorded_byte_by_byte(tmp_path):
    """datasette makes one per test: 2 GB of recordings for a run, all of it told better by the queries."""
    import glob
    import json
    import os
    import subprocess
    import sys
    (tmp_path / "test_app.py").write_text("""
import shutil, sqlite3, tempfile
def test_a(tmp_path):
    with tempfile.NamedTemporaryFile(suffix=".db") as f:
        c = sqlite3.connect(f.name)
        c.execute("create table t (a)")
        c.execute("insert into t values (1)")
        c.commit()
        c.close()
        with open(f.name, "rb") as src, open(tmp_path / "copy.db", "wb") as dst:
            shutil.copyfileobj(src, dst)
""")
    inject = os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject")
    out = tmp_path / "out"
    out.mkdir()
    env = {**os.environ, "PYTHONPATH": os.path.abspath(inject), "PENTIMENTI_OUT": str(out), "PENTIMENTI_SEED": "1", "PENTIMENTI_CLOCK": "1900000000"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "pentimenti_pytest"], cwd=tmp_path, env=env, capture_output=True, text=True)
    got = [json.loads(l) for p in glob.glob(str(out / "*.jsonl")) for l in open(p, encoding="utf8")]
    assert got, r.stdout + r.stderr
    files = [e[2].get("content") for d in got for e in d["effects"] if e[0] == "file" and e[1].endswith(".db") and e[1].startswith("write")]
    assert files[0] == "<SQLite database, see the queries>"
    assert files[1].startswith("<8192 bytes of binary data, sha1 ")      # nothing else tells what a copy holds
