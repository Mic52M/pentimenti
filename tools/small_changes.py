"""Small changes that a reviewer would want to see, each in an app of a few lines: which ones go unreported?

    python tools/small_changes.py [--python PYTHON] [NAME ...]

Needs the dev dependencies. PYTHON is the one that runs pentimenti (default: this one), to try another version of it.
Exits with 1 when a change is not reported and is not one of the known limits listed in LIMITS.
"""
import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile

# Not recorded, and said so in the README.
LIMITS = {"write_order", "stdout", "return_value", "handled_exception", "environment", "sleep", "django_cache"}


def flask(body, path="/x"):
    return f"""import json
from flask import Flask, Response, jsonify, make_response, session
app = Flask(__name__)
app.secret_key = 'k'
@app.get('{path}')
def view():
    {body}
def go():
    app.test_client().get('{path}')
"""


def header(line):
    return flask(f"r = make_response('x'); {line}; return r")


def sqlite(line):
    return f"import sqlite3\ndef go():\n    c = sqlite3.connect(':memory:')\n    c.execute('CREATE TABLE t (id INTEGER, a TEXT)')\n    {line}\n"


def requests(option):
    return f"""import requests
from unittest import mock
def go():
    with mock.patch('requests.adapters.HTTPAdapter.send') as send:
        send.return_value = requests.Response()
        send.return_value.status_code = 200
        requests.get('https://api.example.com/x', {option})
"""


def saved(expression):
    return f"import hashlib, secrets\nfrom unittest import mock\nsave = mock.Mock(name='save')\ndef go():\n    save({expression})\n"


# name: (code with § where it changes, before, after)
CASES = {
    "file_content": ("def go():\n    open('out.txt', 'w').write('total: §')", "10", "99"),
    "file_append": ("def go():\n    with open('out.log', 'a') as f:\n        f.write('§')", "ok", "failed"),
    "csv_file": ("import csv\ndef go():\n    with open('out.csv', 'w', newline='') as f:\n        csv.writer(f).writerow(['a', §])", "1", "2"),
    "pathlib_write": ("import pathlib\ndef go():\n    pathlib.Path('o.json').write_text('{\"a\": §}')", "1", "2"),
    "file_mode": ("import os\ndef go():\n    open('k', 'w').write('x')\n    os.chmod('k', §)", "0o600", "0o644"),
    "binary_same_size": (flask("return Response(b'\\xff\\xfe\\x00' + § * 20, mimetype='image/png')"), "b'\\x81'", "b'\\x82'"),
    "cookie_value": (header("r.set_cookie('theme', '§')"), "light", "dark"),
    "cookie_max_age": (header("r.set_cookie('sid', 'abc', max_age=§)"), "3600", "31536000"),
    "cookie_samesite": (header("r.set_cookie('sid', 'abc', samesite='§')"), "Lax", "None"),
    "custom_header": (header("r.headers['X-Total-Count'] = '§'"), "10", "20"),
    "cache_header": (header("r.headers['Cache-Control'] = '§'"), "no-store", "public"),
    "content_disposition": (header("r.headers['Content-Disposition'] = 'attachment; filename=§.csv'"), "a", "b"),
    "session_value": (flask("session['role'] = '§'; return 'x'"), "user", "admin"),
    "html_link": (flask("return '<html><body><a href=\"§\">go</a></body></html>'"), "/safe", "https://evil.example"),
    "html_script": (flask("return '<html><head><script src=\"§\"></script></head><body>hi</body></html>'"), "/a.js", "https://evil.example/x.js"),
    "html_hidden_input": (flask("return '<html><body><form action=\"/pay\"><input type=hidden name=amount value=§></form></body></html>'"), "10", "99"),
    "long_body_end": (flask("return 'a ' * 60000 + '§'"), "one", "two"),
    "long_json_end": (flask("return jsonify(items=[{'n': i, 'name': 'item %d' % i} for i in range(3000)], last='§')"), "one", "two"),
    "json_number_to_text": (flask("return jsonify(a=§)"), "1", "'1'"),
    "json_null_to_empty": (flask("return jsonify(a=§)"), "None", "''"),
    "json_fraction": (flask("return jsonify(price=§)"), "10.0", "10.001"),
    "json_number_to_boolean": (flask("return jsonify(a=§)"), "1", "True"),
    "setting_in_ms": (flask("return jsonify(timeout_ms=§)"), "10000", "10050"),
    "sql_id": (sqlite("c.execute('INSERT INTO t (id, a) VALUES (?, ?)', (§, 'x'))"), "1", "2"),
    "sql_delete_id": (sqlite("c.execute('DELETE FROM t WHERE id = ?', (§,))"), "1", "2"),
    "sql_25th_row": (sqlite("c.executemany('INSERT INTO t (a) VALUES (?)', [(i,) for i in range(24)] + [(§,)])"), "24", "999"),
    "sql_literal": (sqlite("c.execute('INSERT INTO t (a) VALUES (§)')"), "1", "2"),
    "sql_script": (sqlite("c.executescript('DELETE FROM t; INSERT INTO t (a) VALUES (§);')"), "1", "2"),
    "write_twice": (sqlite("[c.execute('INSERT INTO t (a) VALUES (?)', (7,)) for i in range(§)]"), "1", "2"),
    "write_order": (sqlite("[c.execute('INSERT INTO t (a) VALUES (?)', (i,)) for i in §]"), "(1, 2, 3)", "(3, 2, 1)"),
    "log_level": ("import logging\ndef go():\n    logging.getLogger('app').§('payment failed')", "error", "info"),
    "log_secret": ("import logging\ndef go():\n    logging.getLogger('app').warning('login §')", "ok", "password=hunter2"),
    "http_authorization": (requests("headers={'Authorization': 'Bearer §'}"), "one", "two"),
    "http_timeout": (requests("timeout=§"), "5", "None"),
    "http_verify": (requests("verify=§"), "True", "False"),
    "random_length": (saved("secrets.token_hex(§)"), "32", "8"),
    "hash_algorithm": (saved("hashlib.§(b'pw').hexdigest()"), "sha256", "md5"),
    "stdout": ("def go():\n    print('§')", "one", "two"),
    "return_value": ("def price():\n    return §\ndef go():\n    price()", "10", "20"),
    "handled_exception": ("def go():\n    try:\n        if §:\n            raise ValueError\n    except ValueError:\n        pass", "False", "True"),
    "environment": ("import os\ndef go():\n    os.environ['MODE'] = '§'", "a", "b"),
    "sleep": ("import time\ndef go():\n    time.sleep(§)", "0", "0.3"),
    "django_cache": ("import django\nfrom django.conf import settings\nsettings.configure()\ndjango.setup()\nfrom django.core.cache import cache\n"
                     "def go():\n    cache.set('k', 1, timeout=§)", "60", "None"),
}


