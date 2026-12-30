"""Records the observable effects of each test. Injected into the project's own process.

Standard library only, apart from the optional `time_machine`. It must never break the
program it observes, so every probe swallows its own errors.
"""
import atexit, contextvars, gc, importlib, json, os, random, re, sys, threading, time, uuid, zlib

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
_tick = time.perf_counter       # kept from here on: a test may put a clock of its own in its place
_real = time.time() - _tick()   # the machine's own time, which files keep whatever the clock is set to
_count = 0
_order = {}


_in_class = {}


def _is_worker():
    """Whether this process runs its share of the tests next to others."""
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return True
    try:
        import multiprocessing
        return multiprocessing.parent_process() is not None
    except Exception:
        return False


def _place(name):
    """Which instant the scenario starts at, the same in every run. Its place in the whole collection when the
    runner gives it (pytest, in every worker of a parallel run too). In a worker of another parallel runner
    (Django's), which hands out whole test classes in no fixed order: a place that depends on the class, then
    the test's place in it. Otherwise its place in this process."""
    if name in _order:
        return _order[name] + 1
    if not _is_worker():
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
    """Append one effect to the running scenario, and return its fields as recorded. One from another thread than the
    test's says which, since the order of what several threads do is a matter of chance."""
    if _current is None or getattr(_busy, "on", False):
        return
    _busy.on = True
    try:
        fields, here = {k: _plain(v) for k, v in fields.items()}, threading.get_ident()
        _current["effects"].append([kind, str(ident), fields] + ([here] if here != _current["thread"] else []))
        return fields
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
    if t.count("\ufffd") <= len(t) // 100 and (len(t) < 1000 or t.count("\0") <= len(t) // 10):
        return t
    import hashlib
    return f"<{len(b)} bytes of binary data, sha1 {hashlib.sha1(b).hexdigest()[:8]}>"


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


_entropy = os.urandom       # the system's, before it is pinned


def p_tempfile(m):
    """With the same seed tempfile draws the names of the run before. Where that run left its files, each new run takes
    one attempt more, and after TMP_MAX of them, 20 in recent Pythons, the app gets no name at all. The first name of
    each call stays pinned; when it is taken, the next ones are random for real."""
    orig = m._get_candidate_names

    def names(first):
        yield first
        while True:
            yield "".join(m._RandomNameSequence.characters[b % 37] for b in _entropy(8))

    def _get_candidate_names():
        got = orig()
        return names(next(got)) if type(got) is m._RandomNameSequence else got

    m._get_candidate_names = _get_candidate_names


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
        except Exception as e:
            _no_clock(e)
            return
        _set_clock(0)


def _no_clock(e):
    v = "%d.%d" % sys.version_info[:2]
    why = (f"the project's environment has no time-machine, and the one that came with pentimenti is not made for its Python {v}. "
           f"Install it there, or run pentimenti with that Python: uvx --python {v} pentimenti" if isinstance(e, ImportError)
           else f"time-machine does not load ({e!r})")
    with open(os.path.join(OUT, f"{os.getpid()}.noclock"), "w", encoding="utf8") as f:
        f.write(why)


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
    _current = {"scenario": name, "effects": [], "ok": True, "error": "", "at": time.time(), "real": round(_real + _tick(), 2), "took": _tick(),
                "thread": threading.get_ident()}
    if expect:
        _current["expect"] = expect
    return True


def end(ok=True, error=""):
    global _current, _after
    cur, _current = _current, None
    _map_restart()
    if cur is None:
        return
    cur.pop("files", None)
    cur.pop("thread")
    for settle in cur.pop("late", ()):
        try:
            settle()
        except Exception:
            pass
    cur["took"] = round(_tick() - cur["took"], 2)
    _seed("after " + cur["scenario"])       # what runs next, outside a test, must not depend on how many numbers this one drew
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
def _unseen(f):
    """A warning is attributed to the code that called the function that warns, and projects filter warnings by module.
    A frame that Python takes for one of its import system is skipped when it looks for that code."""
    try:
        f.__code__ = f.__code__.replace(co_filename="<frozen importlib._bootstrap_external>")
    except Exception:
        pass
    return f


def _wrap(owner, name, before=None, after=None, failed=None):
    orig = getattr(owner, name)

    @_unseen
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


ROWS = 200      # rows of one executemany recorded in full


def _flat(p):
    return [f"{k}={_value(v)}" for k, v in p.items()] if isinstance(p, dict) else [_value(x) for x in p]


def _passing(rows, effect):
    """The rows of a generator, noted as the driver takes them. To read them beforehand would leave none to write."""
    import hashlib
    n, seen, rest = 0, [], hashlib.sha1(b"[")
    try:
        for row in rows:
            n += 1
            try:
                if n <= ROWS:
                    seen += _flat(row)
                else:
                    rest.update((", " * (n > ROWS + 1) + repr(_flat(row))).encode("utf8", "replace"))
            except Exception:
                seen.append(repr(row))
            yield row
    finally:
        try:
            rest.update(b"]")
            effect["params"] = _plain([f"{n} rows", *seen, *(["sha1:" + rest.hexdigest()[:8]] if n > ROWS else [])] if n else [])
        except Exception:
            pass


def _given(a, k):
    """The arguments with the statement first, when it was given by the name its driver has for it."""
    if not a:
        for name in ("query", "command", "operation"):
            if name in k:
                return (k[name],), {n: v for n, v in k.items() if n != name}
    return a, k


_PARAMS = ("params", "param_list", "params_seq", "seq_params", "vars", "vars_list", "args")


def _sql_call(sql, a, k, many):
    """Record a statement given its arguments, and return them as they are to be handed on."""
    name = 0 if a else next((n for n in _PARAMS if n in k), None)
    params = a[0] if a else k.get(name)
    if not many or name is None or hasattr(params, "__len__") or not hasattr(params, "__iter__"):
        return a, k, _sql(sql, params, many)
    effect = _sql(sql, (), many)
    if effect is None:
        return a, k, None
    rows = _passing(params, effect)
    return ((rows, *a[1:]), k, effect) if a else (a, {**k, name: rows}, effect)


