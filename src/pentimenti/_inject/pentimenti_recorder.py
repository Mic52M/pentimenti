"""Records the observable effects of each test. Injected into the project's own process.

Standard library only, apart from the optional `time_machine`. It must never break the
program it observes, so every probe swallows its own errors.
"""
import atexit, gc, importlib, json, os, random, re, sys, threading, time, uuid, zlib

OUT = os.environ["PENTIMENTI_OUT"]
SEED = os.environ.get("PENTIMENTI_SEED", "1")
CLOCK = float(os.environ.get("PENTIMENTI_CLOCK", "0"))
CWD = os.getcwd()
try:
    import socket
    HOST = socket.gethostname()
except Exception:
    HOST = ""
MAX_TEXT = 400_000

_lock = threading.RLock()
_current = None
_count = 0
_order = {}


_in_class = {}


def _place(name):
    """Which instant the scenario starts at, the same in every run. Its place in the whole collection when the
    runner gives it (pytest, in every worker of a parallel run too). In a worker of another parallel runner
    (Django's), which hands out whole test classes in no fixed order: a place that depends on the class, then
    the test's place in it. Otherwise its place in this process."""
    if name in _order:
        return _order[name] + 1
    try:
        import multiprocessing
        worker = multiprocessing.parent_process() is not None
    except Exception:
        worker = False
    if not worker:
        return _count
    cls = name.rsplit(".", 1)[0]
    _in_class[cls] = _in_class.get(cls, 0) + 1
    return (zlib.crc32(cls.encode()) % 720) * 12 + _in_class[cls]


def set_order(names):
    """The scenarios in the order the runner will run them, as one process would."""
    _order.clear()
    _order.update((n, i) for i, n in enumerate(names))
_busy = threading.local()


def emit(kind, ident, **fields):
    """Append one effect to the running scenario, and return its fields as recorded."""
    if _current is None or getattr(_busy, "on", False):
        return
    _busy.on = True
    try:
        _current["effects"].append([kind, str(ident), {k: _plain(v) for k, v in fields.items()}])
        return _current["effects"][-1][2]
    except Exception:
        pass
    finally:
        _busy.on = False


def _bytes(b):
    """Text as text. A zip as the names and text of its files, since its bytes hold dates.
    Other binary data as its size."""
    if b[:4] == b"PK\x03\x04":
        try:
            import io
            import zipfile
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                parts = []
                for i in z.infolist():
                    data = z.read(i) if i.file_size <= MAX_TEXT else b""
                    inner = data.decode("utf8", "replace")
                    shown = inner if data and inner.count("\ufffd") <= len(inner) // 100 else f"<{i.file_size} bytes>"
                    parts.append(f"{i.filename}: {shown}")
                return "zip " + "\n".join(parts)
        except Exception:
            pass
    t = b.decode("utf8", "replace")
    if t.count("\ufffd") <= len(t) // 100:
        return t
    return f"<{len(b)} bytes of binary data>"


def _plain(v):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, (bytes, bytearray)):
        v = _bytes(bytes(v))
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    v = (v if isinstance(v, str) else repr(v))[:MAX_TEXT].replace(CWD, ".")
    return v.replace(HOST, "<host>") if len(HOST) >= 4 and HOST != "localhost" else v


# --------------------------------------------------------------- determinism
_prng = random.Random(0)


def _seed(name):
    z = zlib.crc32((SEED + name).encode())
    _prng.seed(z)
    random.seed(z)


def _pin_randomness():
    def urandom(n):
        return _prng.randbytes(n)

    os.urandom = urandom
    random._urandom = urandom
    # random.Random() with no seed (Faker's generator among them) seeds itself from the system, not os.urandom
    seed = random.Random.seed

    def pinned(self, a=None, version=2):
        seed(self, _prng.getrandbits(64) if a is None and self is not _prng else a, version)
    random.Random.seed = pinned
    s = random.SystemRandom
    s.random = lambda self: _prng.random()
    s.getrandbits = lambda self, k: _prng.getrandbits(k)
    s.randbytes = lambda self, n: _prng.randbytes(n)
    s._randbelow = lambda self, n: _prng.randrange(n)
    uuid.uuid4 = lambda: uuid.UUID(bytes=_prng.randbytes(16), version=4)


_travel, _expected = None, None
time_machine = None


def start_clock():
    global time_machine
    if CLOCK:
        try:
            import time_machine
        except Exception:
            return
        _set_clock(0)


def _set_clock(n):
    """Scenario n always starts at the same instant, in every run."""
    global _travel, _expected
    if time_machine is None or not CLOCK:
        return
    try:
        if _travel is not None:
            start, at = _expected
            if abs(time.time() - start - (time.perf_counter() - at)) > 300:
                return      # the test suite set its own clock: leave it alone
            _travel.stop()
        _expected = (CLOCK + n * 5, time.perf_counter())
        _travel = time_machine.travel(_expected[0], tick=True)
        _travel.start()
    except Exception:
        _travel = None


# ----------------------------------------------------------------- scenarios
def begin(name, expect=None):
    global _current, _count
    if _current is not None:
        return False
    _count += 1
    gc.collect(1 if _count % 50 else 2)     # automatic collection is off: see install()
    _set_clock(_place(name))
    _map_restart()
    _seed(name)
    _writes.clear()
    _teardown(False)
    _current = {"scenario": name, "effects": [], "ok": True, "error": ""}
    if expect:
        _current["expect"] = expect
    return True


def end(ok=True, error=""):
    global _current, _after
    cur, _current = _current, None
    _map_restart()
    if cur is None:
        return
    _after = cur["scenario"]
    error = str(error)
    if len(error) > 4000:   # an assertion may print a whole page after the line that names it
        error = error[:2000] + "\n…\n" + error[-1500:]
    cur["ok"], cur["error"] = bool(ok), error
    with _lock, open(os.path.join(OUT, f"{os.getpid()}.jsonl"), "a", encoding="utf8") as f:
        f.write(json.dumps(cur, ensure_ascii=False) + "\n")


# ------------------------------------------------------------ test map
# Which functions of the project each test starts, to run later only the tests that reach a change.
_map_on, _shared = False, 0


def _map_restart():
    if _map_on:
        sys.monitoring.restart_events()     # each function reports again once in the next stretch


