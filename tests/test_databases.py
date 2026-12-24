"""Database drivers used without an ORM, and PostgreSQL. The PostgreSQL tests need a server: set
PENTIMENTI_TEST_PG to a URL of a user that may create databases, such as postgresql://u:p@localhost:5432."""
import json
import os
import subprocess
import sys
import uuid

import pytest

PG = os.environ.get("PENTIMENTI_TEST_PG", "").rstrip("/")
INJECT = os.path.join(os.path.dirname(__file__), "..", "src", "pentimenti", "_inject")
needs_pg = pytest.mark.skipif(not PG, reason="PENTIMENTI_TEST_PG is not set")


def project(tmp_path, code, old, new, test="import app\ndef test_go():\n    app.go()\n"):
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text(code.replace("V", old))
    (tmp_path / "test_app.py").write_text(test)
    g("init", "-q"), g("add", "."), g("commit", "-qm", "1")
    (tmp_path / "app.py").write_text(code.replace("V", new))


def pentimenti(tmp_path, *args):
    r = subprocess.run([sys.executable, "-m", "pentimenti", "--json", "o.json", *args], cwd=tmp_path, capture_output=True, text=True)
    return r, json.load(open(tmp_path / "o.json")) if os.path.exists(tmp_path / "o.json") else None


def record(tmp_path, code, notes=None):
    """The effects one pytest run records for test_app.py, with the recorder injected as pentimenti does. `notes` takes the
    other files it leaves, by suffix, and what the scenario says of itself."""
    (tmp_path / "app.py").write_text(code)
    (tmp_path / "test_app.py").write_text("import app\ndef test_go():\n    app.go()\n")
    out = tmp_path / "out"
    out.mkdir()
    env = dict(os.environ, PENTIMENTI_OUT=str(out), PYTHONPATH=os.path.abspath(INJECT), PYTEST_PLUGINS="pentimenti_pytest")
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_app.py"], cwd=tmp_path, env=env,
                   check=True, capture_output=True)
    if notes is not None:
        notes.update({f.suffix: f.read_text() for f in out.iterdir() if f.suffix != ".jsonl"})
        for f in out.glob("*.jsonl"):
            for line in open(f):
                notes.update(json.loads(line))
    return [e for f in out.glob("*.jsonl") for line in open(f) for e in json.loads(line)["effects"]]


SQLITE = "import sqlite3\ndef go():\n    c = sqlite3.connect(':memory:')\n    c.execute('create table t (x)')\n    c.execute('insert into t values (?)', (V,))\n"


def test_sqlite3_without_an_orm(tmp_path):
    project(tmp_path, SQLITE, "10", "20")
    r, data = pentimenti(tmp_path)
    assert "INSERT t: parameter 1 has a new value" in [e["title"] for e in data["edits"]], r.stdout


def test_sqlite3_under_an_orm_is_recorded_once(tmp_path):
    code = ("import sqlalchemy as sa\ndef go():\n    e = sa.create_engine('sqlite://')\n    with e.begin() as c:\n"
            "        c.exec_driver_sql('create table t (x)')\n        c.exec_driver_sql('insert into t values (?)', (1,))\n")
    inserts = [e for e in record(tmp_path, code) if e[0] == "sql" and "insert" in e[2]["text"].lower()]
    assert len(inserts) == 1, inserts


def pg_url(db="postgres"):
    return f"{PG}/{db}"


@needs_pg
@pytest.mark.parametrize("driver", ["psycopg", "psycopg2", "asyncpg"])
def test_postgresql_drivers_without_an_orm(tmp_path, driver):
    connect = {"psycopg": "import psycopg\ndef go():\n    with psycopg.connect(URL) as c:\n        c.execute('create temp table t (x int)')\n        c.execute('insert into t values (%s)', (V,))\n",
               "psycopg2": "import psycopg2\ndef go():\n    c = psycopg2.connect(URL)\n    cur = c.cursor()\n    cur.execute('create temp table t (x int)')\n    cur.execute('insert into t values (%s)', (V,))\n    c.close()\n",
               "asyncpg": "import asyncio, asyncpg\nasync def a():\n    c = await asyncpg.connect(URL)\n    await c.execute('create temp table t (x int)')\n    await c.execute('insert into t values ($1)', V)\n    await c.close()\ndef go():\n    asyncio.run(a())\n"}[driver]
    project(tmp_path, connect.replace("URL", repr(pg_url())), "10", "20")
    r, data = pentimenti(tmp_path)
    assert "INSERT t: parameter 1 has a new value" in [e["title"] for e in data["edits"]], r.stdout + r.stderr