def _sql(sql, params, many=False):
    import hashlib
    flat = _flat
    try:
        params = params or []
        if many and isinstance(params, (list, tuple)) and params and isinstance(params[0], (list, tuple, dict)):
            p = [f"{len(params)} rows"] + [x for row in params[:ROWS] for x in flat(row)]
            if len(params) > ROWS:      # the rest as a fingerprint
                p.append("sha1:" + hashlib.sha1(repr([flat(row) for row in params[ROWS:]]).encode("utf8", "replace")).hexdigest()[:8])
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
    if effect is not None and not _no_write.match(str(sql)) and not (
            re.match(r"\s*WITH\b", str(sql), re.I) and not re.search(r"\b(?:INSERT|UPDATE|DELETE|MERGE)\b", str(sql), re.I)):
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


def _django_ids(self, sql):
    db = self.db
    if db.vendor == "postgresql":
        _pin_sequences(db.connection, db.settings_dict.get("NAME") or db.alias)
    elif db.vendor == "mysql":
        _never_back()
    elif db.vendor == "sqlite" and str(sql).lstrip()[:6].upper() == "INSERT":
        # TestCase undoes what a test wrote, and the ids go back with it. TransactionTestCase empties the tables,
        # and Django's keys (AUTOINCREMENT) go on from where they were.
        if not any(getattr(block, "_from_testcase", True) for block in getattr(db, "atomic_blocks", ())):
            _never_back()


def _never_back():
    """Says that the rows this scenario inserts move the automatic ids of the scenarios after it, and that the ids cannot
    be pinned: MySQL sets them with ALTER TABLE only, which commits the transaction the test is in."""
    if _current is not None:
        _current["ids_grow"] = True


def p_django_db(m):
    for name, many in (("execute", False), ("executemany", True)):
        orig = getattr(m.CursorWrapper, name)

        def wrapper(self, sql, *a, _orig=orig, _many=many, **k):
            try:
                _django_ids(self, sql)
                a, k, effect = _sql_call(sql, a, k, _many)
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
        elif conn.dialect.name in ("mysql", "mariadb"):
            _never_back()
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


def _setup():
    """Whether SQLAlchemy itself is asking: what the app runs through it is recorded before it gets to the driver, so what
    it hands to a driver by its own is about a new connection (`SELECT VERSION()`, `SET NAMES`)."""
    return "/sqlalchemy/" in sys._getframe(2).f_code.co_filename.replace(os.sep, "/")


def _text(sql, conn=None):
    if isinstance(sql, (bytes, bytearray)):
        return bytes(sql).decode("utf8", "replace")
    return sql if isinstance(sql, str) else sql.as_string(conn) if hasattr(sql, "as_string") else repr(sql)


def _raw_sync(owner, name, many, pin=None):
    """Record a driver's own execute, unless an ORM that is recorded already called it."""
    orig = getattr(owner, name)

    @_unseen
    def wrapper(self, *a, **k):
        a, k = _given(a, k)
        if a and _raw() and not getattr(_busy, "on", False) and not _setup():
            try:
                if pin:
                    pin(self)
                text = _text(a[0], self)
                rest, k, effect = _sql_call(text, a[1:], k, many)
                a = (a[0], *rest)
                _track(self.connection, effect, text)
            except Exception:
                pass
        return orig(self, *a, **k)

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

            async def wrapper(self, *a, _orig=orig, _many=name == "executemany", **k):
                a, k = _given(a, k)
                if a and _raw() and not getattr(_busy, "on", False):
                    try:
                        conn = self.connection
                        await _pin_sequences_async(lambda s: conn.execute(s), conn.info.dbname)
                        text = _text(a[0], conn)
                        rest, k, effect = _sql_call(text, a[1:], k, _many)
                        a = (a[0], *rest)
                        _track(conn, effect, text)
                    except Exception:
                        pass
                return await _orig(self, *a, **k)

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


def p_psycopg2_extras(m):
    """The cursors that return rows as dictionaries or named tuples: `cursor_factory` asks for them by class."""
    for cls in (m.DictCursor, m.RealDictCursor, m.NamedTupleCursor):
        _raw_sync(cls, "execute", False, lambda cur: _pin_sequences(cur.connection, cur.connection.info.dbname))
        _raw_sync(cls, "executemany", True, lambda cur: _pin_sequences(cur.connection, cur.connection.info.dbname))


# ------------------------------------------------------------ MySQL and MariaDB
# These drivers are written in Python, and their executemany calls execute: that is one statement.
_inside = contextvars.ContextVar("pentimenti_inside", default=0)
_begun = set()          # connections whose transaction was opened by begin()
_ddl = re.compile(r"\s*(?:CREATE|ALTER|DROP|TRUNCATE|RENAME)\b(?!\s+TEMPORARY\b)", re.I)


def _is_async(f):
    return bool(getattr(getattr(f, "__code__", None), "co_flags", 0) & 0x80)


def _my_conn(cur):
    conn = getattr(cur, "connection", None) or cur._connection
    return getattr(conn.commit, "__self__", conn)       # mysql.connector gives its cursors a weak reference


def _my_open(conn):
    """Whether there is a transaction to undo: with autocommit on, a rollback undoes nothing."""
    status = getattr(conn, "server_status", None)
    if isinstance(status, int):
        return bool(status & 1)
    for name in ("get_transaction_status", "in_transaction"):
        x = getattr(conn, name, None)
        if x is not None:
            return bool(x() if callable(x) else x)
    return id(conn) in _begun or not conn.get_autocommit()


def _my_note(cur, a, k, many):
    try:
        text = _text(a[0])
        rest, k, effect = _sql_call(text, a[1:], k, many)
        conn = _my_conn(cur)
        if _ddl.match(text):
            _committed(conn)        # MySQL commits before it
        _never_back()
        _track(conn, effect, text)
        return (a[0], *rest), k
    except Exception:
        return a, k


