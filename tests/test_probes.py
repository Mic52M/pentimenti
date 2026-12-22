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
    "file": ("def go():\n    open('V.txt', 'w').write('x')", "V", "one", "two", "write two.txt now also happens"),
    "process": ("import subprocess, sys\ndef go():\n    subprocess.run(['echo', 'V'], capture_output=True)", "V", "one", "two", "echo: argv[]"),
    "smtplib": ("import smtplib\nfrom unittest import mock\ndef go():\n    s = smtplib.SMTP()\n    with mock.patch.object(s, 'ehlo_or_helo_if_needed'), mock.patch.object(s, 'mail', return_value=(250, b'')), mock.patch.object(s, 'rcpt', return_value=(250, b'')), mock.patch.object(s, 'data', return_value=(250, b'')):\n        s.sendmail('a@x.y', ['V@x.y'], 'hi')",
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
NEEDS = {"aiohttp": "aiohttp", "pycurl": "pycurl", "pycurl_header": "pycurl", "django_server_error": "django", "fastapi_server_error": "fastapi", "flask_server_error": "flask", "fastapi_websocket": "fastapi", "fastapi_websocket_refused": "fastapi", "django_cookie": "django", "fastapi_cookie": "fastapi", "fastapi_header": "fastapi", "flask_redirect": "flask", "requests": "requests", "httpx": "httpx", "httpx_async": "httpx", "flask": "flask", "fastapi": "fastapi"}


@pytest.mark.parametrize("name", CASES)
def test_probe(name, tmp_path):
    if name in NEEDS:
        pytest.importorskip(NEEDS[name])
    code, mark, old, new, expected = CASES[name]
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "server.py").write_text(SERVER)
    (tmp_path / "app.py").write_text(code.replace(mark, old) + "\n")
    (tmp_path / "test_app.py").write_text("import app\ndef test_go():\n    app.go()\n")
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(code.replace(mark, new) + "\n")
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--json", "o.json"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    data = json.load(open(tmp_path / "o.json"))
    assert not data["broken"], r.stdout
    assert expected in [e["title"] for e in data["edits"]], r.stdout