def shared(on):
    """Called by the pytest plugin around a fixture shared by several tests: what runs there is not one test's."""
    global _shared
    _shared += 1 if on else -1
    _map_restart()


def _map_code():
    global _map_on
    if not os.environ.get("PENTIMENTI_MAP"):
        return

    def cannot(why):
        try:
            with open(os.path.join(OUT, f"{os.getpid()}.nomap"), "w") as f:
                f.write(why)
        except OSError:
            pass

    if not hasattr(sys, "monitoring"):
        return cannot(f"the project runs Python {sys.version_info[0]}.{sys.version_info[1]}, "
                      "and mapping tests to functions needs Python 3.12 or newer")
    m = sys.monitoring
    tool = next((i for i in (3, 4, 5) if m.get_tool(i) is None), None)
    if tool is None:
        return cannot("other tools already use every sys.monitoring slot pentimenti can take")
    root = os.path.normpath(os.environ.get("PENTIMENTI_ROOT", CWD)) + os.sep
    names, per, outside = {}, {}, set()

    def start(code, offset):
        f = code.co_filename
        if f.startswith(root) and "site-packages" not in f:
            i = names.setdefault(f[len(root):].replace(os.sep, "/") + "::" + code.co_qualname, len(names))
            cur = _current
            if cur is None or _shared:
                outside.add(i)
            else:
                per.setdefault(cur["scenario"], set()).add(i)
        return m.DISABLE

    m.use_tool_id(tool, "pentimenti-map")
    m.register_callback(tool, m.events.PY_START, start)
    m.set_events(tool, m.events.PY_START)
    _map_on = True

    def save():
        with open(os.path.join(OUT, f"{os.getpid()}.map"), "w") as f:
            json.dump({"names": list(names), "scenarios": {k: sorted(v) for k, v in per.items()},
                       "outside": sorted(outside)}, f)

    atexit.register(save)


def _env_print():
    """The installed packages, so that a base run kept from earlier is not compared with a head run on other ones."""
    try:
        from importlib import metadata
        dists = sorted({f"{d.metadata['Name']}=={d.version}" for d in metadata.distributions()})
        with open(os.path.join(OUT, f"{os.getpid()}.env"), "w") as f:
            f.write(sys.version + "\n" + "\n".join(dists))
    except Exception:
        pass


_skip = None


def skipped():
    """Tests left out: they do not reach the change (PENTIMENTI_SKIP names a file with one name per line)."""
    global _skip
    if _skip is None:
        p = os.environ.get("PENTIMENTI_SKIP")
        try:
            _skip = set(open(p, encoding="utf8").read().splitlines()) if p else set()
        except OSError:
            _skip = set()
    return _skip


# ------------------------------------------------------------ changed lines
_hits = set()


def _watch_lines():
    path = os.environ.get("PENTIMENTI_WATCH")
    if not path:
        return

    def cannot(why):
        try:
            with open(os.path.join(OUT, f"{os.getpid()}.nolines"), "w") as f:
                f.write(why)
        except OSError:
            pass

    if not hasattr(sys, "monitoring"):
        return cannot(f"the project runs Python {sys.version_info[0]}.{sys.version_info[1]}, "
                      "and recording which lines ran needs Python 3.12 or newer")
    # Changed lines are named from the repository root, which is not CWD when the app is in a subfolder.
    root = os.environ.get("PENTIMENTI_ROOT", CWD)
    watch = {os.path.normpath(os.path.join(root, k)): (k, set(v)) for k, v in json.load(open(path)).items()}
    m = sys.monitoring
    tool = next((i for i in (4, 3, 5) if m.get_tool(i) is None), None)
    if tool is None:
        return cannot("other tools already use every sys.monitoring slot pentimenti can take")
    m.use_tool_id(tool, "pentimenti")

    def line(code, n):
        w = watch.get(code.co_filename)
        if w and n in w[1]:
            _hits.add((w[0], n))
        return m.DISABLE

    m.register_callback(tool, m.events.LINE, line)
    m.set_events(tool, m.events.LINE)

    def save():
        with open(os.path.join(OUT, f"{os.getpid()}.lines"), "w") as f:
            json.dump(sorted(_hits), f)

    atexit.register(save)


# ------------------------------------------------------------------- probes
def _wrap(owner, name, before=None, after=None, failed=None):
    orig = getattr(owner, name)

    def wrapper(*a, **k):
        if before:
            try:
                before(*a, **k)
            except Exception:
                pass
        try:
            r = orig(*a, **k)
        except Exception as exc:
            if failed:
                try:
                    failed(exc, *a, **k)
                except Exception:
                    pass
            raise
        if after:
            try:
                after(r, *a, **k)
            except Exception:
                pass
        return r

    wrapper.__name__ = name
    wrapper.__wrapped__ = orig
    setattr(owner, name, wrapper)


def _raised(exc):
    return f"raised {type(exc).__name__}"


def _wrap_async(owner, name, after, failed=None):
    orig = getattr(owner, name)

    async def wrapper(*a, **k):
        try:
            r = await orig(*a, **k)
        except Exception as exc:
            if failed:
                try:
                    failed(exc, *a, **k)
                except Exception:
                    pass
            raise
        try:
            after(r, *a, **k)
        except Exception:
            pass
        return r

    wrapper.__name__ = name
    wrapper.__wrapped__ = orig
    setattr(owner, name, wrapper)


# psycopg 3 wraps numbers to choose their PostgreSQL type: Int4(100) is 100 to the program.
_NUMBERS = {"Int2": int, "Int4": int, "Int8": int, "Oid": int, "Float4": float, "Float8": float}


def _value(v):
    kind = _NUMBERS.get(type(v).__name__)
    if kind and type(v).__module__.startswith("psycopg"):
        return repr(kind(v))
    return repr(v)


# ------------------------------------------------------------ PostgreSQL sequences
# A sequence does not go back when a test rolls back, so the ids a test gets depend on every insert before it.
# A change that inserts fewer rows early would shift the ids of every later test. Each scenario, and what
# runs after it (class level setup), starts every sequence at a value that depends only on its name.
_SEQ_BASE, _SEQ_SPAN, _SEQ_SLOTS = 1_000_000_000, 1000, 1_000_000
_seq_slots, _seq_done = {}, {}
_after = "start"