def _my_cursor(cls):
    for name in ("execute", "executemany"):
        if name not in vars(cls):
            continue
        orig = getattr(cls, name)
        ours = lambda self, a: a and _raw() and _inside.get() != id(self) and not getattr(_busy, "on", False)

        if _is_async(orig):
            async def wrapper(self, *a, _orig=orig, _many=name == "executemany", **k):
                a, k = _given(a, k)
                if _setup() or not ours(self, a):
                    return await _orig(self, *a, **k)
                a, k = _my_note(self, a, k, _many)
                was = _inside.set(id(self))
                try:
                    return await _orig(self, *a, **k)
                finally:
                    _inside.reset(was)
        else:
            @_unseen
            def wrapper(self, *a, _orig=orig, _many=name == "executemany", **k):
                a, k = _given(a, k)
                if _setup() or not ours(self, a):
                    return _orig(self, *a, **k)
                a, k = _my_note(self, a, k, _many)
                was = _inside.set(id(self))
                try:
                    return _orig(self, *a, **k)
                finally:
                    _inside.reset(was)

        wrapper.__name__, wrapper.__wrapped__ = name, orig
        setattr(cls, name, wrapper)


def _my_connection(cls):
    def begin(self, *a, **k):
        _committed(self)
        _begun.add(id(self))

    def commit(r, self, *a, **k):
        _committed(self)
        _begun.discard(id(self))

    def before(self, *a, **k):
        self.__dict__["_pentimenti_open"] = _my_open(self)

    def rollback(r, self, *a, **k):
        _begun.discard(id(self))
        if self.__dict__.pop("_pentimenti_open", False):
            _rolled_back(self)

    begins = "begin" if hasattr(cls, "begin") else "start_transaction"
    if _is_async(cls.commit):
        _wrap_async(cls, begins, lambda r, self, *a, **k: begin(self))
        _wrap_async(cls, "commit", commit)
        orig = cls.rollback

        async def wrapper(self):
            try:
                was = _my_open(self)
            except Exception:
                was = False
            r = await orig(self)
            if was:
                _rolled_back(self)
            return r

        wrapper.__name__, wrapper.__wrapped__ = "rollback", orig
        cls.rollback = wrapper
    else:
        _wrap(cls, begins, before=begin)
        _wrap(cls, "commit", after=commit)
        _wrap(cls, "rollback", before=before, after=rollback)


def p_mysql_cursors(m):
    """pymysql, mysqlclient (MySQLdb), aiomysql."""
    _my_cursor(getattr(m, "BaseCursor", None) or m.Cursor)


def p_mysql_connections(m):
    _my_connection(m.Connection)


def p_mysql_connector(m):
    for name in ("MySQLCursor", "MySQLCursorPrepared", "CMySQLCursor", "CMySQLCursorPrepared"):
        if name in vars(m) and vars(m)[name].__module__ == m.__name__:
            _my_cursor(vars(m)[name])
    for name in ("MySQLConnection", "CMySQLConnection"):
        if name in vars(m) and vars(m)[name].__module__ == m.__name__:
            _my_connection(vars(m)[name])


def p_asyncpg(m):
    C = m.Connection
    for name, many in (("execute", False), ("executemany", True), ("fetch", False), ("fetchrow", False), ("fetchval", False)):
        if not hasattr(C, name):
            continue
        orig = getattr(C, name)

        async def wrapper(self, *a, _orig=orig, _many=many, **k):
            a, k = _given(a, k)
            if a and _raw() and not getattr(_busy, "on", False):
                try:
                    db = self._params.database if hasattr(self, "_params") else "asyncpg"
                    await _pin_sequences_async(lambda s: _execute(self, s), db)
                    if _many:
                        rest, k, effect = _sql_call(a[0], a[1:], k, True)
                        a = (a[0], *rest)
                    else:
                        effect = _sql(a[0], list(a[1:]))
                    _track(self, effect, a[0])
                except Exception:
                    pass
            return await _orig(self, *a, **k)

        wrapper.__name__, wrapper.__wrapped__ = name, orig
        setattr(C, name, wrapper)
    _execute = C.execute.__wrapped__


def p_sqlite3(m):
    class Cursor(m.Cursor):
        pass

    _raw_sync(Cursor, "execute", False)
    _raw_sync(Cursor, "executemany", True)

    def executescript(self, script, /):
        try:
            if _raw():
                _committed(self.connection)     # sqlite3 commits before it runs a script
                text = ""
                for piece in script.split(";")[:1000]:
                    text += piece + ";"
                    if m.complete_statement(text) and text.strip(" \n\t;"):
                        _track(self.connection, _sql(text.strip().rstrip(";"), ()), text)
                        text = ""
        except Exception:
            pass
        return m.Cursor.executescript(self, script)

    Cursor.executescript = executescript

    class Connection(m.Connection):
        def cursor(self, factory=None, *a, **k):
            return super().cursor(factory or Cursor, *a, **k)

        # As sqlite3 does in C, where the cursor() above is not looked up.
        @_unseen
        def execute(self, *a):
            return self.cursor().execute(*a)

        @_unseen
        def executemany(self, *a):
            return self.cursor().executemany(*a)

        def executescript(self, *a):
            return self.cursor().executescript(*a)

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
# Headers that say nothing of their own: recorded apart, derived from the body or its size, or a measure of time.
DULL_HEADERS = {"content-type", "location", "set-cookie", "content-length", "transfer-encoding", "connection", "date", "server",
                "etag", "last-modified", "age", "vary", "content-encoding", "server-timing", "x-runtime", "x-process-time", "x-response-time"}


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
    picked = {k: ", ".join(v for n, v in pairs if n == k) for k in h if k not in DULL_HEADERS}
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


def _ours(frame):
    """Whether a call comes from the project's own code: not a library's, nor the tests'."""
    f = frame.f_code.co_filename
    root = os.path.normpath(os.environ.get("PENTIMENTI_ROOT", CWD)) + os.sep
    if not f.startswith(root) or "site-packages" in f:
        return False
    parts = f[len(root):].split(os.sep)
    return not (parts[-1].startswith(("test_", "conftest")) or parts[-1].endswith("_test.py") or {"tests", "test"} & set(parts))