def one(name, python):
    code, before, after = CASES[name]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        def write(file, text):
            with open(os.path.join(d, file), "w", encoding="utf8") as f:
                f.write(text)

        def git(*a):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=d, check=True, capture_output=True)

        write("app.py", code.replace("§", before) + "\n")
        write("test_app.py", "import app\n\n\ndef test_go():\n    app.go()\n")
        write(".gitignore", "o.json\n__pycache__\n")
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "before")
        write("app.py", code.replace("§", after) + "\n")
        r = subprocess.run([python, "-m", "pentimenti", "--no-cache", "--json", "o.json"], cwd=d, capture_output=True, text=True)
        try:
            with open(os.path.join(d, "o.json"), encoding="utf8") as f:
                o = json.load(f)
        except (OSError, ValueError):
            return "error", (r.stdout + r.stderr)[-300:]
    if o["failing_base"] or o["broken"]:
        return "error", "the case itself fails: " + r.stdout[-300:]
    return ("seen", ", ".join(e["title"] for e in o["edits"])[:100]) if o["edits"] else ("silent", "")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--python", default=sys.executable)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("names", nargs="*", metavar="NAME")
    o = p.parse_args()
    names, bad = o.names or list(CASES), 0
    with concurrent.futures.ThreadPoolExecutor(o.jobs) as pool:
        got = dict(zip(names, pool.map(lambda n: one(n, o.python), names)))
    for name, (verdict, what) in got.items():
        if verdict == "silent" and name in LIMITS:
            verdict, what = "silent", "a known limit"
        else:
            bad += verdict != "seen"
        print(f"{verdict:8}{name:24}{what}")
    print(f"{sum(v == 'seen' for v, _ in got.values())} of {len(got)} seen")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