def _seq_slot(key):
    """A window of ids for this key, the same in every run; two keys never share one."""
    if key not in _seq_slots:
        n = zlib.crc32(key.encode()) % _SEQ_SLOTS
        taken = set(_seq_slots.values())
        while n in taken:
            n = (n + 1) % _SEQ_SLOTS
        _seq_slots[key] = n
    return _SEQ_BASE + _seq_slots[key] * _SEQ_SPAN


def _pin_statement(dbname):
    """The statement to run before the first one of a scenario (or of what follows one) on a PostgreSQL
    database, or None when it already ran."""
    key = _current["scenario"] if _current is not None else "after:" + _after
    if _seq_done.get(dbname) == key or getattr(_busy, "on", False):
        return None
    _seq_done[dbname] = key
    start = _seq_slot(key)
    global _pg_noted
    if not _pg_noted:
        _pg_noted = True
        _note_autovacuum()
    # A failure inside the block is caught by PostgreSQL itself, so the test's transaction goes on.
    return ("DO $pentimenti$ BEGIN PERFORM setval(format('%I.%I', schemaname, sequencename)::regclass, "
            f"{start}, false) FROM pg_sequences WHERE max_value >= {start + _SEQ_SPAN}; "
            "EXCEPTION WHEN OTHERS THEN NULL; END $pentimenti$")


_pg_noted, _pg_ask = False, []


def _note_autovacuum(value=None):
    """Note whether the server runs autovacuum: the report warns, as it reorders rows on its own."""
    if value is None:
        _pg_ask.append(True)        # the caller asks the server and calls again with the answer
        return
    try:
        with open(os.path.join(OUT, f"{os.getpid()}.pg"), "w") as f:
            f.write(str(value))
    except OSError:
        pass


def _pin_sequences(dbapi_conn, dbname):
    stmt = _pin_statement(dbname)
    if stmt is None:
        return
    _busy.on = True
    try:
        cur = dbapi_conn.cursor()
        try:
            if _pg_ask:
                _pg_ask.clear()
                try:
                    cur.execute("SELECT current_setting('autovacuum')")
                    _note_autovacuum(cur.fetchone()[0])
                except Exception:
                    pass
            cur.execute(stmt)
        finally:
            cur.close()
    except Exception:
        pass
    finally:
        _busy.on = False


async def _pin_sequences_async(run, dbname):
    stmt = _pin_statement(dbname)
    if stmt is None:
        return
    _busy.on = True
    try:
        await run(stmt)
    except Exception:
        pass
    finally:
        _busy.on = False


def _sql(sql, params, many=False):
    try:
        flat = lambda p: [f"{k}={_value(v)}" for k, v in p.items()] if isinstance(p, dict) else [_value(x) for x in p]
        params = params or []
        if many and isinstance(params, (list, tuple)) and params and isinstance(params[0], (list, tuple, dict)):
            p = [f"{len(params)} rows"] + [x for row in params[:20] for x in flat(row)]
        else:
            p = flat(params)
    except Exception:
        p = [repr(params)]
    return emit("sql", "", text=str(sql), params=p)


# ------------------------------------------------------------ writes that are rolled back
# For each connection, the writes of its open transaction and the savepoints between them. A rollback marks
# the writes it undoes: the statement ran, but nothing of it is left.
_writes = {}
_no_write = re.compile(r"\s*(SELECT|SAVEPOINT|RELEASE|ROLLBACK|BEGIN|START|COMMIT|END|PRAGMA|SET|SHOW|EXPLAIN)\b", re.I)
_tearing = False


def _teardown(on):
    """A test framework that undoes the whole test afterwards says nothing about the app."""
    global _tearing
    _tearing = on


def _wrote(conn, effect, sql):
    if effect is not None and not _no_write.match(str(sql)):
        _writes.setdefault(id(conn), []).append(effect)


def _savepoint(conn, name):
    _writes.setdefault(id(conn), []).append(str(name))


def _committed(conn):
    _writes.pop(id(conn), None)


def _rolled_back(conn, savepoint=None):
    log = _writes.get(id(conn))
    if not log or _tearing:
        return
    at = 0
    if savepoint is not None:
        if str(savepoint) not in log:       # set before the scenario: what it undoes is not known
            return
        at = len(log) - log[::-1].index(str(savepoint))
    for effect in log[at:]:
        if isinstance(effect, dict):
            effect["undone"] = True
    del log[at:]


_TX = re.compile(r"\s*(?:(BEGIN|START TRANSACTION|COMMIT|END)\b|SAVEPOINT\s+(\S+)|ROLLBACK(?:\s+(?:TRANSACTION|WORK))?(?:\s+TO(?:\s+SAVEPOINT)?\s+(\S+))?)", re.I)


def _track(conn, effect, sql):
    """Follow a transaction from the statements a driver is given."""
    m = _TX.match(str(sql))
    if not m:
        _wrote(conn, effect, sql)
    elif m[1]:
        _committed(conn)
    elif m[2]:
        _savepoint(conn, m[2].rstrip(";"))
    else:
        _rolled_back(conn, m[3] and m[3].rstrip(";"))


# Set while an ORM that is already recorded runs a statement, so that its driver does not record it again.
_orm = threading.local()


def _raw():
    return not getattr(_orm, "on", False)


def _django_pg(self):
    db = self.db
    if db.vendor == "postgresql":
        _pin_sequences(db.connection, db.settings_dict.get("NAME") or db.alias)


def p_django_db(m):
    for name, many in (("execute", False), ("executemany", True)):
        orig = getattr(m.CursorWrapper, name)

        def wrapper(self, sql, *a, _orig=orig, _many=many, **k):
            try:
                _django_pg(self)
                effect = _sql(sql, a[0] if a else k.get("params", k.get("param_list")), _many)
                spans, _spans.seen = getattr(_spans, "seen", None), []
                if spans and effect is not None:
                    effect["spans"] = spans
                if self.db.in_atomic_block or not self.db.autocommit:
                    _wrote(self.db, effect, sql)
            except Exception:
                pass
            was, _orm.on = getattr(_orm, "on", False), True
            try:
                return _orig(self, sql, *a, **k)
            finally:
                _orm.on = was

        wrapper.__name__, wrapper.__wrapped__ = name, orig
        setattr(m.CursorWrapper, name, wrapper)