def _address(a):
    if isinstance(a, (bytes, bytearray)):
        a = os.fsdecode(bytes(a))
    if isinstance(a, str):
        return a.replace(CWD, ".")
    # the port of a server on this machine is often picked by the system
    return str(a[0]) if a[0] in ("127.0.0.1", "::1", "localhost") else f"{a[0]}:{a[1]}"


class _Sent:
    """What the app's own code sends on one connection during one scenario: a single effect, however it is cut."""
    limit = 1 << 20

    def __init__(self, scenario, address):
        self.scenario, self.data = scenario, bytearray()
        self.effect = emit("socket", f"connect {_address(address)}")
        scenario.setdefault("late", []).append(self.settle)

    def add(self, data):
        if len(self.data) < self.limit:
            self.data += bytes(data)

    def settle(self):
        if self.data and self.effect is not None:
            self.effect["sent"] = _plain(bytes(self.data))


def p_socket(m):
    """Sockets the app opens itself. Those of an HTTP client, a database driver or a mail library belong to calls
    recorded on their own, so only a call made from the project's code counts."""
    import weakref
    open_ = weakref.WeakKeyDictionary()

    def note(sock, address, data=None):
        """The record of a connection in the running scenario, started if need be."""
        if _current is None or getattr(_busy, "on", False):
            return
        got = open_.get(sock)
        if got is None or got.scenario is not _current:
            if address is None:
                address = got and got.address
            if address is None:
                return
            got = open_[sock] = _Sent(_current, address)
            got.address = address
        if data is not None:
            got.add(data)

    def wrap(name, take):
        orig = getattr(m.socket, name)

        def wrapper(self, *a, **k):
            try:
                if _current is not None and _ours(sys._getframe(1)):
                    take(self, *a)
            except Exception:
                pass
            return orig(self, *a, **k)

        wrapper.__name__, wrapper.__wrapped__ = name, orig
        setattr(m.socket, name, wrapper)

    wrap("connect", lambda s, address: note(s, address))
    wrap("connect_ex", lambda s, address: note(s, address))
    wrap("sendall", lambda s, data, *flags: note(s, None, data))
    wrap("send", lambda s, data, *flags: note(s, None, data))
    wrap("sendto", lambda s, data, *rest: note(s, rest[-1], data))
    create = m.create_connection

    def create_connection(address, *a, **k):
        s = create(address, *a, **k)
        try:
            if _ours(sys._getframe(1)):
                note(s, address)
        except Exception:
            pass
        return s

    create_connection.__wrapped__ = create
    m.create_connection = create_connection


def p_asyncio_streams(m):
    """asyncio.open_connection, called by the app itself."""
    connect = m.open_connection
    write, writelines = m.StreamWriter.write, m.StreamWriter.writelines

    async def _open(address, a, k, ours):
        reader, writer = await connect(*a, **k)
        if ours and _current is not None:
            try:
                writer._pentimenti_to = address
                writer._pentimenti = _Sent(_current, address)
            except Exception:
                pass
        return reader, writer

    def open_connection(host=None, port=None, **k):
        ours = False
        try:
            ours = _current is not None and host is not None and _ours(sys._getframe(1))
        except Exception:
            pass
        return _open((host, port), (host, port), k, ours)

    def note(self, data):
        try:
            to = getattr(self, "_pentimenti_to", None)
            if to is not None and _current is not None:
                if self._pentimenti.scenario is not _current:
                    self._pentimenti = _Sent(_current, to)
                self._pentimenti.add(data)
        except Exception:
            pass

    def _write(self, data):
        note(self, data)
        return write(self, data)

    def _writelines(self, data):
        data = list(data)
        note(self, b"".join(data))
        return writelines(self, data)

    open_connection.__wrapped__ = connect
    m.open_connection = open_connection
    m.StreamWriter.write, m.StreamWriter.writelines = _write, _writelines
    a = sys.modules.get("asyncio")
    if a is not None and getattr(a, "open_connection", None) is connect:
        a.open_connection = open_connection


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

    _wrap_async(m.ClientSession, "_request", lambda r, self, method, str_or_url, **k: call(self, method, str_or_url, k, r.status),
                lambda exc, self, method, str_or_url, **k: call(self, method, str_or_url, k, _raised(exc)))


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
    out = {"subject": None, "to": [to] if isinstance(to, str) else list(to) if hasattr(to, "__len__") else [repr(to)], "sender": frm, "body": text}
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
    _wrap(m.SMTP, "sendmail", before=lambda self, from_addr, to_addrs, msg, *a, **k: emit(
        "email", "email", **_smtp_email(from_addr, to_addrs, msg)))


def p_django_sessions(m):
    """What a request leaves in the session: the cookie or the row that carries it is signed or random."""
    orig = m.SessionMiddleware.process_response

    def process_response(self, request, response):
        try:
            changed = request.session.modified
        except Exception:
            changed = False
        out = orig(self, request, response)
        if changed:
            try:
                emit("session", f"{request.method} {request.path}", data=dict(request.session._session))
            except Exception:
                pass
        return out

    process_response.__wrapped__ = orig
    m.SessionMiddleware.process_response = process_response


def p_flask_sessions(m):
    def before(self, app, session, response):
        if session.modified:
            from flask import request
            emit("session", f"{request.method} {request.path}", data=dict(session))

    _wrap(m.SecureCookieSessionInterface, "save_session", before=before)


def p_starlette_sessions(m):
    orig = m.SessionMiddleware.__call__

    async def __call__(self, scope, receive, send):
        try:
            await orig(self, scope, receive, send)
        finally:
            try:
                if scope.get("session"):
                    emit("session", f"{scope.get('method', 'WS')} {scope['path']}", data=dict(scope["session"]))
            except Exception:
                pass

    __call__.__wrapped__ = orig
    m.SessionMiddleware.__call__ = __call__