@needs_pg
def test_psycopg_under_an_orm_is_recorded_once(tmp_path):
    code = (f"import sqlalchemy as sa\ndef go():\n    e = sa.create_engine({pg_url().replace('postgresql://', 'postgresql+psycopg2://')!r})\n"
            "    with e.begin() as c:\n        c.exec_driver_sql('create temp table t (x int)')\n"
            "        c.exec_driver_sql('insert into t values (%s)', (1,))\n")
    inserts = [e for e in record(tmp_path, code) if e[0] == "sql" and "insert" in e[2]["text"].lower()]
    assert len(inserts) == 1, inserts


@needs_pg
def test_ids_do_not_depend_on_what_earlier_tests_inserted(tmp_path):
    """A change in how many rows the first test inserts must not shift the ids the second one gets."""
    db = "pentimenti_test_" + uuid.uuid4().hex[:8]
    code = (f"import psycopg\nURL = {pg_url(db)!r}\n"
            "def first():\n    with psycopg.connect(URL) as c:\n        c.execute('create table if not exists t (id serial primary key, x int)')\n"
            "        for _ in range(V):\n            c.execute('insert into t (x) values (1)')\n"
            "def second():\n    with psycopg.connect(URL) as c:\n        i = c.execute('insert into t (x) values (2) returning id').fetchone()[0]\n"
            "        c.execute('select x from t where id = %s', (i,))\n")
    test = "import app\ndef test_a():\n    app.first()\ndef test_b():\n    app.second()\n"
    project(tmp_path, code, "1", "3", test)
    try:
        r, data = pentimenti(tmp_path, "--all-tests", "--fresh-db", pg_url(db))
        assert r.returncode == 0, r.stderr
        assert not [e for e in data["edits"] if any("test_b" in s for s in e["scenarios"])], r.stdout
        assert [e for e in data["edits"] if any("test_a" in s for s in e["scenarios"])], r.stdout
    finally:
        import psycopg
        with psycopg.connect(pg_url(), autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')


@needs_pg
def test_fresh_db_refuses_a_database_it_did_not_create(tmp_path):
    project(tmp_path, SQLITE, "10", "20")
    r, _ = pentimenti(tmp_path, "--fresh-db", pg_url("postgres"))
    assert r.returncode == 2 and "was not created by pentimenti, so it is not emptied" in r.stderr, r.stderr


def test_fresh_db_takes_only_postgresql(tmp_path):
    project(tmp_path, SQLITE, "10", "20")
    r, _ = pentimenti(tmp_path, "--fresh-db", "mysql://localhost/app")
    assert r.returncode == 2 and "takes a PostgreSQL URL" in r.stderr, r.stderr


@needs_pg
def test_the_report_says_whether_postgresql_runs_autovacuum(tmp_path):
    import psycopg
    from pentimenti.compare import compare
    from pentimenti.report import render
    from test_report import rec
    code = f"import psycopg\ndef go():\n    with psycopg.connect({pg_url()!r}) as c:\n        c.execute('select 1')\n"
    notes = {}
    record(tmp_path, code, notes)
    with psycopg.connect(pg_url()) as c:
        assert notes[".pg"] == c.execute("show autovacuum").fetchone()[0]
    runs = {"a": rec("a", {"x": 1})}
    r = compare(runs, runs, runs)
    r.update(base="a", head="b")
    assert "autovacuum" not in render(r)
    r["autovacuum"] = True
    assert "Start the server with -c autovacuum=off" in render(r)


UNDONE = {
    "psycopg": """import psycopg
def go():
    with psycopg.connect(URL) as c:
        c.execute('create temp table t (x int)')
        c.execute('insert into t values (1)'); c.commit()
        c.execute('insert into t values (2)'); c.rollback()
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute('create temp table t (x int)')
        c.execute('insert into t values (3)'); c.rollback()
""",
    "psycopg_async": """import asyncio, psycopg
async def a():
    async with await psycopg.AsyncConnection.connect(URL) as c:
        await c.execute('create temp table t (x int)')
        await c.execute('insert into t values (1)'); await c.commit()
        await c.execute('insert into t values (2)'); await c.rollback()
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as c:
        await c.execute('create temp table t (x int)')
        await c.execute('insert into t values (3)'); await c.rollback()
def go():
    asyncio.run(a())
""",
    "asyncpg": """import asyncio, asyncpg
async def a():
    c = await asyncpg.connect(URL)
    await c.execute('create temp table t (x int)')
    await c.execute('insert into t values (1)')
    tx = c.transaction(); await tx.start()
    await c.execute('insert into t values (2)'); await tx.rollback()
    async with c.transaction():
        await c.execute('insert into t values (3)')
    await c.close()
def go():
    asyncio.run(a())
""",
    "sqlalchemy": """import sqlalchemy as sa
def go():
    e = sa.create_engine(URL.replace('postgresql:', 'postgresql+psycopg:'))
    with e.connect() as c:
        c.exec_driver_sql('create temp table t (x int)')
        c.exec_driver_sql('insert into t values (1)'); c.commit()
        c.exec_driver_sql('insert into t values (2)'); c.rollback()
    with e.connect().execution_options(isolation_level='AUTOCOMMIT') as c:
        c.exec_driver_sql('insert into t values (3)'); c.rollback()
"""}


@needs_pg
@pytest.mark.parametrize("driver", UNDONE)
def test_postgresql_writes_undone_by_a_rollback_are_marked(tmp_path, driver):
    effects = record(tmp_path, UNDONE[driver].replace("URL", repr(pg_url())))
    got = [bool(e[2].get("undone")) for e in effects if e[0] == "sql" and e[2]["text"].startswith("insert")]
    assert got == [False, True, False]


def test_a_duration_django_stores_in_sqlite_is_recorded_as_one(tmp_path):
    pytest.importorskip("django")
    code = """import datetime, django
from django.conf import settings
settings.configure(DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}, INSTALLED_APPS=[])
django.setup()
from django.db import connection, models
class Nap(models.Model):
    duration = models.DurationField()
    class Meta:
        app_label = 'app'
def go():
    with connection.schema_editor() as e:
        e.create_model(Nap)
    Nap.objects.create(duration=datetime.timedelta(V))
    Nap.objects.update(duration=datetime.timedelta(V))
"""
    project(tmp_path, code, "microseconds=15", "microseconds=22")
    r, data = pentimenti(tmp_path)
    assert data["edits"] == [] and not data["broken"], r.stdout
    (tmp_path / "app.py").write_text(code.replace("V", "minutes=30"))
    r, data = pentimenti(tmp_path)
    assert {e["title"] for e in data["edits"]} == {"INSERT app_nap: duration has a new value",
                                                  "UPDATE app_nap: duration has a new value"}, r.stdout
    assert "timedelta" in r.stdout, r.stdout


# Each writes 250 rows from a generator, or from the list of them, and fails if one is missing.
MANY = {
    "sqlite3": "import sqlite3\ndef go():\n    c = sqlite3.connect(':memory:')\n    c.execute('create table t (x)')\n"
               "    c.executemany('insert into t values (?)', ROWS)\n    assert c.execute('select count(*) from t').fetchone()[0] == 250\n",
    "django": "import django\nfrom django.conf import settings\n"
              "settings.configure(DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}})\ndjango.setup()\n"
              "from django.db import connection\ndef go():\n    c = connection.cursor()\n    c.execute('create table t (x)')\n"
              "    c.executemany('insert into t values (%s)', ROWS)\n    c.execute('select count(*) from t')\n    assert c.fetchone()[0] == 250\n",
    "psycopg": "import psycopg\ndef go():\n    with psycopg.connect(URL) as c:\n        cur = c.cursor()\n        cur.execute('create temp table t (x int)')\n"
               "        cur.executemany('insert into t values (%s)', ROWS)\n        assert cur.execute('select count(*) from t').fetchone()[0] == 250\n",
    "psycopg async": "import asyncio, psycopg\nasync def a():\n    async with await psycopg.AsyncConnection.connect(URL) as c:\n        cur = c.cursor()\n"
                     "        await cur.execute('create temp table t (x int)')\n        await cur.executemany('insert into t values (%s)', ROWS)\n"
                     "        await cur.execute('select count(*) from t')\n        assert (await cur.fetchone())[0] == 250\ndef go():\n    asyncio.run(a())\n",
    "psycopg2": "import psycopg2\ndef go():\n    c = psycopg2.connect(URL)\n    cur = c.cursor()\n    cur.execute('create temp table t (x int)')\n"
                "    cur.executemany('insert into t values (%s)', ROWS)\n    cur.execute('select count(*) from t')\n    assert cur.fetchone()[0] == 250\n    c.close()\n",
    "asyncpg": "import asyncio, asyncpg\nasync def a():\n    c = await asyncpg.connect(URL)\n    await c.execute('create temp table t (x int)')\n"
               "    await c.executemany('insert into t values ($1)', ROWS)\n    assert await c.fetchval('select count(*) from t') == 250\n"
               "    await c.close()\ndef go():\n    asyncio.run(a())\n"}


@pytest.mark.parametrize("driver", [d if d in ("sqlite3", "django") else pytest.param(d, marks=needs_pg) for d in MANY])
def test_rows_from_a_generator_are_still_written(tmp_path, driver):
    """To record the rows, the probes read the generator to its end and left the app none: 40 tests of datasette failed
    under pentimenti, and an app that did not check would have written nothing on either version."""
    got = []
    for name, rows in (("list", "[(i,) for i in range(250)]"), ("generator", "((i,) for i in range(250))")):
        (tmp_path / name).mkdir()
        effects = record(tmp_path / name, MANY[driver].replace("ROWS", rows).replace("URL", repr(PG and pg_url())))
        got.append([e[2]["params"] for e in effects if e[0] == "sql" and e[2]["text"].startswith("insert")])
    assert got[0] == got[1] and len(got[0]) == 1 and got[0][0][:2] == ["250 rows", "0" if "0" in got[0][0] else 0], [g[:1] for g in got]


# ------------------------------------------------------------ MySQL and MariaDB
# PENTIMENTI_TEST_MYSQL is the URL of a user that may use the database it names, such as mysql://u:p@127.0.0.1/test
MYSQL = os.environ.get("PENTIMENTI_TEST_MYSQL", "")
needs_mysql = pytest.mark.skipif(not MYSQL, reason="PENTIMENTI_TEST_MYSQL is not set")
MY_SYNC = """
def go():
    c = CONNECT
    cur = c.cursor()
    cur.execute("create temporary table t (x int)")
    cur.execute("insert into t values (%s)", (1,)); c.commit()
    cur.execute("insert into t values (%s)", (2,)); c.rollback()
    cur.execute("insert into t values (%s)", (3,))
    cur.executemany("insert into t values (%s)", [(i,) for i in range(5)])
    c.commit()
    cur.execute("select count(*) from t"); assert cur.fetchall()[0][0] == 7
    c.close()
"""
MY_ASYNC = """
async def a():
    c = await CONNECT
    cur = await c.cursor()
    await cur.execute("create temporary table t (x int)")
    await cur.execute("insert into t values (%s)", (1,)); await c.commit()
    await cur.execute("insert into t values (%s)", (2,)); await c.rollback()
    await cur.execute("insert into t values (%s)", (3,))
    await cur.executemany("insert into t values (%s)", [(i,) for i in range(5)])
    await c.commit()
    c.close()
def go():
    asyncio.run(a())
"""


def my_connect():
    from urllib.parse import urlsplit
    u = urlsplit(MYSQL)
    return f"host={u.hostname!r}, port={u.port or 3306}, user={u.username!r}, password={u.password!r}, "


@needs_mysql
@pytest.mark.parametrize("driver", ["pymysql", "MySQLdb", "mysql.connector", "aiomysql"])
def test_mysql_drivers_without_an_orm(tmp_path, driver):
    """Each statement once, though the drivers' executemany calls execute, and what a rollback undoes marked."""
    pytest.importorskip(driver)
    db = MYSQL.rpartition("/")[2]
    code = f"import asyncio, {driver}\n" + (MY_ASYNC if driver == "aiomysql" else MY_SYNC).replace(
        "CONNECT", f"{driver}.connect({my_connect()}{'db' if driver == 'aiomysql' else 'database'}={db!r})")
    got = [(e[2]["params"], bool(e[2].get("undone"))) for e in record(tmp_path, code) if e[2].get("text", "").startswith("insert")]
    assert got == [(["1"], False), (["2"], True), (["3"], False), (["5 rows", "0", "1", "2", "3", "4"], False)]


@needs_mysql
@pytest.mark.parametrize("driver", ["pymysql", "mysqlconnector"])
def test_mysql_under_an_orm_is_recorded_once(tmp_path, driver):
    """And not what SQLAlchemy asks a new connection for itself, such as SELECT VERSION()."""
    pytest.importorskip({"mysqlconnector": "mysql.connector"}.get(driver, driver))
    code = (f"import sqlalchemy as sa\ndef go():\n    e = sa.create_engine({MYSQL.replace('mysql:', f'mysql+{driver}:')!r})\n"
            "    with e.begin() as c:\n        c.exec_driver_sql('create temporary table t (x int)')\n"
            "        c.exec_driver_sql('insert into t values (%s)', (1,))\n")
    notes = {}
    assert [e[2]["text"][:6] for e in record(tmp_path, code, notes) if e[0] == "sql"] == ["create", "insert"]
    assert notes["ids_grow"]        # automatic ids do not go back with a rollback: the comparison allows for it


# ------------------------------------------------------------ a statement given by name
BY_NAME = {
    "psycopg": "import psycopg\ndef go():\n    with psycopg.connect(URL) as c:\n        c.cursor().execute(query='select 1', params=())\n",
    "psycopg2": "import psycopg2\ndef go():\n    psycopg2.connect(URL).cursor().execute(query='select 1', vars=())\n",
    "asyncpg": "import asyncio, asyncpg\nasync def a():\n    c = await asyncpg.connect(URL)\n    assert await c.fetchval(query='select 1') == 1\n"
               "def go():\n    asyncio.run(a())\n"}


@needs_pg
@pytest.mark.parametrize("driver", BY_NAME)
def test_a_query_given_by_name_still_runs(tmp_path, driver):
    """The probes called it `sql`, so `execute(query=...)` raised a TypeError that the app alone does not."""
    assert [e[2]["text"] for e in record(tmp_path, BY_NAME[driver].replace("URL", repr(pg_url()))) if e[0] == "sql"] == ["select 1"]


@needs_pg
@pytest.mark.parametrize("cursor", ["DictCursor", "RealDictCursor", "NamedTupleCursor"])
def test_psycopg2_cursors_of_another_class(tmp_path, cursor):
    code = (f"import psycopg2\nfrom psycopg2.extras import {cursor}, execute_values\ndef go():\n    c = psycopg2.connect({pg_url()!r})\n"
            f"    cur = c.cursor(cursor_factory={cursor})\n    cur.execute('create temp table t (x int)')\n"
            "    cur.execute('insert into t values (%s)', (1,))\n    execute_values(cur, 'insert into t values %s', [(2,), (3,)])\n"
            "    cur.execute('select x from t order by x')\n    assert [r[0] if not isinstance(r, dict) else r['x'] for r in cur] == [1, 2, 3]\n")
    got = [e[2]["text"] for e in record(tmp_path, code) if e[0] == "sql"]
    assert got == ["create temp table t (x int)", "insert into t values (%s)", "insert into t values (2),(3)", "select x from t order by x"]