# Without a type for durations (SQLite, MySQL) Django sends whole microseconds: noted with their column,
# or nothing would tell them from any other number.
_spans = threading.local()


def p_django_durations(m):
    orig = m.DurationField.get_db_prep_value

    def get_db_prep_value(self, value, connection, prepared=False):
        out = orig(self, value, connection, prepared)
        try:
            if type(out) is int:
                _spans.seen = (getattr(_spans, "seen", None) or [])[-99:] + [[self.column, out]]
        except Exception:
            pass
        return out

    get_db_prep_value.__wrapped__ = orig
    m.DurationField.get_db_prep_value = get_db_prep_value


def p_django_transactions(m):
    W = m.BaseDatabaseWrapper
    _wrap(W, "_savepoint", after=lambda r, self, sid: _savepoint(self, sid))
    _wrap(W, "_savepoint_rollback", after=lambda r, self, sid: _rolled_back(self, sid))
    _wrap(W, "_commit", after=lambda r, self: _committed(self))
    _wrap(W, "_rollback", after=lambda r, self: _rolled_back(self))


def p_django_testcase(m):
    orig = m.TestCase.__dict__["_rollback_atomics"].__func__

    def _rollback_atomics(cls, atomics):
        was = _tearing
        _teardown(True)
        try:
            return orig(cls, atomics)
        finally:
            _teardown(was)

    m.TestCase._rollback_atomics = classmethod(_rollback_atomics)


def p_sqlalchemy(m):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    def before(conn, cur, sql, params, ctx, many):
        if conn.dialect.name == "postgresql":
            _pin_sequences(conn.connection.dbapi_connection, str(conn.engine.url.database))
        _track(conn.connection.dbapi_connection, _sql(sql, params, many), sql)     # savepoints are statements too
        _orm.on = True

    def after(*a, **k):
        _orm.on = False

    event.listen(Engine, "before_cursor_execute", before)
    event.listen(Engine, "after_cursor_execute", after)
    event.listen(Engine, "handle_error", after)

    def on(name, f):
        def listener(conn):
            try:
                auto = getattr(conn, "_is_autocommit_isolation", None)      # there a rollback undoes nothing
                if not (auto and auto()):
                    f(conn.connection.dbapi_connection)
            except Exception:
                pass
        event.listen(Engine, name, listener)

    on("commit", _committed)
    on("rollback", _rolled_back)


def _raw_sync(owner, name, many, pin=None):
    """Record a driver's own execute, unless an ORM that is recorded already called it."""
    orig = getattr(owner, name)

    def wrapper(self, sql, *a, **k):
        if _raw() and not getattr(_busy, "on", False):
            try:
                if pin:
                    pin(self)
                text = sql if isinstance(sql, str) else getattr(sql, "as_string", lambda c: repr(sql))(self)
                _track(self.connection, _sql(
                    text, a[0] if a else k.get("params", k.get("params_seq", k.get("vars", k.get("vars_list")))), many), text)
            except Exception:
                pass
        return orig(self, sql, *a, **k)

    wrapper.__name__, wrapper.__wrapped__ = name, orig
    setattr(owner, name, wrapper)


def p_psycopg(m):
    def pin(cur):
        if not isinstance(cur, m.AsyncCursor):
            _pin_sequences(cur.connection, cur.connection.info.dbname)

    for cls in (m.Cursor, m.ClientCursor, m.ServerCursor):
        for name in ("execute", "executemany"):
            if name in vars(cls):
                _raw_sync(cls, name, name == "executemany", pin)
    for cls in (m.AsyncCursor, m.AsyncClientCursor, m.AsyncServerCursor):
        for name in ("execute", "executemany"):
            if name not in vars(cls):
                continue
            orig = getattr(cls, name)

            async def wrapper(self, sql, *a, _orig=orig, _many=name == "executemany", **k):
                if _raw() and not getattr(_busy, "on", False):
                    try:
                        conn = self.connection
                        await _pin_sequences_async(lambda s: conn.execute(s), conn.info.dbname)
                        text = sql if isinstance(sql, str) else sql.as_string(conn)
                        _track(conn, _sql(text, a[0] if a else k.get("params", k.get("params_seq")), _many), text)
                    except Exception:
                        pass
                return await _orig(self, sql, *a, **k)

            wrapper.__name__, wrapper.__wrapped__ = name, orig
            setattr(cls, name, wrapper)
    # In autocommit there is nothing to undo: the status says whether a transaction is open.
    idle = m.pq.TransactionStatus.IDLE

    def open_only(self):
        self.__dict__["_pentimenti_open"] = self.info.transaction_status != idle

    def undone(r, self):
        if self.__dict__.pop("_pentimenti_open", False):
            _rolled_back(self)

    _wrap(m.Connection, "rollback", before=open_only, after=undone)
    _wrap(m.Connection, "commit", after=lambda r, self: _committed(self))
    rollback = m.AsyncConnection.rollback

    async def wrapper(self):
        was = self.info.transaction_status != idle
        await rollback(self)
        if was:
            _rolled_back(self)

    wrapper.__name__, wrapper.__wrapped__ = "rollback", rollback
    m.AsyncConnection.rollback = wrapper
    _wrap_async(m.AsyncConnection, "commit", lambda r, self: _committed(self))


def p_psycopg2(m):
    import psycopg2.extensions as ext

    class Cursor(ext.cursor):
        pass

    def pin(cur):
        _pin_sequences(cur.connection, cur.connection.info.dbname)

    _raw_sync(Cursor, "execute", False, pin)
    _raw_sync(Cursor, "executemany", True, pin)
    orig = m.connect

    def connect(*a, **k):
        conn = orig(*a, **k)
        try:
            if "cursor_factory" not in k and "connection_factory" not in k and conn.cursor_factory is None:
                conn.cursor_factory = Cursor
        except Exception:
            pass
        return conn

    connect.__wrapped__ = orig
    m.connect = connect