# ------------------------------------------------------------ queues, stores, cloud services, logs
_REDIS_READS = set("""GET MGET EXISTS TTL PTTL TYPE KEYS SCAN PING ECHO INFO TIME DBSIZE HELLO AUTH SELECT CLIENT CONFIG COMMAND
HGET HMGET HGETALL HEXISTS HKEYS HVALS HLEN HSCAN LRANGE LLEN LINDEX SMEMBERS SISMEMBER SMISMEMBER SCARD SSCAN SRANDMEMBER ZRANGE
ZREVRANGE ZRANGEBYSCORE ZREVRANGEBYSCORE ZSCORE ZMSCORE ZCARD ZCOUNT ZRANK ZREVRANK ZSCAN STRLEN GETRANGE GETBIT BITCOUNT OBJECT
MEMORY WATCH UNWATCH SUBSCRIBE UNSUBSCRIBE PSUBSCRIBE PUNSUBSCRIBE XRANGE XREAD XLEN XINFO XPENDING SCRIPT""".split())


def p_redis(m):
    def note(args):
        words = str(args[0]).upper().split() if args else [""]
        if words[0] not in _REDIS_READS:
            rest = [*words[1:], *args[1:]]
            text = lambda v: v.decode("utf8", "replace") if isinstance(v, bytes) else str(v)
            emit("redis", " ".join([words[0], *map(text, rest[:1])]), args=[v if isinstance(v, bytes) else str(v) for v in rest[1:]])

    _wrap(m.Redis, "execute_command", before=lambda self, *a, **k: note(a))
    _wrap(m.Pipeline, "execute", before=lambda self, *a, **k: [note(c[0]) for c in self.command_stack])


def p_celery(m):
    def before(self, args=None, kwargs=None, *a, **options):
        kept = {k: options[k] for k in ("countdown", "eta", "expires", "queue", "priority", "routing_key") if options.get(k) is not None}
        emit("task", self.name, args=[repr(x) for x in args or ()], kwargs={k: repr(v) for k, v in (kwargs or {}).items()}, **kept)

    _wrap(m.Task, "apply_async", before=before)


def p_celery_app(m):
    def before(self, name, args=None, kwargs=None, *a, **options):
        f = sys._getframe(2)
        if not f.f_code.co_filename.replace(os.sep, "/").endswith("celery/app/task.py"):       # apply_async is recorded already
            emit("task", str(name), args=[repr(x) for x in args or ()], kwargs={k: repr(v) for k, v in (kwargs or {}).items()})

    _wrap(m.Celery, "send_task", before=before)


def p_botocore(m):
    def body(v):
        import io
        return v.getvalue() if isinstance(v, io.BytesIO) else v

    def before(self, operation_name, api_params):
        emit("aws", f"{self.meta.service_model.service_name} {operation_name}", **{f"{k}": body(v) for k, v in dict(api_params).items()})

    _wrap(m.BaseClient, "_make_api_call", before=before)


def p_urllib3(m):
    """urllib3 used directly, or under a client library of its own. Under requests and botocore the call is recorded there."""
    orig = m.HTTPConnectionPool.urlopen

    def urlopen(self, method, url, body=None, headers=None, *a, **k):
        ours = False
        try:
            f = sys._getframe(1).f_code.co_filename.replace(os.sep, "/")
            ours = _current is not None and not f.endswith(("requests/adapters.py", "botocore/httpsession.py", "urllib3/connectionpool.py"))
        except Exception:
            pass
        if not ours:
            return orig(self, method, url, body, headers, *a, **k)

        def note(status):
            try:
                from urllib.parse import urlsplit
                u = urlsplit(url)
                emit("http", f"{method} {self.host}{u.path or '/'}", query=u.query, status=status, body=body, headers=_sent(headers or {}))
            except Exception:
                pass
        try:
            r = orig(self, method, url, body, headers, *a, **k)
        except Exception as exc:
            note(_raised(exc))
            raise
        note(r.status)
        return r

    urlopen.__wrapped__ = orig
    m.HTTPConnectionPool.urlopen = urlopen


def p_click(m):
    """A command line program run by Click's test runner, or Typer's: its output and exit code are its response.
    Typer's runner was a subclass of Click's, which records the call; since Typer has its own copy of Click it is not."""
    if any(c.__module__ == "click.testing" for c in m.CliRunner.__mro__[1:]):
        return

    def after(r, self, *a, **k):
        cli, args = [*a[:2], *(k[n] for n in ("cli", "app", "args") if n in k), None][:2]       # Typer calls it `app`
        words = args.split() if isinstance(args, str) else [str(x) for x in args or ()]
        if not hasattr(cli, "name") and hasattr(m, "_get_command"):
            cli = m._get_command(cli)       # a Typer app: the command made from it has the name
        emit("cli", " ".join([getattr(cli, "name", None) or "command", *words[:1]]), args=words[1:], exit=r.exit_code, output=r.output)

    _wrap(m.CliRunner, "invoke", after=after)


# With the spaces before it: `{took:6.2f}ms` writes fewer of them when the number is longer
_took = re.compile(r" *\b(?:\d+\.\d+(?= ?(?:s|sec|secs|seconds|ms|us|µs)\b)|\d+(?= ?(?:ms|us|µs)\b))")


def _untimed(text):
    return _took.sub(lambda m: " <n>" if m[0][0] == " " and m.start() else "<n>", text)


def p_logging(m):
    """What the app itself logs, at the levels that are on. A library's messages follow from what is recorded already."""
    orig = m.Logger._log
    here = m.__file__

    def _log(self, level, msg, args, exc_info=None, *a, **k):
        try:
            if _current is not None and not getattr(_busy, "on", False):
                f = sys._getframe(1)
                while f is not None and f.f_code.co_filename == here:
                    f = f.f_back
                if f is not None and _ours(f):
                    one = args[0] if len(args) == 1 and isinstance(args[0], dict) and args[0] else args
                    try:
                        text = str(msg) % one if args else str(msg)
                    except Exception:
                        text = f"{msg} {args!r}"
                    exc = sys.exc_info()[0] if exc_info is True else type(exc_info) if isinstance(exc_info, BaseException) else None
                    emit("log", f"{m.getLevelName(level).lower()} {self.name}", message=_untimed(text),
                         **({"exception": exc.__name__} if exc else {}))
        except Exception:
            pass
        return orig(self, level, msg, args, exc_info, *a, **k)

    # logging finds the caller by skipping the frames of its own file: this one must pass for one of them
    _log.__wrapped__ = orig
    _log.__code__ = _log.__code__.replace(co_filename=orig.__code__.co_filename)
    m.Logger._log = _log