def p_asyncpg(m):
    C = m.Connection
    for name, many in (("execute", False), ("executemany", True), ("fetch", False), ("fetchrow", False), ("fetchval", False)):
        if not hasattr(C, name):
            continue
        orig = getattr(C, name)

        async def wrapper(self, sql, *a, _orig=orig, _many=many, **k):
            if _raw() and not getattr(_busy, "on", False):
                try:
                    db = self._params.database if hasattr(self, "_params") else "asyncpg"
                    await _pin_sequences_async(lambda s: _execute(self, s), db)
                    params = a[0] if _many and a else list(a)
                    _track(self, _sql(sql, params, _many), sql)
                except Exception:
                    pass
            return await _orig(self, sql, *a, **k)

        wrapper.__name__, wrapper.__wrapped__ = name, orig
        setattr(C, name, wrapper)
    _execute = C.execute.__wrapped__


def p_sqlite3(m):
    class Cursor(m.Cursor):
        pass

    _raw_sync(Cursor, "execute", False)
    _raw_sync(Cursor, "executemany", True)

    class Connection(m.Connection):
        def cursor(self, factory=None, *a, **k):
            return super().cursor(factory or Cursor, *a, **k)

        # As sqlite3 does in C, where the cursor() above is not looked up.
        def execute(self, sql, parameters=(), /):
            return self.cursor().execute(sql, parameters)

        def executemany(self, sql, parameters, /):
            return self.cursor().executemany(sql, parameters)

        def commit(self):
            super().commit()
            _committed(self)

        def rollback(self):
            was = self.in_transaction
            super().rollback()
            if was:
                _rolled_back(self)

        def __exit__(self, kind, *a):       # in C it does not go through the methods above
            was = self.in_transaction
            out = super().__exit__(kind, *a)
            if was and not self.in_transaction:
                (_committed if kind is None else _rolled_back)(self)
            return out

    orig = m.connect

    def connect(*a, **k):
        if len(a) < 6 and "factory" not in k:
            k["factory"] = Connection
        return orig(*a, **k)

    connect.__wrapped__ = orig
    m.connect = connect


# Response headers that change what a browser or client does. Others (date, length, etag) are left out.
HEADERS = ("www-authenticate", "access-control-allow-origin", "access-control-allow-credentials",
           "access-control-allow-methods", "access-control-allow-headers", "content-security-policy",
           "strict-transport-security", "x-frame-options", "x-content-type-options", "referrer-policy",
           "cache-control", "content-disposition")


def _pairs(headers):
    for name in ("multi_items", "items"):
        f = getattr(headers, name, None)
        if f is not None:
            try:
                return [(str(k).lower(), str(v)) for k, v in f()]
            except Exception:
                pass
    return []


def _cookie(text):
    """`name=value; attrs` as (name, value-or-mask; attrs). Long values are session tokens."""
    first, _, attrs = text.partition(";")
    name, _, value = first.partition("=")
    value = value.strip()
    if len(value) >= 16:
        value = "<value>"
    attrs = "; ".join(sorted(a.strip() for a in attrs.split(";") if a.strip() and not a.strip().lower().startswith("expires=")))
    return name.strip(), value + ("; " + attrs if attrs else "")


def _creds(headers, cookies=None):
    """Whether a request to the app carried credentials: an Authorization header or any cookie."""
    pairs = headers.items() if hasattr(headers, "items") else headers or ()
    names = {(k.decode("latin-1") if isinstance(k, bytes) else str(k)).lower() for k, _ in pairs}
    return "sent" if {"authorization", "cookie"} & names or cookies else "none"


def _response(method, path, status, headers, body, cookies=(), credentials=None):
    pairs = _pairs(headers)
    h = dict(pairs)
    picked = {k: h[k] for k in HEADERS if k in h}
    jar = dict(_cookie(v) for k, v in pairs if k == "set-cookie")
    jar.update(_cookie(c) for c in cookies)
    if jar:
        picked["set-cookie"] = jar
    return emit("response", f"{method} {path}", status=status, type=h.get("content-type"), location=h.get("location"),
                headers=picked, body=body, **({"credentials": credentials} if credentials else {}))


def p_django_client(m):
    def after(r, self, *a, **req):
        body = b"" if getattr(r, "streaming", False) else r.content
        cookies = [m.OutputString() for m in getattr(r, "cookies", {}).values()]
        sent = {k: v for k, v in req.items() if k == "HTTP_AUTHORIZATION"}
        # The cookies the request carried: the client's jar already holds those the response set
        meta = getattr(getattr(r, "wsgi_request", None), "META", None)
        jar = {"cookie": meta["HTTP_COOKIE"]} if meta is not None and meta.get("HTTP_COOKIE") else None
        if meta is None:
            jar = dict(getattr(self, "cookies", {}) or {})
        _response(req.get("REQUEST_METHOD"), req.get("PATH_INFO"), r.status_code, r.headers, body, cookies,
                  credentials=_creds({"authorization": 1} if sent else {}, cookies=jar))

    def failed(exc, self, *a, **req):
        emit("response", f"{req.get('REQUEST_METHOD')} {req.get('PATH_INFO')}", status=_raised(exc), body=str(exc))

    _wrap(m.Client, "request", after=after, failed=failed)


def _attachments(items):
    """Each attachment as `name (type, size)`: what a reader of the email would see."""
    out = []
    for a in items or ():
        try:
            if isinstance(a, (tuple, list)):
                name, content, kind = (list(a) + [None, None, None])[:3]
                size = len(content.encode() if isinstance(content, str) else content) if isinstance(content, (str, bytes)) else None
                out.append(f"{name} ({kind or 'unknown type'}{f', {size} bytes' if size is not None else ''})")
            else:
                out.append(f"{a.get_filename() or 'unnamed'} ({a.get_content_type()})")
        except Exception:
            out.append("<attachment>")
    return out


def p_django_mail(m):
    def before(self, *a, **k):
        html = [str(c) for c, t in (getattr(self, "alternatives", None) or ()) if "html" in str(t)]
        emit("email", "email", subject=self.subject, to=self.to, sender=self.from_email, body=str(self.body),
             **({"html": html[0] if len(html) == 1 else html} if html else {}),
             **({"attachments": _attachments(self.attachments)} if getattr(self, "attachments", None) else {}))
    _wrap(m.EmailMessage, "send", before=before)


def _sent(headers):
    """Request headers by name, each value as a short fingerprint: enough to tell a different token, without the token."""
    import hashlib
    out = {}
    pairs = headers.items() if hasattr(headers, "items") else headers or ()
    for k, v in pairs:
        v = v.decode("latin-1") if isinstance(v, bytes) else str(v)
        k = k.decode("latin-1") if isinstance(k, bytes) else str(k)
        out[k.lower()] = hashlib.sha1(v.encode()).hexdigest()[:8]
    return dict(sorted(out.items()))