def _logger_caller(*own):
    """The code that logs, past the frames of the logging library itself, and whether the standard library's logging hands
    the message over: it was recorded there."""
    f = sys._getframe(2)
    while f is not None and any(p in f.f_code.co_filename.replace(os.sep, "/") for p in (*own, _INJECTED, "<string>")):
        f = f.f_back
    caller, handed = f, False
    for _ in range(12):
        if f is None:
            break
        handed = handed or f.f_code.co_filename.replace(os.sep, "/").endswith("/logging/__init__.py")
        f = f.f_back
    return caller, handed


_INJECTED = "/_inject/pentimenti_"


def p_loguru(m):
    """The same for loguru. Its own hook for changing a record sees the finished message, and only at the levels that are on."""
    orig = m.Logger._log

    def note(record):
        exc = record["exception"]
        emit("log", f"{record['level'].name.lower()} {record['name']}", message=_untimed(record["message"]),
             **({"exception": exc.type.__name__} if exc and exc.type else {}))

    def _log(self, level, from_decorator, options, message, args, kwargs):
        try:
            # one frame deeper than loguru expects to be
            exception, depth, record, lazy, colors, raw, capture, patchers, extra = options
            if _current is not None and not getattr(_busy, "on", False):
                caller, handed = _logger_caller("/loguru/")
                if caller is not None and _ours(caller) and not handed:
                    patchers = [*patchers, note]
            options = (exception, depth + 1, record, lazy, colors, raw, capture, patchers, extra)
        except Exception:
            return orig(self, level, from_decorator, options, message, args, kwargs)
        return orig(self, level, from_decorator, options, message, args, kwargs)

    _log.__wrapped__ = orig
    m.Logger._log = _log


def p_structlog(m):
    """And for structlog: the event with its fields, unless a processor drops it."""
    orig = m.BoundLoggerBase._process_event

    def note(self, method_name, event, event_kw):
        try:
            if _current is not None and not getattr(_busy, "on", False):
                caller, handed = _logger_caller("/structlog/")
                if caller is not None and (_ours(caller) or "/concurrent/futures/" in caller.f_code.co_filename) and not handed:
                    fields = {k: _untimed(v) if isinstance(v, str) else v for k, v in {**self._context, **event_kw}.items() if k != "exc_info"}
                    emit("log", " ".join([method_name, *([self._logger.name] if isinstance(getattr(self._logger, "name", None), str) else [])]),
                         message=_untimed(str(event)), **({"fields": fields} if fields else {}))
        except Exception:
            pass

    # structlog finds who logs by skipping the frames of modules with its own name: this one must have it too
    own = {"__name__": m.__name__, "orig": orig, "note": note}
    exec("def _process_event(self, method_name, event, event_kw):\n    got = orig(self, method_name, event, event_kw)\n"
         "    note(self, method_name, event, event_kw)\n    return got\n", own)
    own["_process_event"].__wrapped__ = orig
    m.BoundLoggerBase._process_event = own["_process_event"]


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


_CLOCKS = {n + end for n in ("time", "monotonic", "perf_counter", "process_time", "thread_time") for end in ("", "_ns")}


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
        if "_pentimenti_clock" in self.__dict__:
            return
        named = {(n + "=" if n in ("args", "kind", "ident") else n): repr(v) for n, v in sorted(k.items())}
        emit("mock", name(self), args=[repr(x) for x in a], **named)

    def entered(r, self, *a, **k):
        new = self.new
        try:
            # In place of time.monotonic for the whole program, it is read by every thread and library, as many times as it happens
            if self.attribute in _CLOCKS and isinstance(r, m.NonCallableMock) and self.getter() is time:
                r.__dict__["_pentimenti_clock"] = True
        except Exception:
            pass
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


def p_unittest_suite(m):
    """What a class or a module prepares for its tests draws the same random numbers whichever test ran before it."""
    def before(self, test, result):
        c = type(test)
        if _current is None and getattr(result, "_previousTestClass", None) is not c:
            _seed(f"class {c.__module__}.{c.__qualname__}")

    _wrap(m.TestSuite, "_handleModuleFixture", before=before)
    _wrap(m.TestSuite, "_handleClassSetUp", before=before)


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
    "socket": p_socket,
    "logging": p_logging,
    "loguru._logger": p_loguru,
    "structlog._base": p_structlog,
    "django.contrib.sessions.middleware": p_django_sessions,
    "flask.sessions": p_flask_sessions,
    "starlette.middleware.sessions": p_starlette_sessions,
    "redis.client": p_redis,
    "redis.asyncio.client": p_redis,
    "click.testing": p_click,
    "typer.testing": p_click,
    "celery.app.task": p_celery,
    "celery.app.base": p_celery_app,
    "botocore.client": p_botocore,
    "urllib3.connectionpool": p_urllib3,
    "asyncio.streams": p_asyncio_streams,
    "aiohttp.client": p_aiohttp,
    "pycurl": p_pycurl,
    "werkzeug.test": p_werkzeug,
    "unittest.mock": p_mock,
    "starlette.testclient": p_starlette_ws,
    "unittest.case": p_unittest,
    "unittest.suite": p_unittest_suite,
    "psycopg": p_psycopg,
    "psycopg2": p_psycopg2,
    "psycopg2.extras": p_psycopg2_extras,
    "pymysql.cursors": p_mysql_cursors,
    "pymysql.connections": p_mysql_connections,
    "MySQLdb.cursors": p_mysql_cursors,
    "MySQLdb.connections": p_mysql_connections,
    "aiomysql.cursors": p_mysql_cursors,
    "aiomysql.connection": p_mysql_connections,
    "mysql.connector.cursor": p_mysql_connector,
    "mysql.connector.connection": p_mysql_connector,
    "mysql.connector.cursor_cext": p_mysql_connector,
    "mysql.connector.connection_cext": p_mysql_connector,
    "asyncpg.connection": p_asyncpg,
    "sqlite3": p_sqlite3,
    "tempfile": p_tempfile,
}