IN_PROCESS = ("ASGITransport", "WSGITransport", "_TestClientTransport")


def _httpx_after(r, self, request, **k):
    inside = type(getattr(self, "_transport", None)).__name__ in IN_PROCESS
    inside = inside or any(c.__name__ == "TestClient" for c in type(self).__mro__)
    u = request.url
    if inside:
        _response(request.method, u.raw_path.decode(), r.status_code, r.headers, getattr(r, "_content", b"<stream>"),
                  credentials=_creds(request.headers.raw))
    else:
        emit("http", f"{request.method} {u.host}{u.path}", query=str(u.query), status=r.status_code,
             body=getattr(request, "_content", b"<stream>"), headers=_sent(request.headers.raw))


def _httpx_failed(exc, self, request, **k):
    inside = type(getattr(self, "_transport", None)).__name__ in IN_PROCESS
    inside = inside or any(c.__name__ == "TestClient" for c in type(self).__mro__)
    u = request.url
    if inside:
        emit("response", f"{request.method} {u.raw_path.decode()}", status=_raised(exc), body=str(exc))
    else:
        emit("http", f"{request.method} {u.host}{u.path}", query=str(u.query), status=_raised(exc),
             body=getattr(request, "_content", b"<stream>"), headers=_sent(request.headers.raw))


def p_httpx(m):
    _wrap(m.Client, "send", after=_httpx_after, failed=_httpx_failed)
    _wrap_async(m.AsyncClient, "send", _httpx_after, _httpx_failed)


def p_requests(m):
    from urllib.parse import urlsplit

    def after(r, self, request, **k):
        u = urlsplit(request.url)
        emit("http", f"{request.method} {u.hostname}{u.path}", query=u.query, status=r.status_code, body=request.body,
             headers=_sent(request.headers))

    def failed(exc, self, request, **k):
        u = urlsplit(request.url)
        emit("http", f"{request.method} {u.hostname}{u.path}", query=u.query, status=_raised(exc), body=request.body,
             headers=_sent(request.headers))

    _wrap(m.Session, "send", after=after, failed=failed)


def p_http_client(m):
    """http.client, and urllib.request on top of it. urllib3 (under requests) overrides `request`, so
    its calls leave nothing to report here and are recorded once, by the requests probe."""
    from urllib.parse import urlsplit

    def emit_call(self, status):
        method, url, body, headers = self.__dict__.pop("_pentimenti_call")
        u = urlsplit(url)
        emit("http", f"{method} {self.host}{u.path or '/'}", query=u.query, status=status, body=body,
             headers=_sent(headers or {}))

    def before(self, method, url, body=None, headers=None, **k):
        self._pentimenti_call = (method, url, body, headers)

    def failed(exc, self, *a, **k):
        if "_pentimenti_call" in self.__dict__:
            emit_call(self, _raised(exc))

    def after(r, self, *a, **k):
        if "_pentimenti_call" in self.__dict__:
            emit_call(self, r.status)

    _wrap(m.HTTPConnection, "request", before=before, failed=failed)
    _wrap(m.HTTPConnection, "getresponse", after=after, failed=failed)


def p_aiohttp(m):
    from urllib.parse import urlencode, urlsplit
    _items = lambda h: h.items() if hasattr(h, "items") else h

    def call(self, method, url, k, status):
        u = urlsplit(str(self._build_url(url)))
        given = k.get("headers") or {}
        headers = list(_items(self.headers)) + list(_items(given))
        if k.get("auth"):
            headers.append(("authorization", str(k["auth"])))
        params = k.get("params")
        query = "&".join(filter(None, [u.query, params if isinstance(params, str) else urlencode(params or {}, doseq=True)]))
        body = k.get("json") if k.get("json") is not None else k.get("data")
        emit("http", f"{method.upper()} {u.hostname}{u.path or '/'}", query=query, status=status, body=body,
             headers=_sent(headers))

    _wrap_async(m.ClientSession, "_request", lambda r, self, method, url, **k: call(self, method, url, k, r.status),
                lambda exc, self, method, url, **k: call(self, method, url, k, _raised(exc)))


def p_pycurl(m):
    """pycurl.Curl is written in C: a subclass that remembers the options set takes its place."""
    from urllib.parse import urlsplit
    KEPT = ("URL", "HTTPHEADER", "CUSTOMREQUEST", "POSTFIELDS", "COPYPOSTFIELDS", "POST", "UPLOAD", "NOBODY", "READDATA", "USERPWD",
            "XOAUTH2_BEARER", "USERAGENT", "COOKIE")
    names = {getattr(m, n): n for n in KEPT if hasattr(m, n)}
    text = lambda v: v.decode("latin-1") if isinstance(v, bytes) else str(v)

    class Curl(m.Curl):
        def setopt(self, option, value):
            super().setopt(option, value)
            if option in names:
                self.__dict__.setdefault("_pentimenti_set", {})[names[option]] = value

        def unsetopt(self, option):
            super().unsetopt(option)
            self.__dict__.get("_pentimenti_set", {}).pop(names.get(option), None)

        def reset(self):
            super().reset()
            self.__dict__.pop("_pentimenti_set", None)

        def perform(self, *a):
            try:
                call = self._pentimenti_read()
            except Exception:
                call = None
            try:
                out = super().perform(*a)
            except Exception as exc:
                if call:
                    emit(*call[:2], status=_raised(exc), **call[2])
                raise
            if call:
                emit(*call[:2], status=self.getinfo(m.RESPONSE_CODE), **call[2])
            return out

        def _pentimenti_read(self):
            o = self.__dict__.get("_pentimenti_set", {})
            u = urlsplit(text(o["URL"]))
            fields = o.get("POSTFIELDS", o.get("COPYPOSTFIELDS"))
            source = o.get("READDATA")
            if fields is not None:
                body = fields
            elif o.get("UPLOAD") and hasattr(source, "getvalue"):
                body = source.getvalue()[source.tell():]
            else:
                body = "<stream>" if o.get("UPLOAD") else None
            method = text(o.get("CUSTOMREQUEST") or ("POST" if fields is not None or o.get("POST") else "PUT" if o.get("UPLOAD")
                                                     else "HEAD" if o.get("NOBODY") else "GET"))
            headers = [text(h).partition(":")[::2] for h in o.get("HTTPHEADER") or ()]
            headers += [(name, text(o[k])) for k, name in (("USERPWD", "authorization"), ("XOAUTH2_BEARER", "authorization"),
                                                          ("USERAGENT", "user-agent"), ("COOKIE", "cookie")) if o.get(k)]
            return "http", f"{method} {u.hostname}{u.path or '/'}", {"query": u.query, "body": body, "headers": _sent(headers)}

    m.Curl = Curl