# ------------------------------------------------------------ calls the project asks to watch
CALLS = json.loads(os.environ.get("PENTIMENTI_CALLS") or "[]")


def _note_call(target, why=""):
    try:
        with open(os.path.join(OUT, f"{os.getpid()}.calls"), "a", encoding="utf8") as f:
            f.write(json.dumps([target, why]) + "\n")
    except OSError:
        pass


def _told(v):
    """An argument as it is recorded. The repr of a Django query runs it: its SQL says as much, and asks nothing."""
    if hasattr(type(v), "_fetch_all") and hasattr(v, "query"):
        try:
            return f"<{type(v).__name__} {v.query}>"
        except Exception:
            return f"<{type(v).__name__}>"
    if type(v) in (list, tuple):
        return [_told(x) for x in v]
    if type(v) is dict:
        return {k: _told(x) for k, x in v.items()}
    return v


def _watched(name, f, method):
    """f, noting its arguments by name at each call."""
    import functools
    import inspect
    try:
        sig = inspect.signature(f)
    except (TypeError, ValueError):         # some functions written in C do not say
        sig = None

    def note(a, k):
        try:
            if sig is None:
                fields = {"args": list(a[method:]), **k}
            else:
                got = sig.bind(*a, **k)
                got.apply_defaults()
                fields = dict(list(got.arguments.items())[method:])
                for p in sig.parameters.values():
                    if p.kind is p.VAR_KEYWORD:
                        fields.update(fields.pop(p.name, {}))
            emit("call", name, **{(n + "=" if n in ("kind", "ident") else n): _sealed(_told(v)) if _is_secret(n) else _told(v)
                                 for n, v in fields.items()})
        except Exception:
            pass                            # wrong arguments: the function itself says so

    if inspect.iscoroutinefunction(f):
        @functools.wraps(f)
        async def wrapper(*a, **k):
            note(a, k)
            return await f(*a, **k)
    else:
        @_unseen
        def wrapper(*a, **k):
            note(a, k)
            return f(*a, **k)
        functools.update_wrapper(wrapper, f)
    return wrapper


def _watch_call(target, module):
    import inspect
    path = target.partition(":")[2].split(".")
    owner = module
    try:
        for part in path[:-1]:
            owner = getattr(owner, part)
        f = getattr(owner, path[-1])
        if isinstance(f, type):             # to call a class is to make one: the class itself must stay what it is
            owner, last = f, "__init__"
        else:
            last = path[-1]
        raw = next((vars(c)[last] for c in getattr(owner, "__mro__", (owner,)) if last in vars(c)), getattr(owner, last))
        inner, in_class = getattr(raw, "__func__", raw), isinstance(owner, type)
        # A task, a cached function or another object that can be called has more to it, which a function in its place would lose
        if not (inspect.isfunction(inner) or inspect.isbuiltin(inner) or type(inner).__name__ == "cython_function_or_method"
                or last == "__init__"):
            return _note_call(target, f"it is not a plain function but an object of type {type(inner).__name__}")
        static = isinstance(raw, staticmethod)
        new = _watched(".".join(path), inner, int(in_class and not static))
        setattr(owner, last, type(raw)(new) if isinstance(raw, (staticmethod, classmethod)) else new)
        _note_call(target)
    except AttributeError as e:
        # Python's own words speak of a circular import, since the module is only just ready
        _note_call(target, f"{getattr(owner, '__name__', owner)} has no {e.name}" if getattr(e, "name", None) else str(e)[:200])
    except TypeError:
        _note_call(target, "it belongs to a class written in C, which cannot be changed")
    except Exception as e:
        _note_call(target, repr(e)[:200])


def _add_calls():
    """A probe for each module named, after the one it already has."""
    for target in CALLS:
        name = target.partition(":")[0]
        was = PROBES.get(name)

        def both(module, was=was, target=target):
            if was:
                was(module)
            _watch_call(target, module)

        PROBES[name] = both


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

        @_unseen
        def exec_module(module):
            run(module)
            probe(name, module)

        try:
            spec.loader.exec_module = exec_module
        except AttributeError:  # built-in or frozen loaders are read-only
            pass
        return spec


class _Ourselves:
    """Finds `import pentimenti`, and time-machine, where the project's environment lacks them, as when the command runs
    through uvx. Last in line: what the environment has comes first."""

    def find_spec(self, name, path=None, target=None):
        if name == "pentimenti":
            home = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            return importlib.util.spec_from_file_location(name, os.path.join(home, "__init__.py"), submodule_search_locations=[home])
        lib = os.environ.get("PENTIMENTI_CLOCK_LIB")
        if lib and name in ("time_machine", "_time_machine"):
            from importlib.machinery import EXTENSION_SUFFIXES
            built = next((p for p in (os.path.join(lib, "_time_machine" + s) for s in EXTENSION_SUFFIXES) if os.path.isfile(p)), None)
            if built:           # it is compiled, and only for the Python version that runs pentimenti
                home = os.path.join(lib, name)
                return (importlib.util.spec_from_file_location(name, built) if name[0] == "_" else
                        importlib.util.spec_from_file_location(name, os.path.join(home, "__init__.py"), submodule_search_locations=[home]))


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


def _is_secret(name):
    return any(w in name.lower() for w in _SECRET)


def _sealed(v):
    """A fingerprint: enough to tell that a secret is another one."""
    import hashlib
    if v is None or isinstance(v, (bool, int, float)):
        return v
    return "sha1:" + hashlib.sha1(str(_plain(v)).encode("utf8", "surrogateescape")).hexdigest()[:8]


def _env(env):
    """The variables the code sets for a process: those it inherits unchanged are not its doing.
    Values that look like secrets become fingerprints."""
    import hashlib
    out = {}
    for k, v in env.items():
        k, v = os.fsdecode(k), os.fsdecode(v) if isinstance(v, bytes) else str(v)
        if os.environ.get(k) == v:
            continue
        out[k] = "sha1:" + hashlib.sha1(v.encode(errors="surrogateescape")).hexdigest()[:8] if _is_secret(k) else v
    return out


_read = open


_databases = set()      # files sqlite3 has opened


class _Written:
    """What a file written during a scenario holds when the scenario ends, or just before it is moved or removed.
    Of a file written to at its end, only what was added."""
    limit = 4 << 20

    def __init__(self, path, effect, appends):
        self.path, self.effect, self.start = path, effect, 0
        # A log that the workers of a parallel run share holds what the tests of the others added too
        self.done = appends and _is_worker()
        if appends:
            try:
                self.start = os.path.getsize(path)
            except OSError:
                pass

    def settle(self):
        if self.done:
            return
        self.done = True
        try:
            size = os.path.getsize(self.path)
            if self.path in _databases:
                # Its bytes hold counters and the order pages were filled in, and take space: the queries say more.
                self.effect["content"] = "<SQLite database, see the queries>"
            elif size - self.start > self.limit:
                self.effect["content"] = f"<{size - self.start} bytes>"
            elif os.path.isfile(self.path):
                with _read(self.path, "rb") as f:
                    f.seek(self.start if self.start <= size else 0)
                    self.effect["content"] = _plain(f.read())
        except (OSError, ValueError):
            pass


def _a_logger_opens():
    """Whether it is logging, or loguru, that opens the file: it holds the lines of a log. Not a handler of the app's own."""
    return sys._getframe(2).f_code.co_filename.replace(os.sep, "/").endswith(("/logging/__init__.py", "/loguru/_file_sink.py"))


# The machine's folders for temporary files. Tests have one of their own for each run, but some write here by name, and with
# the names that random gives: the same in the first run and in the one of head, which would find what the first left.
_SHARED = {os.path.realpath("/tmp"), *([os.path.dirname(os.path.realpath(os.environ["TMPDIR"]))] if os.environ.get("TMPDIR") else [])}
_made = set()


def _makes(path):
    """Notes a file or folder that the program is about to make there, for the command to take it away after the run."""
    full = os.path.abspath(os.fsdecode(path))
    folder = os.path.dirname(full)
    if folder != "/" and full not in _made and (folder in _SHARED or os.path.realpath(folder) in _SHARED) and not os.path.lexists(full):
        _made.add(full)
        with _read(os.path.join(OUT, f"{os.getpid()}.made"), "a", encoding="utf8", errors="surrogateescape") as f:
            f.write(json.dumps(full) + "\n")


def _audit(event, args):
    try:
        if event == "os.mkdir" and isinstance(args[0], (str, bytes)) and args[2] in (None, -1):
            _makes(args[0])
        elif event == "os.rename" and isinstance(args[1], (str, bytes)) and args[3] in (None, -1):
            _makes(args[1])
        elif event == "open" and isinstance(args[0], (str, bytes)) and (
                set(args[1]) & set("wax") if isinstance(args[1], str) else isinstance(args[2], int) and args[2] & os.O_CREAT):
            _makes(args[0])
    except Exception:
        pass
    if event == "sqlite3.connect" and args and isinstance(args[0], (str, bytes)):
        path = os.fsdecode(args[0])
        if path.startswith("file:"):
            path = path[5:].partition("?")[0]
        if path and path != ":memory:":
            _databases.add(os.path.abspath(path))
            try:
                _makes(path)
            except Exception:
                pass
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
        full = os.path.abspath(path)
        if (isinstance(mode, str) and "x" in mode or isinstance(flags, int) and flags & os.O_EXCL) and os.path.lexists(full):
            return      # refused: the file is there already
        appends = "a" in mode if isinstance(mode, str) else bool(flags & os.O_APPEND)
        effect = emit("file", "write " + path.replace(CWD, "."))
        if effect is not None and _a_logger_opens():
            effect["content"] = "<log, see its lines>"      # with the time of each, and those of the libraries
            return
        notes = _current.setdefault("files", {})
        if effect is not None and full not in notes:
            notes[full] = _Written(full, effect, appends)
            _current.setdefault("late", []).append(notes[full].settle)
    elif event in ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "shutil.rmtree", "os.chmod", "os.symlink", "os.link"):
        # relative to a folder descriptor: a step of shutil.rmtree, which is recorded whole
        fds = {"os.remove": args[1:], "os.rmdir": args[1:], "os.chmod": args[2:]}.get(event, ())
        if any(fd not in (None, -1) for fd in fds):
            return
        path = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else "?"
        if path != "?" and event not in ("os.symlink", "os.link") and os.path.lexists(path) == (event == "os.mkdir"):
            return      # an attempt that does nothing: a folder that is there already, a file that is not
        if not any(s in path for s in SKIP):
            if event in ("os.remove", "os.rename"):
                note = _current.get("files", {}).pop(os.path.abspath(path), None)
                if note is not None:
                    note.settle()
            more = {}
            if event in ("os.rename", "os.symlink", "os.link") and isinstance(args[1], (str, bytes)):
                more["to"] = os.fsdecode(args[1])
            elif event == "os.chmod" and isinstance(args[1], int):
                more["mode"] = oct(args[1] & 0o7777)
            emit("file", f"{event.split('.')[1]} {path.replace(CWD, '.')}", **more)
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
    sys.meta_path.append(_Ourselves())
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
    _add_calls()
    sys.meta_path.insert(0, _Hook())
    for name in list(PROBES):
        if name in sys.modules:
            probe(name, sys.modules[name])
    sys.addaudithook(_audit)