def _smtp_email(frm, to, msg):
    """What smtplib sends, read as an email: recipients, subject, text, HTML and attachments."""
    text = msg.decode("utf8", "replace") if isinstance(msg, bytes) else str(msg)
    out = {"subject": None, "to": [to] if isinstance(to, str) else list(to), "sender": frm, "body": text}
    head = text.split("\n", 1)[0]
    if ":" not in head or " " in head.split(":", 1)[0]:
        return out                      # no headers: the text is the body
    try:
        import email
        from email import policy
        m = email.message_from_string(text, policy=policy.default)
        out["subject"] = str(m["Subject"]) if m["Subject"] is not None else None
        plain = m.get_body(("plain",)) if m.is_multipart() else m
        out["body"] = plain.get_content() if plain is not None else ""
        html = m.get_body(("html",)) if m.is_multipart() else None
        if html is not None:
            out["html"] = html.get_content()
        files = list(m.iter_attachments()) if m.is_multipart() else []
        if files:
            out["attachments"] = _attachments(files)
    except Exception:
        pass
    return out


def p_smtplib(m):
    _wrap(m.SMTP, "sendmail", before=lambda self, frm, to, msg, *a, **k: emit(
        "email", "email", **_smtp_email(frm, to, msg)))


class _Tee:
    """The body of a streamed response, noted in its effect as the test reads it. Nothing is read ahead: a stream
    of events never ends, and what the app does while it streams must happen when the test asks for it."""
    limit = 1 << 20

    def __init__(self, body, effect):
        self._body, self._next, self._effect, self._seen = body, iter(body).__next__, effect, bytearray()

    def __getattr__(self, name):
        return getattr(self._body, name)

    def __iter__(self):
        return self

    def _note(self):
        try:
            self._effect["body"] = _plain(bytes(self._seen))
        except Exception:
            pass

    def __next__(self):
        try:
            chunk = self._next()
        except StopIteration:
            self._note()
            raise
        if len(self._seen) < self.limit:
            try:
                self._seen += chunk.encode() if isinstance(chunk, str) else chunk
                if len(self._seen) <= MAX_TEXT:
                    self._note()
            except Exception:
                pass
        return chunk

    def close(self):
        if self._seen:
            self._note()
        close = getattr(self._body, "close", None)
        if close:
            close()


def p_werkzeug(m):
    def after(r, self, *a, **k):
        q = r.request
        endless = not r.is_sequence and "content-length" not in r.headers and q.method != "HEAD" \
            and r.status_code >= 200 and r.status_code not in (204, 304)
        effect = _response(q.method, q.path, r.status_code, r.headers, "<stream not read by the test>" if endless
                           else r.get_data(), credentials=_creds(q.headers))
        if endless and effect is not None:
            r.response = _Tee(r.response, effect)

    def failed(exc, self, *a, **k):
        from urllib.parse import urlsplit
        first = a[0] if a else k.get("path", "/")
        path = urlsplit(first).path if isinstance(first, str) else getattr(first, "path", "?")
        method = k.get("method") or getattr(first, "method", None) or "GET"
        emit("response", f"{method} {path}", status=_raised(exc), body=str(exc))

    _wrap(m.Client, "open", after=after, failed=failed)


def p_starlette_ws(m):
    """What the app sends back over a WebSocket opened with Starlette's TestClient: handshake, messages, close."""
    def after(msg, self, *a, **k):
        kind = msg.get("type")
        where = "WS " + str(self.scope.get("path", ""))
        if kind == "websocket.accept":
            emit("response", where, status="accepted")
        elif kind == "websocket.close":
            emit("response", where, status=f"closed {msg.get('code', 1000)}", body=msg.get("reason") or "")
        elif kind == "websocket.http.response.start":
            emit("response", where, status=msg.get("status"))
        elif kind == "websocket.send":
            emit("response", where, body=msg.get("text") if msg.get("text") is not None else msg.get("bytes"))

    _wrap(m.WebSocketTestSession, "receive", after=after)


def p_mock(m):
    # A mock given to patch() unnamed is named by what it stands in for, as one patch() makes itself is
    patched = {}

    def name(mock):
        own, root = mock._extract_mock_name(), mock
        while root._mock_new_parent is not None:
            root = root._mock_new_parent
        stands_for = patched.get(id(root))
        if stands_for and stands_for[0] is root and (own == "mock" or own.startswith("mock.")):
            return stands_for[1] + own[len("mock"):]
        return own

    def before(self, /, *a, **k):
        named = {(n + "=" if n in ("args", "kind", "ident") else n): repr(v) for n, v in sorted(k.items())}
        emit("mock", name(self), args=[repr(x) for x in a], **named)

    def entered(r, self, *a, **k):
        new = self.new
        if isinstance(new, m.NonCallableMock) and new._mock_name is None and new._mock_new_parent is None:
            try:
                target = self.getter()
                owner = getattr(target, "__name__", None) or type(target).__name__
            except Exception:
                return
            patched[id(new)] = (new, f"{owner}.{self.attribute}")

    def left(self, *a, **k):
        if patched.get(id(self.new), (None,))[0] is self.new:
            del patched[id(self.new)]

    _wrap(m.CallableMixin, "_mock_call", before=before)
    _wrap(m._patch, "__enter__", after=entered)
    _wrap(m._patch, "__exit__", before=left)


def p_unittest(m):
    orig = m.TestCase.run

    def run(self, result=None):
        if self.id() in skipped():
            return result
        method = getattr(self, getattr(self, "_testMethodName", ""), None)
        if not begin(self.id(), getattr(method, "_pentimenti_expect", None)):
            return orig(self, result)
        # Listen to the result rather than read its lists: Django's parallel runner hands workers a
        # result whose lists are empty stand-ins.
        failed, patched = [], []

        def text(err, test):
            try:
                return result._exc_info_to_string(err, test)
            except Exception:
                import traceback
                return "".join(traceback.format_exception(*err)) if isinstance(err, tuple) else str(err)

        def listen(name, pick):
            add = getattr(result, name, None)
            if add is None:
                return

            def hook(*a, **k):
                try:
                    err, test = pick(*a)
                    if err is not None:
                        failed.append(text(err, test))
                except Exception:
                    pass
                return add(*a, **k)

            try:
                own = getattr(result, "__dict__", {})
                patched.append((name, name in own, own.get(name)))
                setattr(result, name, hook)
            except Exception:
                pass

        if result is not None:
            listen("addFailure", lambda test, err: (err, test))
            listen("addError", lambda test, err: (err, test))
            listen("addSubTest", lambda test, sub, err: (err, sub))
        try:
            return orig(self, result)
        finally:
            for name, had, before in patched:
                try:
                    setattr(result, name, before) if had else delattr(result, name)
                except Exception:
                    pass
            end(not failed, failed[-1] if failed else "")

    m.TestCase.run = run


PROBES = {
    "django.db.backends.utils": p_django_db,
    "django.db.backends.base.base": p_django_transactions,
    "django.db.models.fields": p_django_durations,
    "django.test.testcases": p_django_testcase,
    "django.test.client": p_django_client,
    "django.core.mail.message": p_django_mail,
    "sqlalchemy": p_sqlalchemy,
    "httpx._client": p_httpx,
    "httpx2._client": p_httpx,
    "requests.sessions": p_requests,
    "smtplib": p_smtplib,
    "http.client": p_http_client,
    "aiohttp.client": p_aiohttp,
    "pycurl": p_pycurl,
    "werkzeug.test": p_werkzeug,
    "unittest.mock": p_mock,
    "starlette.testclient": p_starlette_ws,
    "unittest.case": p_unittest,
    "psycopg": p_psycopg,
    "psycopg2": p_psycopg2,
    "asyncpg.connection": p_asyncpg,
    "sqlite3": p_sqlite3,
}


class _Hook:
    """Applies a probe right after its module is first imported."""

    def __init__(self):
        self.active = set()

    def find_spec(self, name, path=None, target=None):
        if name not in PROBES or name in self.active:
            return None
        self.active.add(name)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            self.active.discard(name)
        if spec is None or spec.loader is None or not hasattr(spec.loader, "exec_module"):
            return spec
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            probe(name, module)

        try:
            spec.loader.exec_module = exec_module
        except AttributeError:  # built-in or frozen loaders are read-only
            pass
        return spec


_done = set()


def probe(name, module):
    if name in _done:
        return
    _done.add(name)
    try:
        PROBES[name](module)
    except Exception as e:
        sys.stderr.write(f"pentimenti: probe {name} disabled: {e!r}\n")


SKIP = ("__pycache__", ".pytest_cache", ".pyc", "/dev/", "/proc/", ".coverage")


_SECRET = ("token", "secret", "passw", "key", "auth", "cred", "cookie", "session")


def _env(env):
    """The variables the code sets for a process: those it inherits unchanged are not its doing.
    Values that look like secrets become fingerprints."""
    import hashlib
    out = {}
    for k, v in env.items():
        k, v = os.fsdecode(k), os.fsdecode(v) if isinstance(v, bytes) else str(v)
        if os.environ.get(k) == v:
            continue
        secret = any(w in k.lower() for w in _SECRET)
        out[k] = "sha1:" + hashlib.sha1(v.encode(errors="surrogateescape")).hexdigest()[:8] if secret else v
    return out


def _audit(event, args):
    if _current is None:
        return
    if event == "open":
        path, mode, flags = args
        if not isinstance(path, (str, bytes)):
            return
        if not (isinstance(mode, str) and set(mode) & set("wax+")) and not (
                mode is None and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):
            return
        path = os.fsdecode(path)
        if path.startswith(OUT) or any(s in path for s in SKIP):
            return
        emit("file", "write " + path.replace(CWD, "."))
    elif event in ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "shutil.rmtree"):
        if event in ("os.remove", "os.rmdir") and len(args) > 1 and args[-1] is not None:
            return      # relative to a folder descriptor: a step of shutil.rmtree, which is recorded whole
        path = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else "?"
        if not any(s in path for s in SKIP):
            emit("file", f"{event.split('.')[1]} {path.replace(CWD, '.')}")
    elif event == "subprocess.Popen":
        argv = args[1] if isinstance(args[1], (list, tuple)) else [args[1]]
        env = args[3] if len(args) > 3 and isinstance(args[3], dict) else None
        emit("process", os.path.basename(os.fsdecode(args[0])) if isinstance(args[0], (str, bytes)) else str(args[0]),
             argv=[os.fsdecode(x) if isinstance(x, bytes) else str(x) for x in argv],
             **({"env": _env(env)} if env is not None else {}))
    elif event == "os.system":
        cmd = args[0]
        # os.system(cmd) runs /bin/sh -c cmd: recorded as such, it compares with subprocess(cmd, shell=True)
        emit("process", "sh", argv=["/bin/sh", "-c", os.fsdecode(cmd) if isinstance(cmd, bytes) else str(cmd)])


def install():
    import importlib.util  # noqa: F401

    # ORMs reload objects once they are collected, so a collection at a random moment
    # changes which queries run. Collect between scenarios instead.
    gc.disable()
    _pin_randomness()
    _seed("startup")
    # time_machine is also a pytest plugin, and pytest wants to import it first.
    # A pytest-xdist worker starts as execnet's bootstrap, which reads its program from stdin.
    argv = sys.orig_argv
    worker = "-c" in argv and any("sys.stdin" in a for a in argv[argv.index("-c") + 1:argv.index("-c") + 2])
    if not worker and not any("pytest" in a or "py.test" in a for a in sys.orig_argv[:6]):
        start_clock()
    _watch_lines()
    _map_code()
    _env_print()
    sys.meta_path.insert(0, _Hook())
    for name in list(PROBES):
        if name in sys.modules:
            probe(name, sys.modules[name])
    sys.addaudithook(_audit)
