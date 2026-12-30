"""Compares the effects of one scenario in three runs: base, base again, head.

What differs between the two base runs changes by itself and is never reported.
"""
import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from dataclasses import dataclass, field
from functools import lru_cache

from .normalize import norm

TOKEN = re.compile(r"\d+(?:\.\d+)?e[+-]\d\d\b|\d+(?:\.\d+)+|\w+|\W")      # 53.2 is one number, not 53 and 2, and so is 9.1e-06


# Statements that leave nothing behind by themselves. What a rollback undoes is said of the write it undoes.
_QUIET = ("SELECT", "EXPLAIN", "ATTACH", "DETACH", "SAVEPOINT", "RELEASE", "PRAGMA", "BEGIN", "START TRANSACTION", "COMMIT", "ROLLBACK")


@dataclass
class Edit:
    kind: str       # sql, response, http, email, mock, file, process
    title: str
    before: str = ""
    after: str = ""
    scenarios: set = field(default_factory=set)
    count: int = 0
    labels: set = field(default_factory=set)
    shown_in: str = ""      # the scenario the values come from
    varies: bool = False    # other scenarios in the group had other values
    undone: bool = False    # a write that is rolled back on every version that runs it

    @property
    def is_read(self):
        if self.labels:     # a column change that shows in several statements
            return all(l.startswith(_QUIET) for l in self.labels)
        return self.kind == "sql" and (self.title.startswith(_QUIET) or self.undone)

    def as_dict(self):
        return dict(kind=self.kind, title=self.title, before=self.before, after=self.after,
                    count=self.count, scenarios=sorted(self.scenarios), shown_in=self.shown_in, read=self.is_read,
                    values_differ_between_scenarios=self.varies)


_OBJECT = re.compile(r"(?<= object \()\d+(?=\))")      # `Flip object (95)`, as Django writes a row with no text of its own


class Edits:
    """Changes grouped across scenarios. A group's before and after hold for every scenario in it."""

    def __init__(self):
        self.by_key = {}
        self.ids_move = True    # some scenario inserts more or fewer rows, so automatic keys are not the same
        self.shift = (0, 0)     # how far back and forward an automatic id may have moved in this scenario
        self.outside = {}       # host -> what it answered on base and on head, to the same request
        self.opened = {}        # route -> (status on base, on head): refused before, answered now, with no credentials

    def add(self, scenario, key, kind, title, before="", after=""):
        e = self.by_key.setdefault((kind,) + key, Edit(kind, title, before, after, shown_in=scenario))
        if (before, after) != (e.before, e.after):
            e.varies = True
        e.scenarios.add(scenario)
        e.count += 1

    def moved_id(self, name, p, q):
        """An automatic id, or the text of an object with its id, moved by no more than the rows inserted before."""
        back, on = self.shift
        near = lambda i, j: i == j or -back <= int(j) - int(i) <= on
        p, q = str(p), str(q)
        if not (back or on) or p == q:
            return False
        if re.fullmatch(r"\d+ \d+", f"{p} {q}"):
            return re.search(r"(^|[_.])(id|pk)$", name) is not None and near(p, q)
        return _OBJECT.sub("#", p) == _OBJECT.sub("#", q) and all(map(near, _OBJECT.findall(p), _OBJECT.findall(q)))

    def merge_undone(self, other):
        """Differences between writes that were rolled back: said apart, and not counted as an effect."""
        for key, e in other.by_key.items():
            e.title, e.undone = f"{e.title} (rolled back)", True
            mine = self.by_key.setdefault(("undone",) + key, e)
            if mine is not e:
                mine.varies |= e.varies or (e.before, e.after) != (mine.before, mine.after)
                mine.scenarios |= e.scenarios
                mine.count += e.count

    def list(self):
        return sorted(self.by_key.values(), key=lambda e: (-len(e.scenarios), e.kind, e.title))


# ---------------------------------------------------------------------- SQL
_IN = re.compile(r"\bIN \((?:\?|%s|:\w+)(?:, ?(?:\?|%s|:\w+))*\)")
_INTO = r"(?:INSERT(?: OR \w+| IGNORE)?|REPLACE) INTO"         # INSERT OR IGNORE on SQLite, INSERT IGNORE on MySQL
_VERB = re.compile(r"\s*(\w+)")
_TABLE = re.compile(r'\b(?:FROM|INTO|UPDATE|TABLE(?: IF (?:NOT )?EXISTS)?)\s+[`"]?([\w.]+)', re.I)


_CONSTRAINT = re.compile(r"(CONSTRAINT|FOREIGN KEY|PRIMARY KEY|UNIQUE|CHECK)\b", re.I)


def _ddl(s):
    """A new table with its constraints in a fixed order: tools build them from sets, and their order means nothing."""
    m = re.match(r"(CREATE (?:TEMP(?:ORARY)? )?TABLE [^(]+\()(.*)(\)[^)]*)$", s, re.I)
    if not m:
        return s
    items = _split(m[2])
    cols = [i for i in items if not _CONSTRAINT.match(i)]
    rules = sorted(i for i in items if _CONSTRAINT.match(i))
    return m[1] + ", ".join(cols + rules) + m[3]


def _returning(s):
    """RETURNING columns in a fixed order: ORMs build the list from a set, and read the result by name."""
    m = re.search(r" RETURNING (.+)$", s)
    if not m or "(" in m[1]:
        return s
    return s[:m.start(1)] + ", ".join(sorted(_split(m[1])))


@lru_cache(maxsize=50_000)
def sql_text(s):
    return _returning(_ddl(_IN.sub("IN (...)", re.sub(r"\s+", " ", norm(s)).strip())))


_BIND = re.compile(r"(?<![:\w])[:@$]([A-Za-z_]\w*\d\w*)|%\(([A-Za-z_]\w*\d\w*)\)s")


@lru_cache(maxsize=4096)
def _bind_names(text):
    """The names of a statement's parameters that hold numbers, and the same names with their numbers counted from 1.
    A program that builds SQL often numbers them with a counter that never restarts, so they tell how many statements
    the process ran before."""
    new, ranks = {}, defaultdict(dict)
    for m in _BIND.finditer(text):
        name = m[1] or m[2]
        if name not in new:
            parts = re.split(r"(\d+)", name)
            kind = "#".join(parts[::2])
            for i in range(1, len(parts), 2):
                seen = ranks[kind, i]
                parts[i] = str(seen.setdefault(parts[i], len(seen) + 1))
            new[name] = "".join(parts)
    if all(k == v for k, v in new.items()):
        return text, {}
    return _BIND.sub(lambda m: m[0].replace(m[1] or m[2], new[m[1] or m[2]], 1), text), new


def _renamed(param, names):
    name, eq, value = param.partition("=")
    return names.get(name, name) + eq + value


def _outside(s):
    """What a statement says outside parentheses and quotes."""
    out, depth, quote = [], 0, ""
    for part in re.split(r"([()'\"`])", s):
        if quote:
            quote = "" if part == quote else quote
        elif part in ("'", '"', "`"):
            quote = part
        elif part == "(":
            depth += 1
        elif part == ")":
            depth -= 1
        elif depth == 0:
            out.append(part)
    return " ".join(out)


@lru_cache(maxsize=4096)
def sql_label(s):
    verb = (_VERB.match(s) or [0, "SQL"])[1].upper()
    if verb == "WITH" and not re.search(r"\(\s*(?:INSERT|UPDATE|DELETE|MERGE)\b", s, re.I):      # named by the statement it leads to
        m = re.search(r"\b(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|MERGE)\b.*", _outside(s), re.I | re.S)
        if m:
            s, verb = m[0], _VERB.match(m[0])[1].upper()
    if verb == "PRAGMA":        # the same question, whichever table it is about
        s = re.sub(r"\(.*", "(…)", s, flags=re.S)
    t = _TABLE.search(s)
    if t:
        return f"{verb} {t[1]}"
    s = " ".join(s.split())                     # no table: the statement is short enough to name itself
    if verb in ("ATTACH", "DETACH"):
        s = verb + s[len(verb):]
    return s if len(s) <= 40 else s[:39] + "…"


def _split(s):
    """Split on commas that are not inside brackets or quotes."""
    out, depth, cur, quote = [], 0, "", ""
    for c in s:
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"`":
            quote = c
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        if c == "," and depth == 0 and not quote:
            out.append(cur.strip())
            cur = ""
        else:
            cur += c
    return out + [cur.strip()] if cur.strip() else out


_clean = lambda c: re.sub(r'["`]', "", re.sub(r" AS \S+$", "", c))


def sql_columns(s):
    """(skeleton, columns): the statement without its column list, and the list itself."""
    m = re.match(r"(SELECT (?:DISTINCT )?)(.*?)( FROM .*)$", s, re.I)
    if m:
        return m[1] + "..." + m[3], tuple(_clean(c) for c in _split(m[2]))
    m = re.match(r"(" + _INTO + r" (\S+?) ?\()([^)]*)\) VALUES ?.*?( RETURNING .*| ON CONFLICT.*)?$", s, re.I)
    if m:
        t = _clean(m[2])
        return m[1] + "..." + (m[4] or ""), tuple(f"{t}.{_clean(c)}" for c in _split(m[3]))
    m = re.match(r"(UPDATE (\S+) SET )(.*?)( WHERE .*)?$", s, re.I)
    if m:
        t = _clean(m[2])
        return m[1] + "..." + (m[4] or ""), tuple(f"{t}.{_clean(c.split('=')[0].strip())}" for c in _split(m[3]))
    return s, ()


def _update_names(text):
    """A name for each placeholder of an UPDATE: the column it sets, even inside an expression, then the WHERE ones."""
    m = re.match(r"UPDATE \S+ SET (.*?)(?: WHERE (.*))?$", text)
    if not m:
        return None
    names = []
    for item in _split(m[1]):
        col, eq, value = item.partition("=")
        if not eq:
            return None
        names += [_clean(col.strip()).split(".")[-1]] * len(re.findall(_HOLE, value))
    conds = _COND.findall(m[2] or "")
    if len(conds) != len(re.findall(_HOLE, m[2] or "")):
        return None
    return names + [_clean(c).split(".")[-1] for c, _ in conds]


@lru_cache(maxsize=50_000)
def param_names(text, n):
    """Names for the parameters of a simple INSERT or UPDATE, when they line up."""
    m = re.match(_INTO + r" \S+ ?\(([^)]*)\) VALUES ?((?:\([^()]*\)(?:, ?)?)+)", text, re.I)
    if m:
        cols = [_clean(c) for c in _split(m[1])]
        rows = re.findall(r"\(([^()]*)\)", m[2])
        if all(len(_split(r)) == len(cols) for r in rows) and len(cols) * len(rows) == n:
            return cols * len(rows)     # a many-row insert repeats the columns
    if text.startswith("UPDATE"):
        names = _update_names(text)
        if names and len(names) == n:
            return names
    if text.startswith(("UPDATE", "DELETE")) and text.count("?") + text.count("%s") == n:
        names = re.findall(r"([\w.\"`]+) ?(?:=|<|>|<=|>=|!=|LIKE|IS) ?(?:\?|%s)", text)
        if len(names) == n:
            return [_clean(c).split(".")[-1] for c in names]
    return [f"parameter {i + 1}" for i in range(n)]


def _asked(text, i, names):
    """The name of a parameter, also in a SELECT, where the report does not give one."""
    if not names[i].startswith("parameter "):
        return names[i]
    holes = [m.start() for m in re.finditer(r"\?|%s", text)]
    column = re.search(r"([\w.\"`]+) ?= ?$", text[:holes[i]]) if len(holes) == len(names) else None
    return _clean(column[1]).split(".")[-1] if column else names[i]


ELAPSED = re.compile(r"duration|elapsed|latency|took|_ms$|millis|time", re.I)
MEASURED = re.compile(r"duration|elapsed|latency|took|_ms$|millis", re.I)
TIMER = re.compile(r"(^|[._])(timer|timing|observe)$")         # what a client of StatsD or Prometheus is told
_MILLIS = re.compile(r"_ms$|millis", re.I)
_NAMED = re.compile(r"\"(\w+)\": ?(-?\d+(?:\.\d+)?)\b")
SETTING = re.compile(r"(^|_)(timeout|max|min|limit|ttl|interval|delay|threshold|expir\w*|retry|budget)(_|$)", re.I)


_TD = re.compile(r"^datetime\.timedelta\(((?:\w+=-?\d+(?:, )?)*|0)\)$")
_HMS = re.compile(r"^(?:(-?\d+) (?:days?, )?)?(\d+):(\d\d):(\d\d(?:\.\d{1,6})?)$")     # str() of a timedelta, or Django's


# A measure said in words: "3 rows in 0.01s". With whole milliseconds it can be a setting as well, so less is allowed there
_TOOK = re.compile(r"(?<![\w.])(?:(\d+\.\d+) ?(s|secs?|seconds|ms|us|µs)|(\d+) ?(ms|us|µs))\b")
_SPAN = re.compile(r"(?<![\d:.])(?:\d+ days?, )?\d+:\d\d:\d\d\.\d{6}\b")


def _seconds(v):
    m = _TD.match(str(v))
    if not m:
        m = _HMS.match(str(v))
        return m and int(m[1] or 0) * 86400 + int(m[2]) * 3600 + int(m[3]) * 60 + float(m[4])
    parts = dict((k, int(x)) for k, x in re.findall(r"(\w+)=(-?\d+)", m[1]))
    return parts.get("days", 0) * 86400 + parts.get("seconds", 0) + parts.get("microseconds", 0) / 1e6


def _jitter(name, p, q):
    """A measured duration that moved by less than 1%: the clock ticks while the tests run."""
    a, b = _seconds(p), _seconds(q)
    if a is not None and b is not None:         # a timedelta is a duration whatever its name
        if a % 1 == 0 and b % 1 == 0:           # whole seconds were chosen by someone, not read from a clock
            return False
        return a != b and abs(a - b) <= max(0.01 * max(abs(a), abs(b)), 0.01)     # 1%, or 10 ms
    try:
        a, b = float(p), float(q)
    except ValueError:                          # a text with durations in it, such as a line of a log
        if p[:2] in _JSON and q[:2] in _JSON:
            return _json_jitter(p, q)
        a, b = _NAMED.findall(p), _NAMED.findall(q)     # and one printed as JSON: "duration_ms": 12
        if a != b and len(a) == len(b) and all(x == y or x[0] == y[0] and _jitter(x[0], x[1], y[1]) for x, y in zip(a, b)):
            p, q = _NAMED.sub("", p), _NAMED.sub("", q)
            if p == q:
                return True
        a, b = _TOOK.findall(p), _TOOK.findall(q)
        if a != b and len(a) == len(b) and _TOOK.sub("", p) == _TOOK.sub("", q):
            size = {"ms": 1e-3, "us": 1e-6, "µs": 1e-6}
            return all(x == y or x[1::2] == y[1::2] and abs(float(x[0] or x[2]) - float(y[0] or y[2])) * size.get(x[1] or x[3], 1)
                       <= max(.05 if x[0] else .01, .01 * float(x[0] or x[2]) * size.get(x[1] or x[3], 1)) + 1e-9 for x, y in zip(a, b))
        a, b = _SPAN.findall(p), _SPAN.findall(q)
        return bool(a) and len(a) == len(b) and _SPAN.sub("", p) == _SPAN.sub("", q) and all(
            x == y or _jitter(name, x, y) for x, y in zip(a, b))
    # as for a timedelta: 1%, or 10 ms where the unit is known
    near = max(0.01 * max(abs(a), abs(b)), 10 if _MILLIS.search(name) else 0.01 if "." in p and "." in q else 0)
    return bool(MEASURED.search(name)) and not SETTING.search(name) and abs(a - b) <= near


_JSON = ("'{", "'[", '{"', "[{")


def _json_jitter(p, q):
    """JSON kept as text, in a column or a field, where only measured durations moved."""
    try:
        a, b = (json.loads(v[1:-1] if v[0] == "'" else v) for v in (p, q))
    except ValueError:
        return False

    def same(name, x, y):
        if type(x) is not type(y):
            return False
        if isinstance(x, dict):
            return list(x) == list(y) and all(same(k, x[k], y[k]) for k in x)
        if isinstance(x, list):
            return len(x) == len(y) and all(same(name, i, j) for i, j in zip(x, y))
        return x == y or isinstance(x, float) and _jitter(name, str(x), str(y))
    return same("", a, b)


CLOCKY = re.compile(r"^(<time>|<timestamp>|-?\d+(\.\d+)?|datetime\.timedelta\(.*\))$")


class Sql:
    """One executed statement, normalised."""
    __slots__ = ("text", "params", "wild", "again", "undone")

    def __init__(self, f):
        text, names = _bind_names(f["text"])
        self.text = sql_text(text)
        self.params = [norm(_renamed(str(p), names) if names else str(p)) for p in f["params"]]
        if f.get("spans"):          # microseconds, where the database has no type for a duration
            spans = {(c, str(v)) for c, v in f["spans"]}
            self.params = [repr(timedelta(microseconds=int(raw))) if (c, str(raw)) in spans else p
                           for c, raw, p in zip(param_names(self.text, len(self.params)), f["params"], self.params)]
        self.wild = set()           # the parameters that vary by themselves
        self.again = {}             # and what the second base run gave for them, where it is known
        self.undone = bool(f.get("undone"))

    def matches(self, o):
        return self.text == o.text and len(self.params) == len(o.params) and all(
            p == q or i in self.wild and not self.beyond(i, q) for i, (p, q) in enumerate(zip(self.params, o.params)))

    def beyond(self, i, q):
        """What differs in a parameter that varies by itself, outside the part that varies: a text with a random name
        in it still says something."""
        return _differ(self.params[i], self.again[i], q) if i in self.again else None


def _each_row(s):
    """A statement run for several rows (executemany) as one statement per row, so that the same rows
    written in other batches compare equal. Only when every row was recorded (up to 200)."""
    n, first = _many(s)
    if n == 1 and first is s.params:
        return [s]
    rest = s.params[1:]
    width = len(first)
    if n > ROWS or not width or len(rest) != n * width:
        return [s]
    out = []
    for i in range(n):
        one = Sql.__new__(Sql)
        one.text, one.params, one.wild, one.again, one.undone = s.text, rest[i * width:(i + 1) * width], set(), {}, s.undone
        out.append(one)
    return out


def align(a, b, key):
    """Pair items of a and b that share a key, in order. Returns (pairs, only_a, only_b)."""
    pos = defaultdict(list)
    for j, y in enumerate(b):
        pos[key(y)].append(j)
    pairs, left, used = [], [], set()
    for x in a:
        q = pos.get(key(x))
        if q:
            j = q.pop(0)
            used.add(j)
            pairs.append((x, b[j]))
        else:
            left.append(x)
    return pairs, left, [y for j, y in enumerate(b) if j not in used]


_SERIAL = re.compile(r"\b([A-Za-z_]\w*?)(?:\d{5,}|(?<=_)[0-9a-f]{8,32})\b")


def _mask_serials(A, B, N):
    """A name in the text of a statement that ends with a number of its own at every run, such as an SQL function
    registered as `lambda_<address>`, or with random digits, such as a copy of a table made to change it: with those left
    out, the statements of the runs are the same."""
    moving = set()
    for k in A.keys() & B.keys():
        a, b = ({s.text for s in R[k].sql} for R in (A, B))
        if a != b:
            a, b = ({m[0] for t in x for m in _SERIAL.finditer(t)} for x in (a - b, b - a))
            moving |= {_SERIAL.sub(r"\1", x) for x in a - b} & {_SERIAL.sub(r"\1", x) for x in b - a}
    if moving:
        plain = lambda m: m[1] + VARIES if m[1] in moving else m[0]
        for s in (s for R in (A, B, N) for x in R.values() for s in x.sql):
            s.text = _SERIAL.sub(plain, s.text)


def pair_runs(a, b):
    """Pair the statements of the two base runs: first those that are the same, values included, then the others in
    order. Paired in order alone, the same two rows written the other way round look like values that vary."""
    exact = lambda s: (s.text, tuple(s.params))
    same, a, b = align(a, b, exact)
    pairs, a, b = align(a, b, lambda s: s.text)
    return same + pairs, a, b


def learn_volatile(base, again, head):
    """SQL parameters that hold a clock or an elapsed time: volatile for that statement everywhere. A whole number is one
    only by its name: a key or a flag that a random test changes in a few scenarios is compared in all the others.

    A clock gives another value at every run. A random price gives another one with another seed, and the same on head,
    which has the seed of the first base run: where the base runs differ, head tells which it is."""
    clock, seed = Counter(), Counter()
    for name, a in base.items():
        b = again.get(name)
        if b is None or len(a.sql) != len(b.sql):
            continue
        found = []
        for x, y in pair_runs(a.sql, b.sql)[0]:
            if len(x.params) == len(y.params):
                for i, (p, q) in enumerate(zip(x.params, y.params)):
                    if p != q and CLOCKY.match(p) and CLOCKY.match(q):
                        if "." in p + q or ELAPSED.search(param_names(x.text, len(x.params))[i]):
                            found.append((x, i))
        if found:
            now = {id(x): z for x, z in pair_runs(a.sql, head[name].sql)[0]} if name in head else {}
            for x, i in found:
                z = now.get(id(x))
                same = z is not None and len(z.params) == len(x.params) and z.params[i] == x.params[i]
                (seed if same else clock)[x.text, i] += 1
    out = defaultdict(set)
    for (text, i), n in clock.items():
        if n >= seed[text, i]:
            out[text].add(i)
    return out


_HERE = re.compile(r"\S+ (?:127\.0\.0\.1|localhost|::1|\[::1\])(?:[:/]|$)")


_LOST = re.compile(r"^raised (ConnectionReset|ConnectionAborted|BrokenPipe)Error$")


def _waits(effects):
    """Calls to a server on this machine made again because it was not ready: how many it takes is a matter of time.
    Those that got no connection, when the same is made later, and those to read that are the same as the next, answer
    included. The last one stays, whatever it got."""
    out, again, later, after = set(), set(), set(), None
    for n in range(len(effects) - 1, -1, -1):
        kind, name, f = effects[n][:3]
        if kind == "http" and _HERE.match(name):
            if name in later and str(f.get("status")).startswith("raised ") and "Connect" in str(f["status"]) and not _LOST.search(f["status"]):
                out.add(n)
            elif name.startswith(("GET ", "HEAD ")) and (name, f) == after:
                again.add(n)
            later.add(name)
            after = (name, f)
    return out, again


def _asked_until_ready(base, again):
    """The calls repeated a different number of times in the two base runs. A call that is made twice each time, or only
    on head, is what the code does."""
    count = lambda raw: Counter(norm(raw["effects"][n][1]) for n in _waits(raw["effects"])[1])
    out = set()
    for name, a in base.items():
        if name in again:
            x, y = count(a), count(again[name])
            out.update(k for k in x.keys() | y.keys() if x[k] != y[k])
    return out


def _in_order(f):
    """A file of JSON with its keys in alphabetical order: that of a dict filled by two threads is a matter of time.
    Only when nothing else about how it is written is lost."""
    text = f.get("content")
    if not isinstance(text, str) or text[:1] not in ("{", "["):
        return f
    body = text.rstrip("\r\n")
    try:
        got = json.loads(body)
        indent = re.match(r"[{\[]\n([ \t]+)", body)
        for comma in ((None,) if indent else (None, (",", ":"))):
            for plain in (False, True):
                style = dict(indent=indent and indent[1], separators=comma, ensure_ascii=plain)
                if json.dumps(got, **style) == body:
                    return {**f, "content": json.dumps(got, sort_keys=True, **style) + text[len(body):]}
    except (ValueError, TypeError, RecursionError):
        pass
    return f


class Scenario:
    def __init__(self, raw, polled=()):
        self.ok, self.error = raw["ok"], raw.get("error", "")
        # ";" alone is how a driver asks whether the connection is alive
        self.sql = [q for k, _, f, *_t in raw["effects"] if k == "sql" and f["text"].strip(" ;\r\n\t") for q in _each_row(Sql(f))]
        # A file event says only that a file was written or removed: how many times is not behaviour
        # (a log opened to create it, then by its handler, depends on which parallel worker came first).
        files = set()
        waits, more = _waits(raw["effects"])
        waits |= {n for n in more if polled and norm(raw["effects"][n][1]) in polled}
        self.other = [Other(k, i, _in_order(f) if k == "file" else f, *thread) for n, (k, i, f, *thread) in enumerate(raw["effects"]) if k != "sql" and n not in waits
                      and not (k == "file" and (i in files or files.add(i)))]
        self.size = len(raw["effects"])
        self.expect = raw.get("expect")
        self.ids_grow = raw.get("ids_grow", False)
        self.at, self.took, self.real = raw.get("at", 0), raw.get("took", 0), raw.get("real", 0)

    def masked(self):
        """Two maps from (kind, what, field): to the times written there, and to the values that look random."""
        times, values = defaultdict(list), defaultdict(list)

        def note(key, v):
            times[key].extend(getattr(v, "times", ()))
            values[key].extend(getattr(v, "looks_random", ()))

        for s in self.sql:
            if not s.undone:
                for i, p in enumerate(s.params):
                    note(("sql", s.text, (i, len(s.params))), p)
        for o in self.other:
            note((o.kind, _where(o), "address"), o.name)
            for path, v in _leaves(o.tree):
                note((o.kind, _where(o), path), v)
        return times, values


def _leaves(v, path=""):
    if isinstance(v, dict):
        for k, x in v.items():
            yield from _leaves(x, f"{path}.{k}" if path else str(k))
    elif isinstance(v, list):
        for x in v:
            yield from _leaves(x, path + "[]")
    elif isinstance(v, str):
        yield path, v


def _title(kind, what, field):
    if kind == "sql":
        return f"{sql_label(what)}: {param_names(what, field[1])[field[0]]} has a new value"
    return f"{what}: {re.sub('^body[.]?', '', field) or 'body'}"


_UNITS = ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second"))


def _shift(seconds):
    """`29 days later`, in the largest unit that says it to within the unit below."""
    n = abs(seconds)
    size, unit = next(((s, u) for s, u in _UNITS if n >= s), _UNITS[-1])
    k = round(n / size)
    if size > 1 and abs(n - k * size) > 0.02 * n:       # 90 minutes, not 2 hours
        size, unit = _UNITS[[s for s, _ in _UNITS].index(size) + 1]
        k = round(n / size)
    return f"{k} {unit}{'s' * (k != 1)} {'later' if seconds > 0 else 'earlier'}"


def compare_masked(name, a, b, n, edits):
    (ta, va), (tb, vb), (tn, vn) = a.masked(), b.masked(), n.masked()
    compare_times(name, a, b, n, ta, tb, tn, edits)
    # The two base runs draw different random numbers, and start ten seconds apart: a value that both of them have
    # is not random, whatever it looks like. A price's id, a commit, a fixed uuid.
    for key, old in va.items():
        again, new = vb.get(key, ()), vn.get(key, ())
        if not old or not len(old) == len(again) == len(new):
            continue
        lost = list(((Counter(old) & Counter(again)) - Counter(new)).elements())
        came = list((Counter(new) - Counter(old) - Counter(again)).elements())
        if lost and came:
            edits.add(name, ("fixed", *key, lost[0], came[0]), key[0], _title(*key), lost[0], came[0])
            continue
        # A shorter token is easier to guess. By more than a fifth: what is compressed before it is encoded, such as
        # Django's session data, moves by a few characters with its content.
        la, lb, ln = (sorted(map(len, v)) for v in (old, again, new))
        far = [(i, j) for i, j in zip(la, ln) if abs(i - j) > max(2, i / 5)]
        if la == lb and far:
            i, j = far[0]
            edits.add(name, ("random", *key, i, j), key[0], _title(*key), f"{i} random characters", f"{j} random characters")


def compare_times(name, a, b, n, ta, tb, tn, edits):
    """Times are masked, or the seconds a test takes would make each one a change. The clock starts every scenario at
    the same instant in every run, so two runs of the same code give times apart by no more than what the scenario
    took: what differs by more was computed differently."""
    slack = 15 + a.took + b.took + n.took       # 15 seconds for what fixtures and imports do before a scenario
    for key, old in ta.items():
        again, new = tb.get(key, ()), tn.get(key, ())
        if not old or not len(old) == len(again) == len(new):
            continue        # there or not there: said by the comparison of the effects themselves
        kind, what, field = key
        title = _title(*key)
        old, again, new = sorted(old), sorted(again), sorted(new)
        # Told from the same instant, from the start of the scenario, or from its start by the machine's own time, which
        # is what the date of a file and time.asctime() go by. The last one only if it explains the two base runs.
        clocks = [lambda r: 0, lambda r: r.at]
        if all(abs((x[0] - a.real) - (y[0] - b.real)) <= slack for x, y in zip(old, again)):
            clocks.append(lambda r: r.real)
        if any(min(abs((x[0] - k(a)) - (y[0] - k(b))) for k in clocks) > slack for x, y in zip(old, again)):
            continue        # varies by itself
        for x, y in zip(old, new):
            if min(abs((x[0] - k(a)) - (y[0] - k(n))) for k in clocks) > slack:
                by = _shift(y[0] - x[0])
                edits.add(name, ("time", what, field, by), kind, title, x[2], f"{y[2]} ({by})")
                break
        else:
            styles = [sorted(t[1] for t in run) for run in (old, again, new)]
            if styles[0] == styles[1] != styles[2]:
                x, y = next(((x, y) for x, y in zip(old, new) if x[1] != y[1]), (old[0], new[0]))
                edits.add(name, ("time style", what, field, x[1], y[1]), kind, title, x[2], y[2])


def compare_writes(name, a, b, n, volatile, edits):
    """Compare what was kept with what was kept, and what was rolled back with what was rolled back."""
    kept = [[s for s in run if not s.undone] for run in (a, b, n)]
    undone = [[s for s in run if s.undone] for run in (a, b, n)]
    if any(undone):
        ka, kb, kn, ua, ub, un = (Counter(sql_label(s.text) for s in run) for run in kept + undone)
        for label in sorted(set(ua) | set(un)):
            if ka[label] != kb[label] or ua[label] != ub[label]:
                continue            # varies by itself
            lost = min(ka[label] - kn[label], un[label] - ua[label])
            saved = min(kn[label] - ka[label], ua[label] - un[label])
            for k, what, source in ((lost, "is now rolled back", 0), (saved, "is no longer rolled back", 2)):
                if k <= 0:
                    continue
                other = kept[2 - source]
                same = lambda s: any(s.matches(o) for o in other)
                pool = [s for s in kept[source] if sql_label(s.text) == label]
                moved = sorted(pool, key=same)[:k]
                was = f"kept: {_rows(moved)}"
                pair = (was, "rolled back") if source == 0 else ("rolled back", was)
                edits.add(name, ("rolled", what, label), "sql", f"{label} {what}", *pair)
                edits.by_key[("sql", "rolled", what, label)].count += k - 1
                old, new = (kept, undone) if source == 0 else (undone, kept)
                for run in (old[0], old[1], new[2]):
                    _take(run, label, k, moved)
    compare_sql(name, *kept, volatile, edits)
    if any(undone):
        inner = Edits()
        inner.ids_move, inner.by_chance, inner.shift = edits.ids_move, edits.by_chance, edits.shift
        compare_sql(name, *undone, volatile, inner)
        edits.merge_undone(inner)


def _take(run, label, k, like):
    """Remove from a run the k statements with this label that are most like the ones given."""
    mine = sorted((s for s in run if sql_label(s.text) == label), key=lambda s: not any(s.matches(o) for o in like))[:k]
    drop = {id(s) for s in mine}
    run[:] = [s for s in run if id(s) not in drop]


def _unmatched(a, n):
    """The statements of each run that the other does not have."""
    rest, pool = [], defaultdict(list)
    for s in n:
        pool[s.text].append(s)
    for s in a:
        hit = next((i for i, o in enumerate(pool[s.text]) if s.matches(o)), None)
        if hit is None:
            rest.append(s)
        else:
            pool[s.text].pop(hit)
    alive = {id(s) for l in pool.values() for s in l}
    return rest, [s for s in n if id(s) in alive]


def compare_sql(name, a, b, n, volatile, edits):
    pairs, _, _ = pair_runs(a, b)
    stable = len(pairs) == len(a) == len(b)
    for x, y in pairs:
        if len(x.params) == len(y.params):
            x.again = {i: q for i, (p, q) in enumerate(zip(x.params, y.params)) if p != q}
            x.wild = set(x.again)
    for s in a:
        s.wild |= volatile.get(s.text, set())
        for i in volatile.get(s.text, ()):
            s.again.pop(i, None)        # a clock or an elapsed time: no part of it says anything
    # 1. drop everything that matches
    rest, new = _unmatched(a, n)
    if not stable and (rest or new):
        # What the second base run did not do either, or did as well, is nothing new
        skipped, extra = ([s for s in l if edits.by_chance(sql_label(s.text))] for l in _unmatched(a, b))
        skipped = {id(s) for s in skipped}
        rest = [s for s in rest if id(s) not in skipped]
        new = _unmatched(extra, new)[1]
        # A read asked again until another program is done: how many times is a matter of speed, and so it is for the other
        # reads of the same loop, those made only when the table is there
        x, y = (Counter(s.text for s in run) for run in (a, b))
        read = lambda s: sql_label(s.text).startswith(_QUIET)
        if any(x[s.text] != y[s.text] and min(x[s.text], y[s.text]) >= 10 for s in {s.text: s for s in a if read(s)}.values()):
            rest = [s for s in rest if not (read(s) and any(s.matches(o) for o in n))]
            new = [s for s in new if not (read(s) and any(o.matches(s) for o in a))]
    # 2. same statement, different values
    pairs, rest, new = align(rest, new, lambda s: s.text)
    for x, y in pairs:
        names = param_names(x.text, len(x.params))
        if len(x.params) != len(y.params):
            rx, ry = _many(x)[0], _many(y)[0]
            if rx != ry:
                show = lambda s, k: describe(s) if k > 1 else f"{k} row{'s' * (k != 1)}"
                edits.add(name, ("rows", x.text), "sql", f"{sql_label(x.text)}: number of rows", show(x, rx), show(y, ry))
            else:
                edits.add(name, ("count", x.text), "sql", f"{sql_label(x.text)}: different number of values",
                          str(len(x.params)), str(len(y.params)))
            continue
        if len(x.params) > 8 and Counter(x.params) == Counter(y.params):
            continue                        # the same rows in another order
        for i, (p, q) in enumerate(zip(x.params, y.params)):
            if edits.ids_move and names[i] == "id" and x.text[:6].upper() != "INSERT" and re.fullmatch(r"\d+ \d+", f"{p} {q}"):
                continue                    # automatic keys shift when an earlier row is added or removed; an INSERT given one chose it
            if p != q and i in x.wild:
                p, q = x.beyond(i, q) or (p, p)
            if p != q and not _jitter(names[i], p, q) and not edits.moved_id(_asked(x.text, i, names), p, q):
                # a named column with the same values is one change whatever the statement's shape
                where = x.text if names[i].startswith("parameter ") else sql_label(x.text)
                edits.add(name, ("value", where, names[i], p, q), "sql", f"{sql_label(x.text)}: {names[i]} has a new value", p, q)
    # 3. same statement, different columns
    pairs, rest, new = align(rest, new, lambda s: sql_columns(s.text)[0])
    for x, y in pairs:
        _edit_sql(name, x, y, edits)
    # 4. same verb and table
    pairs, rest, new = align(rest, new, lambda s: sql_label(s.text))
    for x, y in pairs:
        _edit_sql(name, x, y, edits)
    for what, left in (("no longer runs", rest), ("now also runs", new)):
        for label, k in Counter(sql_label(s.text) for s in left).items():
            s = _rows([s for s in left if sql_label(s.text) == label])
            edits.add(name, (what, label), "sql", f"{label} {what}", *((s, "") if left is rest else ("", s)))
            edits.by_key[("sql", what, label)].count += k - 1


_ENUM = re.compile(r"^<([A-Za-z_]\w*\.\w+): .*>$", re.S)


def _tb(v):
    """A logged traceback by the line that names the exception; an enum by its name."""
    m = _ENUM.match(v)
    if m:
        return m[1]
    if "Traceback (most recent call last)" not in v:
        return v
    lines = [l.strip() for l in re.split(r"\\n|\n", v.strip("'\"")) if l.strip()]
    return f"'… {lines[-1]}'" if lines else v


def _rows(stmts):
    """One statement as `describe` says it; several as the column that tells them apart."""
    if len(stmts) > 1 and len({s.text for s in stmts}) == 1:
        names = param_names(stmts[0].text, len(stmts[0].params))
        if names and not names[0].startswith("parameter "):
            for i, n in enumerate(names):
                vals = [s.params[i] for s in stmts if i < len(s.params)]
                if len(set(vals)) == len(vals):
                    shown = " / ".join(vals[:6]) + (f" and {len(vals) - 6} more" if len(vals) > 6 else "")
                    return f"{len(stmts)} rows: {n}={shown}"
        return f"{len(stmts)} times, e.g. {describe(stmts[0])}"
    return describe(stmts[0])


_HOLE = r"(?:\?|%s|:\w+)"
_COND = re.compile(r"(?<![\w.\"`])([\w.\"`]+) ?(=|<=|>=|<>|!=|<|>| LIKE ) ?" + _HOLE)


def _update(s):
    """`col=value where col<value` for an UPDATE whose placeholders all line up, else None."""
    m = re.match(r"UPDATE \S+ SET (.*?)(?: WHERE (.*))?$", s.text)
    if not m:
        return None
    sets, conds = _COND.findall(m[1]), _COND.findall(m[2] or "")
    holes = lambda t: len(re.findall(_HOLE, t or ""))
    if len(sets) != holes(m[1]) or len(conds) != holes(m[2]) or len(sets) + len(conds) != len(s.params):
        return None
    name = lambda c: _clean(c).split(".")[-1]
    out = ", ".join(f"{name(c)}={p}" for (c, _), p in zip(sets, s.params))
    where = ", ".join(f"{name(c)}{o.strip()}{p}" for (c, o), p in zip(conds, s.params[len(sets):]))
    return out + (f" where {where}" if where else "")


_ROWS = re.compile(r"^'?(\d+) rows'?$")


ROWS = 200      # rows of one executemany recorded in full, as in the recorder


def _many(s):
    """(rows, params of the first row): executemany is recorded as 'N rows' and the values of each row."""
    m = _ROWS.match(s.params[0]) if s.params else None
    if not m:
        return 1, s.params
    n, rest = int(m[1]), s.params[1:]
    width = len(rest) // min(n, ROWS) if n and rest else 0
    return n, rest[:width]


def describe(s):
    """A write as `column=value` pairs when possible, otherwise the statement."""
    n, first = _many(s)
    if n != 1 or first is not s.params:
        one = Sql.__new__(Sql)
        one.text, one.params, one.wild, one.again, one.undone = s.text, first, set(), {}, s.undone
        d = describe(one)
        return d if n == 1 else f"{n} rows, e.g. {d}"
    if s.text.startswith("UPDATE") and _update(s):
        return _update(s)
    if s.text.startswith(("INSERT", "UPDATE")):
        names = param_names(s.text, len(s.params))
        if names and not names[0].startswith("parameter "):
            dull = ("None", "''", "'<uuid>'", "'<hex>'", "<time>", "'<time>'", "UUID('<uuid>')")
            return (", ".join(f"{n}={_tb(p)}" for n, p in zip(names, s.params) if p not in dull)
                    or f"{', '.join(names) if len(names) <= 4 else f'{len(names)} columns'}: all empty or generated")
    if s.text.startswith("DELETE") and s.params:
        names = param_names(s.text, len(s.params))
        if names and not any(n.startswith("parameter ") for n in names):
            return "where " + ", ".join(f"{n}={p}" for n, p in zip(names, s.params))
    return s.text


def _columns_title(labels, gone, came, kept=()):
    """`t: new column b (in INSERT, UPDATE, SELECT)`: what changed first, where it shows after."""
    tables = {c.rsplit(".", 1)[0] for c in list(gone) + list(came) + list(kept) if "." in c}
    table = next(iter(tables)) if len(tables) == 1 else ""
    short = lambda c: c[len(table) + 1:] if table and c.startswith(table + ".") else c
    names = lambda cs: ", ".join(short(c) for c in cs[:6]) + (f" and {len(cs) - 6} more" if len(cs) > 6 else "")
    if gone and not came and 0 < len(kept) < len(gone):      # say what is left: the shorter list
        parts = [f"now writes only {names(list(kept))}; {len(gone)} columns removed"]
    else:
        parts = ([f"new column{'s' * (len(came) > 1)} {names(came)}"] if came else []) + (
            [f"column{'s' * (len(gone) > 1)} removed {names(gone)}"] if gone else [])
    order = {"INSERT": 0, "UPDATE": 1, "DELETE": 2, "SELECT": 3}
    verbs = sorted({l.split()[0] for l in labels}, key=lambda v: (order.get(v, 4), v))
    where = ", ".join(verbs[:3]) + (f" and {len(verbs) - 3} more" if len(verbs) > 3 else "")
    return f"{table + ': ' if table else ''}{'; '.join(parts)} (in {where})"


_HOLES = re.compile(r"\?|%s")


def _cells(s):
    """The rows a simple INSERT or UPDATE writes, as [{column: (value, whether it varies by itself)}]. None if unsure."""
    if len(_HOLES.findall(s.text)) != len(s.params):
        params = None       # named or numbered placeholders: they stay as they are written
    else:
        params = iter([(p, i in s.wild) for i, p in enumerate(s.params)])

    def fill(expr):
        wild = False

        def one(m):
            nonlocal wild
            p, w = next(params)
            wild |= w
            return p
        return (_HOLES.sub(one, expr) if params else expr).strip(), wild

    m = re.match(_INTO + r" \S+ ?\(([^)]*)\) VALUES ?(.*)$", s.text, re.I)
    if m:
        cols, rows = [_clean(c) for c in _split(m[1])], []
        for group in _split(m[2]):
            g = re.match(r"\((.*)\)(?: (?:RETURNING|ON CONFLICT|ON DUPLICATE) .*)?$", group)
            items = _split(g[1]) if g else ()
            if len(items) != len(cols):
                break
            rows.append(dict(zip(cols, map(fill, items))))
        return rows or None
    m = re.match(r"UPDATE \S+ SET (.*?)(?: WHERE .*)?$", s.text, re.I)
    if m:
        items = [i.partition("=") for i in _split(m[1])]
        return [{_clean(c.strip()): fill(v) for c, _, v in items}]
    return None


def _edit_values(name, x, y, edits):
    """Two statements on the same columns whose texts differ: in the values written in them, in how many rows they
    write, or only in the order of the columns."""
    label, rx, ry = sql_label(x.text), _cells(x), _cells(y)
    if not rx or not ry:
        p, q = trim(x.text, y.text, 6)
        edits.add(name, ("shape", label, p, q), "sql", f"{label}: query changed", p, q)
        return
    if len(rx) != len(ry):
        show = lambda r: f"{len(r)} row{'s' * (len(r) != 1)}"
        edits.add(name, ("rows", label, len(rx), len(ry)), "sql", f"{label}: number of rows", show(rx), show(ry))
        return
    for one, two in zip(rx, ry):
        for col, (p, wild) in one.items():
            q = two.get(col, (p,))[0]
            if p != q and not wild and not _jitter(col, p, q) and not edits.moved_id(col, p, q) and not (
                    edits.ids_move and col == "id" and re.fullmatch(r"\d+ \d+", f"{p} {q}")):
                edits.add(name, ("value", label, col, p, q), "sql", f"{label}: {col} has a new value", p, q)


def _edit_sql(name, a, b, edits):
    x, y = a.text, b.text
    sx, cx = sql_columns(x)
    sy, cy = sql_columns(y)
    gone, came = [c for c in cx if c not in cy], [c for c in cy if c not in cx]
    if sx == sy:
        if gone or came:
            key = ("columns", tuple(sorted(gone)), tuple(sorted(came)))
            edits.add(name, key, "sql", "", "")
            e = edits.by_key[("sql",) + key]
            e.labels.add(sql_label(x))
            e.title = _columns_title(e.labels, gone, came, cy if sql_label(x).startswith(("UPDATE", "INSERT")) else ())
        else:
            _edit_values(name, a, b, edits)
        return
    p, q = trim(sx, sy, 6)
    edits.add(name, ("shape", sql_label(x), p, q), "sql", f"{sql_label(x)}: query changed", p, q)


# ------------------------------------------------------------ other effects
def _clean_tree(v):
    if isinstance(v, dict):
        return {str(k): _clean_tree(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean_tree(x) for x in v]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        s = str(v)
        return v if norm(s) == s else norm(s)    # a number gets the same masks as its text
    return norm(v) if isinstance(v, str) else v


_DIGEST = re.compile(r"[0-9a-f]{32,128}")


def _numbered(k):
    """A name without its number, or None where it has none."""
    k = str(k)
    if _DIGEST.fullmatch(k):
        return f"digest of {len(k)}"
    return _NUMBER.sub("#", k) if _NUMBER.search(k) else None


def diff_tree(x, m, y, path=""):
    """Differences between x and y that are not already there between x and m.

    Yields (what, path, before, after) with what in value, gone, came, fewer, more, order.
    """
    if isinstance(x, dict) and isinstance(y, dict):
        if not isinstance(m, dict):
            return
        # Names with a number that is not the same in the two base runs, such as a counter that never restarts, or that
        # are the digest of something that varies
        counted = {_numbered(k) for k in x.keys() ^ m.keys()} - {None}
        for k in list(x) + [k for k in y if k not in x]:
            p = f"{path}.{k}" if path else k
            if counted and k not in x and _numbered(k) in counted:
                continue
            if (k in m) != (k in x):
                continue
            if k not in y:
                yield "gone", p, x[k], None
            elif k not in x:
                yield "came", p, None, y[k]
            else:
                yield from diff_tree(x[k], m[k], y[k], p)
    elif isinstance(x, list) and isinstance(y, list):
        if not isinstance(m, list) or len(m) != len(x):
            return
        p = path + "[]"
        if len(x) == len(y) and all(not list(diff_tree(i, j, k, p)) for i, j, k in zip(x, m, y)):
            return
        wild = {q for i, j in zip(x, m) for _, q, _, _ in diff_tree(i, i, j)}
        sig = lambda v: json.dumps(_drop(v, wild), sort_keys=True, default=str)
        pairs, gone, came = align(list(enumerate(x)), list(enumerate(y)), lambda t: sig(t[1]))
        if not gone and not came:
            if [j for _, (j, _) in pairs] != sorted(j for _, (j, _) in pairs):
                yield "order", path, " / ".join(label(v) for v in x[:4]), " / ".join(label(v) for v in y[:4])
            else:       # what varies in one item is not the same as what varies in the others
                for (i, u), (_, w) in pairs:
                    yield from diff_tree(u, m[i], w, p)
            return
        if len(gone) == len(came) and all(isinstance(v, dict) for v in x + y):
            # the items gained or lost a field: match them on the fields both versions have
            common = set.intersection(*(set(v) for v in x + y))
            p2, g2, c2 = align(list(enumerate(x)), list(enumerate(y)), lambda t: sig({k: t[1][k] for k in common}))
            if common and not g2 and not c2:
                for (i, u), (_, w) in p2:
                    yield from diff_tree(u, m[i], w, p)
                if [j for _, (j, _) in p2] != sorted(j for _, (j, _) in p2):
                    yield "order", path, " / ".join(label(v) for v in x[:4]), " / ".join(label(v) for v in y[:4])
                return
        if len(gone) == len(came):
            for (i, u), (_, w) in zip(gone, came):
                if _named(u) and _named(w) and label(u) != label(w) and label(u) == label(m[i]):
                    yield "replaced", path, label(u), label(w)      # another item, not the same one edited
                else:
                    yield from diff_tree(u, m[i], w, p)
            return
        if gone:
            yield "fewer", path, " / ".join(label(v) for _, v in gone[:4]), str(len(gone))
        if came:
            yield "more", path, str(len(came)), " / ".join(label(v) for _, v in came[:4])
    elif x != y or isinstance(x, (bool, int, float)) and type(x) is not type(y):
        real = _differ(x, m, y)
        if real:
            yield "value", path, *real


_NUMBER = re.compile(r"\d+")


def _drop(v, wild, path=""):
    if isinstance(v, dict):
        return {k: _drop(x, wild, f"{path}.{k}" if path else k) for k, x in v.items()
                if (f"{path}.{k}" if path else k) not in wild}
    if isinstance(v, list):
        return [_drop(x, wild, path + "[]") for x in v]
    return None if path in wild else v


def _named(v):
    return isinstance(v, dict) and any(isinstance(v.get(k), str) and v[k] for k in ("name", "title", "slug", "key"))


def label(v):
    """A short name for a list item."""
    if isinstance(v, dict):
        for k in ("name", "title", "subject", "label", "note", "slug", "email", "key"):
            if isinstance(v.get(k), str) and v[k]:
                return v[k][:60]
        inner = [x for x in v.values() if isinstance(x, dict) and _named(x)]
        if len(inner) == 1:
            return label(inner[0])
        s = json.dumps(v, default=str, ensure_ascii=False)
        if len(s) <= 80:
            return s
        cut = s[:80].rfind(', "')
        return (s[:cut] if cut > 0 else s[:78]) + ", …}"
    return str(v)[:80]


_SEG = re.compile(r"^(\d+|<[\w]+>)$")


class Other:
    def __init__(self, kind, ident, f, thread=0):
        self.kind, self.name, self.thread = kind, norm(ident), thread
        verb, _, path = self.name.partition(" ")
        path = path.split("?")[0]
        self.loose = verb + " " + "/".join("*" if _SEG.match(s) else s for s in path.split("/")) if path else verb
        self.shape = (kind, verb, path.count("/"))
        body = f.get("body")
        if isinstance(body, str) and body[:1] in "{[":
            try:
                f = {**f, "body": json.loads(body)}
            except ValueError:
                pass
        self.tree = _clean_tree(f)
        if kind == "http" and _LOST.match(str(f.get("status"))) and _HERE.match(self.name):
            self.tree["status"] = "raised ConnectionResetError"     # the other side hung up: by which name one learns it is a matter of time


def _same(e):
    return e.kind, e.name, json.dumps(e.tree, sort_keys=True, default=str)


def _from_threads(effects):
    """The kinds of effect that several threads had, so that their order is a matter of chance."""
    threads = defaultdict(set)
    for e in effects:
        threads[e.kind, e.loose].add(e.thread)
    return {k for k, t in threads.items() if len(t) > 1}


def _alike(x, y):
    """How many fields two effects share, counting a field that holds others by the part of them that is the same."""
    if isinstance(x, dict) and isinstance(y, dict):
        keys = x.keys() | y.keys()
        return sum(_alike(x[k], y[k]) for k in keys if k in x and k in y) / len(keys) if keys else 1
    return x == y


def _align_alike(a, b, key):
    """As `align`, but where one side has more of a key than the other, the ones paired are those most alike, in order: an
    email added before another is the new one, not the other with everything changed and the other again."""
    # What an outside server answers says nothing of which call it is
    tree = lambda e: {k: v for k, v in e.tree.items() if k != "status"} if e.kind == "http" and not _HERE.match(e.name) else e.tree
    groups = defaultdict(lambda: ([], []))
    for side, effects in enumerate((a, b)):
        for e in effects:
            groups[key(e)][side].append(e)
    chosen = {}
    for x, y in groups.values():
        few, many = (x, y) if len(x) < len(y) else (y, x)
        if not few or len(few) == len(many):
            continue
        start = 0
        while start < len(few) and tree(few[start]) == tree(many[start]):
            start += 1
        end = 0
        while end < len(few) - start and tree(few[-1 - end]) == tree(many[-1 - end]):
            end += 1
        f, m = few[start:len(few) - end], many[start:len(many) - end]
        if not f or len(f) * len(m) > 40000:
            places = range(len(f))
        else:
            gap = len(m) - len(f)               # the i-th of the few can only go with the i-th to the i+gap-th of the many
            tf, tm = [tree(e) for e in f], [tree(e) for e in m]
            best, take = [0] * (gap + 1), []
            for i in range(len(f) - 1, -1, -1):
                row, took = [0] * (gap + 1), [False] * (gap + 1)
                for g in range(gap, -1, -1):
                    here = _alike(tf[i], tm[i + g]) + best[g]
                    took[g] = g == gap or here >= row[g + 1]
                    row[g] = here if took[g] else row[g + 1]
                best = row
                take.append(took)
            places, g = [], 0
            for i, took in enumerate(reversed(take)):
                while not took[g]:
                    g += 1
                places.append(i + g)
        matched = list(zip(few[:start], many)) + [(f[i], m[j]) for i, j in enumerate(places)] \
            + (list(zip(few[-end:], many[-end:])) if end else [])
        for one, other in matched:
            if few is y:
                one, other = other, one
            chosen[id(one)] = chosen[id(other)] = id(one)
        for e in many:
            chosen.setdefault(id(e), ("alone", id(e)))
    return align(a, b, lambda e: chosen.get(id(e)) or key(e))


def pair_others(a, b):
    p0, mixed = [], _from_threads(a) | _from_threads(b)
    if mixed:       # equal ones first, whatever their place
        p0, ra, rb = align([e for e in a if (e.kind, e.loose) in mixed], [e for e in b if (e.kind, e.loose) in mixed], _same)
        paired = {id(e) for p in p0 for e in p}
        a, b = ([e for e in x if id(e) not in paired] for x in (a, b))
    p1, ra, rb = _align_alike(a, b, lambda e: (e.kind, e.name))
    p2, ra, rb = _align_alike(ra, rb, lambda e: (e.kind, e.loose))
    return p0 + _reordered(p1) + p2, ra, rb


def _reordered(pairs):
    """The same lines of a log in another order are the same: what goes through a set of classes finds them by their address
    in memory. Only when all the lines that differ are there on the other side."""
    apart = defaultdict(list)
    for i, (x, y) in enumerate(pairs):
        if x.kind == "log" and _same(x) != _same(y):
            apart[x.name].append(i)
    for places in apart.values():
        old, new = [pairs[i][0] for i in places], [pairs[i][1] for i in places]
        if Counter(map(_same, old)) == Counter(map(_same, new)):
            for i, pair in zip(places, align(old, new, _same)[0]):
                pairs[i] = pair
    return pairs


def _repeated(effects):
    """By title, what is repeated most and how many times."""
    seen = defaultdict(Counter)
    for e in effects:
        seen[_where(e)][_same(e)] += 1
    return {k: c.most_common(1)[0] for k, c in seen.items()}


def _against_the_clock(a, b, n):
    """What a loop repeats until a time is over, with a wait that the test replaced: identical effects, ten or more in each
    base run and not as many in both, and some on head. How many there are says how fast the machine was."""
    x, y, z = map(_repeated, (a, b, n))
    return {same for k in x.keys() & y.keys() & z.keys() if min(x[k][1], y[k][1]) >= 10 and x[k][1] != y[k][1]
            for same in (x[k][0], z[k][0])}


def compare_others(name, a, b, n, edits):
    mask = {id(x): y for x, y in pair_others(a, b)[0]}
    unstable = [x for x in a if id(x) not in mask]
    if unstable:  # names that are random: pair by position among the same shape
        for x, y in align(unstable, [y for y in b if y not in mask.values()], lambda e: e.shape)[0]:
            mask[id(x)] = y
    pairs, gone, came = pair_others(a, n)
    for x, y in pairs:
        if x.kind == "response" and y.tree.get("credentials") == "none" and _ok(y.tree.get("status")) \
                and str(x.tree.get("status")).startswith("4"):      # an error or a redirect refuses nobody
            edits.opened.setdefault(x.loose, (str(x.tree.get("status")), str(y.tree.get("status"))))
    servers = {}
    for x, y in pairs:
        m = mask.get(id(x))
        # On this machine it is the app itself, or a stand-in made by the tests: its answers are to be compared
        if x.kind == "http" and not _HERE.match(x.name) and m is not None and str(x.tree.get("status")) == str(m.tree.get("status")) != str(y.tree.get("status")) \
                and {k: v for k, v in x.tree.items() if k != "status"} == {k: v for k, v in y.tree.items() if k != "status"}:
            servers[_host(x)] = (str(x.tree.get("status")), str(y.tree.get("status")))
    if servers:     # the code sent the same thing: the server answered differently, and what follows from it is not the code's
        theirs = lambda e: e.kind == "http" and _host(e) in servers
        dropped = sum(theirs(y) for _, y in pairs if str(y.tree.get("status")) != str(_.tree.get("status"))) \
            + sum(map(theirs, gone)) + sum(map(theirs, came))
        pairs = [(x, y) for x, y in pairs if not theirs(x)]
        gone, came = [e for e in gone if not theirs(e)], [e for e in came if not theirs(e)]
        for h, (old, new) in servers.items():
            o = edits.outside.setdefault(h, {"before": old, "after": new, "scenarios": 0, "effects": 0})
            o["scenarios"] += 1
            o["effects"] += dropped
    loops = _against_the_clock(a, b, n)
    if loops:
        gone, came = ([e for e in l if _same(e) not in loops or not edits.by_chance(_where(e))] for l in (gone, came))
    p, gone, came = align(gone, came, lambda e: e.shape)
    for x, y in p:
        if id(x) in mask and mask[id(x)].name != x.name:
            pairs.append((x, y))        # the name itself is random
        else:
            gone.append(x)
            came.append(y)
    for x, y in pairs:
        m = mask.get(id(x))
        if m is not None:
            _edit_tree(name, x, m, y, edits)
    for e in gone:
        if id(e) in mask:
            edits.add(name, ("gone", _where(e)), e.kind, f"{_where(e)} no longer happens", _gist(e))
    for e in came:
        edits.add(name, ("came", _where(e)), e.kind, f"{_where(e)} now also happens", "", _gist(e))


def _ok(status):
    return str(status).isdigit() and 200 <= int(status) < 300


def _host(e):
    return e.name.split(" ", 1)[-1].split("/")[0]


def _gist(e):
    t = e.tree
    if e.kind in ("file", "process"):
        return ""
    if e.kind == "email":
        return f"to {_to(t.get('to'))}: {t.get('subject') or _text(t.get('body'))}"
    if e.kind == "response" and "status" in t:
        return _status_line(t)
    return _text({k: v for k, v in t.items() if v not in (None, "", [], {})}) if t else ""


def _to(v):
    return ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else _text(v)


def _status_line(t):
    """`302 -> /home`, or `200` and what the body says."""
    body = t.get("body")
    shown = "" if body in (None, "", {}, []) else html_text(body) if "html" in str(t.get("type")) and isinstance(body, str) else _body(body)
    return f"{t.get('status')}{' -> ' + t['location'] if t.get('location') else ''} {shown}"[:300].strip()


def _where(x):
    """The title of an effect: an email is named by its recipients and subject."""
    if x.kind == "email" and x.loose == "email":
        to, subject = _to(x.tree.get("to")), x.tree.get("subject")
        return f"email{' to ' + to if to else ''}{f' {json.dumps(subject, ensure_ascii=False)}' if subject else ''}"
    return x.loose


def _is_close(old, new):
    """Two measures in seconds within 10 ms, as for a `timedelta`."""
    try:
        return abs(float(old) - float(new)) <= .01
    except (TypeError, ValueError):
        return False


def _edit_tree(name, x, m, y, edits):
    where = _where(x)
    found = list(diff_tree(x.tree, m.tree, y.tree))
    if any(what == "value" and p == "status" for what, p, _, _ in found):
        # the body follows from the status, so it is only an illustration
        old, new = (_status_line(e.tree) for e in (x, y))
        edits.add(name, ("status", where, x.tree["status"], y.tree["status"]), x.kind, f"{where}: status", old, new)
        return
    fields = defaultdict(list)
    for what, p, old, new in found:
        p = re.sub(r"^body\.?", "", p) or "body"
        if what in ("gone", "came"):
            fields[what].append((p, old if what == "gone" else new))
        elif what == "value" and _jitter(p.split(".")[-1].rstrip("[]"), str(old), str(new)):
            continue
        elif what == "value" and edits.moved_id(p.rstrip("[]"), old, new):
            continue
        elif what == "value" and TIMER.search(x.name) and "." in str(old) + str(new) and _is_close(old, new):
            continue
        elif what == "value":
            page = "html" in str(x.tree.get("type")) or _is_html(old) and _is_html(new)
            if p == "body" and page and isinstance(old, str) and isinstance(new, str) and html_text(old) != html_text(new):
                old, new = html_text(old), html_text(new)
            if isinstance(old, str) and isinstance(new, str) and len(old) + len(new) > 200:
                old, new = trim(old, new, 10)
                key = ("text", old, new)            # the same edit may show up on many pages
            else:
                key = ("value", where, p, _text(old), _text(new))
            edits.add(name, key, x.kind, f"{where}: {p}", _text(old), _text(new))
        elif what == "replaced":
            edits.add(name, ("replaced", where, p, old, new), x.kind, f"{where}: {p}[] item replaced", old, new)
        elif what == "order":
            edits.add(name, ("order", where, p, old, new), x.kind, f"{where}: {p} in another order", old, new)
        elif what == "fewer":
            edits.add(name, ("fewer", where, p, old, new), x.kind, f"{where}: {p} lost {new} item{'s' * (new != '1')}", old, "")
        else:
            edits.add(name, ("more", where, p, old, new), x.kind, f"{where}: {p} gained {old} item{'s' * (old != '1')}", "", new)
    for what, items in fields.items():
        names = list(dict.fromkeys(p for p, _ in items))
        text = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
        v = _text(items[0][1])
        edits.add(name, (what, where, tuple(names)), x.kind, f"{where}: {'field removed' if what == 'gone' else 'new field'} {text}",
                  *((v, "") if what == "gone" else ("", v)))


_HIDDEN = re.compile(r"<(head|script|style|nav|header|footer|noscript|svg)\b.*?</\1\s*>|<!--.*?-->", re.S | re.I)


_MASK = re.compile(r"<(time|timestamp|uuid|token|hex|addr|hash|tmp|random|blob|host|savepoint|n|value|msgid|varies)>")


def _is_html(v):
    return isinstance(v, str) and v.lstrip()[:15].lower().startswith(("<!doctype html", "<html"))


def html_text(v):
    """What a person reads on a page: no head, scripts, navigation or tags."""
    import html as _html
    v = _MASK.sub(lambda m: "\x00" + m[1] + "\x01", v)     # masks such as <time> are not tags
    t = re.sub(r"<[^>]+>", " ", _HIDDEN.sub(" ", v)).replace("\x00", "<").replace("\x01", ">")
    return " ".join(_html.unescape(t).split())


def _body(v):
    return html_text(v) if _is_html(v) else _text(v)


def _text(v):
    return (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str) if v is not None else "null")[:300]


VARIES = "<varies>"
_ID = re.compile(r"[\w-]{16,}|<(?:token|hex|uuid)>")


def _differ(p, again, q):
    """p and q, with `<varies>` where they differ only because p already differs from the second base run there.
    None when they differ nowhere else."""
    if p == again:
        return p, q
    if not all(isinstance(v, str) for v in (p, again, q)):
        return None if type(p) is type(again) is type(q) or None in (p, again, q) else (p, q)
    if all(_ID.fullmatch(v) for v in (p, again, q)):
        return None                     # a random name, whether it happens to hold a dash or a digit or not
    tp, ta, tq = (TOKEN.findall(v) for v in (p, again, q))
    if len(tp) != len(ta):              # a random part of random length: the lines around it still say something
        lines = [_lines(v) for v in (p, again, q)]
        return _differ_lines(*lines) if min(map(len, lines)) > 1 else _differ_ends(tp, ta, tq)
    if len(tp) == len(tq):
        if all(i != j or i == k for i, j, k in zip(tp, ta, tq)):
            return None
        for n, (i, j, k) in enumerate(zip(tp, ta, tq)):
            if i != j and i != k:
                tp[n] = tq[n] = VARIES
        return "".join(tp), "".join(tq)
    # Tokens were added or taken away: what varies can be told apart only before and after them
    for step in (1, -1):
        for n in range(min(len(tp), len(tq))):
            at = n if step == 1 else -1 - n
            if tp[at] != tq[at]:
                if tp[at] in (ta[at], VARIES) or tq[at] == VARIES:
                    break
                tp[at] = tq[at] = VARIES
    return "".join(tp), "".join(tq)


def _lines(text):
    return [l for l in map(str.strip, re.split(r"\n|(?<=>)", text)) if l]


def _differ_ends(tp, ta, tq):
    """One line whose random part changes length ("Kevin Hill logged in", "Mary Ann Smith logged in"): what comes before
    and after that part in both base runs must be in head too, but for a word that may be there by chance."""
    def shared(a, b):
        n = 0
        while n < min(len(a), len(b)) and a[n] == b[n]:
            n += 1
        return n
    for a, b, c in ((tp, ta, tq), (tp[::-1], ta[::-1], tq[::-1])):
        n = shared(a, b)
        if n > 3 and shared(a, c) < n - 2:
            return "".join(tp), "".join(tq)
    return None


def _differ_lines(lp, la, lq):
    """The same for a page. A line that both base runs have, as many times, is fixed, and head must have it as many
    times; a line of head that neither has is a change unless it stands where they differ from each other."""
    from difflib import SequenceMatcher
    cp, ca, cq = Counter(lp), Counter(la), Counter(lq)
    wild = {l for l in cp.keys() | ca.keys() if cp[l] != ca[l]}
    moves = {(i, j): (k, l) for tag, i, j, k, l in SequenceMatcher(None, lp, la).get_opcodes() if tag == "replace"}
    old, new, real = [], [], False
    for tag, i, j, k, l in SequenceMatcher(None, lp, lq).get_opcodes():
        gone, came = lp[i:j], lq[k:l]
        if tag == "equal":
            old += gone
            new += came
            continue
        a, b = moves.get((i, j), (0, 0))
        if j - i == b - a == l - k:         # line by line: a word may have changed next to one that varies
            pairs = [_differ(*t) if t[0] != t[2] else (t[0], t[2]) for t in zip(gone, la[a:b], came)]
            real |= any(t and t[0] != t[1] for t in pairs)
            old += [t[0] if t else VARIES for t in pairs]
            new += [t[1] if t else VARIES for t in pairs]
            continue
        here = any(x in wild for x in lp[max(0, i - 1):j + 1])
        lost = [x for x in gone if x not in wild and cq[x] != cp[x]]
        more = [x for x in came if x not in wild and (cq[x] != cp[x] if x in cp else not here)]
        if lost or more:
            real = True
            old += lost
            new += more
        elif here:
            old.append(VARIES)
            new.append(VARIES)
    return ("\n".join(old), "\n".join(new)) if real else None


def trim(p, q, context):
    """The part that differs, with a little context before it."""
    tp, tq = TOKEN.findall(p), TOKEN.findall(q)
    i = 0
    while i < min(len(tp), len(tq)) and tp[i] == tq[i]:
        i += 1
    j = 0
    while j < min(len(tp), len(tq)) - i and tp[-1 - j] == tq[-1 - j]:
        j += 1
    lo = max(0, i - context)
    while 0 < lo and i - lo < 40 and not tp[lo - 1].isspace():   # start at a whole word
        lo -= 1
    raw = lambda t: "".join(t[lo:len(t) - j + (3 if j > 3 else j)])
    cut = lambda t: re.sub(r"\s+", " ", raw(t)).strip()[:300]
    if cut(tp) == cut(tq):      # they differ only in spaces or line ends: write those out
        esc = lambda t: json.dumps(raw(t), ensure_ascii=False)[1:-1][:300]
        return esc(tp), esc(tq)
    return cut(tp), cut(tq)


_EXC = re.compile(r"^(?:E\s+)?((?:[\w.]+\.)?\w*(?:Error|Exception|Failure|Exit|Interrupt)\b.*)$")


_TREE = re.compile(r"(?<![^\s'\"(])[^\s'\"(]*/pentimenti-[^/\s]+/tree/")


def _reason(error):
    """The line that names the exception, not whatever the assertion printed after it."""
    lines = [l.strip() for l in _TREE.sub("", error).strip().splitlines() if l.strip()]
    told = [l[1:].strip() for l in lines if re.match(r"E\s", l)]       # pytest's own explanation
    if told:
        # the last frame in the project: pytest writes files outside it with an absolute path
        where = [m[1] for m in (re.match(r"^(\S+:\d+): \w+", l) for l in lines) if m and not re.match(r"^(/|[A-Za-z]:[\\/])", m[1])]
        return told[0][:200] + (f" ({where[-1]})" if where else "")
    for l in reversed(lines):
        m = _EXC.match(l)
        if m:
            return m[1][:200]
    return lines[-1][:200] if lines else ""


SECURITY_HEADERS = {"www-authenticate", "access-control-allow-origin", "access-control-allow-credentials",
                    "access-control-allow-methods", "access-control-allow-headers", "content-security-policy",
                    "strict-transport-security", "x-frame-options", "x-content-type-options", "referrer-policy"}
_FLAGS = ("HttpOnly", "Secure")


def _abs_host(url):
    m = re.match(r"^[a-z][a-z0-9+.-]*://([^/?#:]+)", str(url or "").strip("'\""), re.I)
    return m[1].lower() if m else None


def _message(gist):
    """The text of a log line, as the report writes it."""
    m = re.search(r'"(?:message|event)": "((?:[^"\\]|\\.)*)', gist or "")
    return m[1].replace('\\"', '"')[:160] if m else ""


def find_risks(A, B, N, edits, opened):
    """What changes the app's security surface, reaches the outside world in a new way, or fails where the app hides it."""
    out = []

    def add(what, scenarios):
        out.append({"what": what, "scenarios": len(scenarios)})

    for route, (old, new) in sorted(opened.items()):
        add(f"{route}: answers without credentials ({old} -> {new})", {""})
    later = []
    # Where the old test stopped early, what the new one goes on to do is not a change it made.
    late = {k for k, n in N.items() if k in A and not A[k].ok and n.ok}
    for e in edits:
        if not e.scenarios - late:
            continue
        m = re.match(r"^(.*): headers\.set-cookie\.([^\s,]+)$", e.title)
        if m:
            lost = [f for f in _FLAGS if f.lower() in e.before.lower() and f.lower() not in e.after.lower()]
            if lost:
                later.append((1, f"{m[1]}: cookie {m[2]} no longer {', '.join(lost)}", e.scenarios - late))
            continue
        m = re.match(r"^(.*): headers\.([\w-]+)$", e.title)
        if m and m[2] in SECURITY_HEADERS:
            later.append((2, f"{m[1]}: {m[2]} changed: {e.before} -> {e.after}", e.scenarios - late))
            continue
        m = re.match(r"^(.*): field removed (.*)$", e.title)
        if m:
            for f in m[2].split(", "):
                h = f[len("headers."):] if f.startswith("headers.") else None
                if h in SECURITY_HEADERS:
                    later.append((2, f"{m[1]}: no longer sends {h}", e.scenarios - late))
            continue
        m = re.match(r"^(.*): location$", e.title)
        if m and _abs_host(e.after) and _abs_host(e.after) != _abs_host(e.before):
            later.append((3, f"{m[1]}: now redirects to another host: {_abs_host(e.after)}", e.scenarios - late))
            continue
        m = re.match(r"^DELETE (\S+) now also runs$", e.title)
        if m:
            later.append((6, f"now deletes from {m[1]}", e.scenarios - late))
            continue
        m = re.match(r"^(?:error|critical|exception|fatal) ?(.*) now also happens$", e.title) if e.kind == "log" else None
        if m:
            said = _message(e.after)
            later.append((7, f"logs an error it did not log before{': ' + m[1] if m[1] else ''}{': ' + said if said else ''}", e.scenarios - late))
    def hosts(s):
        return {_host(o) for o in s.other if o.kind == "http"} | {
            o.loose.split(" ", 1)[-1] for o in s.other if o.kind == "socket"}

    def rcpts(s):
        got = set()
        for o in s.other:
            if o.kind == "email":
                to = o.tree.get("to")
                got |= {str(r) for r in (to if isinstance(to, list) else [to] if to else [])}
        return got

    def programs(s):
        return {o.loose for o in s.other if o.kind == "process"}

    for order, label, of in ((4, "calls a host it did not call before", hosts), (5, "emails a new recipient", rcpts),
                             (5, "runs a program it did not run before", programs)):
        known = set().union(*(of(s) for s in A.values())) if A else set()
        found = defaultdict(set)
        for k, n in N.items():
            a, b = A.get(k), B.get(k)
            if a is None or b is None or of(a) != of(b):
                continue            # differs between two runs of the same code: not the change's doing
            if not a.ok and n.ok:
                continue            # the old test stopped early: what it would have done is unknown
            for v in of(n) - known:
                found[v].add(k)
        for v in sorted(found):
            later.append((order, f"{label}: {v}", found[v]))
    for _, what, sc in sorted(later, key=lambda t: (t[0], t[1])):
        add(what, sc)
    return out


def _unused_mocks(a, n):
    """A test that now fails because it mocks what the new code no longer calls is not a regression."""
    gone = {o.name for o in a.other if o.kind == "mock"} - {o.name for o in n.other if o.kind == "mock"}
    # `TOTP().verify` says more than `TOTP`, which only builds the mock object
    return sorted(g for g in gone if not any(h != g and h.startswith(g) for h in gone))[:2]


def _rough(A, B):
    """How to tell the effect of one scenario from that of the next when it carries a time or a random value: a function
    that gives what an effect says besides the parameters that differ, more often than not, between the two base runs."""
    pairs, differ = Counter(), Counter()
    for k in A.keys() & B.keys():
        x, y = defaultdict(list), defaultdict(list)
        for d, l in ((x, A[k].sql), (y, B[k].sql)):
            for e in l:
                d[e.text].append(e.params)
        for t in x:
            if len(x[t]) == len(y[t]):
                pairs[t] += len(x[t])
                differ.update((t, i) for p, q in zip(x[t], y[t]) for i, (u, v) in enumerate(zip(p, q)) if u != v)
    return lambda e: (e.text, tuple(p for i, p in enumerate(e.params) if 2 * differ[e.text, i] < max(pairs[e.text], 1))) \
        if isinstance(e, Sql) else (e.kind, e.name, re.sub(r"(?<![0-9a-z])(?=[a-z]*\d)[0-9a-z]{8,}(?![0-9a-z])|\d+", "#", repr(e.tree)))


FAR = 3             # how many scenarios later the work of one may end


def _settle(A, X, rough, known=None):
    """Work left to a thread or to a queue that no test waits for ends in the test that started it or in the next one, by
    chance. Where a scenario has an effect less and the next one more, or the one before it, the effect is put back where the
    first run had it; also when each of several in a row has the last effect of the one before. Returns how many of each,
    for the report to say so, and how far.

    A condition turned around does the same: the email of one test is sent in the next. So on head only what is in
    `known`, seen to move by itself between the two base runs, is put back, and only as far as it went there. A read is,
    as soon as anything moves by itself."""
    moved, far, order = Counter(), {}, [k for k in A if k in X]
    limit = lambda e: FAR if known is None else max(known.get(named(e), 0), isinstance(e, Sql) and named(e).startswith(_QUIET))
    kind = lambda e: e.text if isinstance(e, Sql) else (e.kind, e.name)
    named = lambda e: sql_label(e.text) if isinstance(e, Sql) else _where(e)
    if known is not None and not known:
        return moved, far
    for part in ("sql", "other"):
        off = defaultdict(dict)                     # kind -> scenario -> how many more on X
        for i, k in enumerate(order):
            a, x = (Counter(map(kind, getattr(R[k], part))) for R in (A, X))
            if a != x:
                for t in a.keys() | x.keys():
                    if a[t] != x[t]:
                        off[t][i] = x[t] - a[t]
        off = {t: d for t, d in off.items() if min(d.values()) < 0 < max(d.values())}
        if not off:
            continue
        extra, most = defaultdict(lambda: defaultdict(Counter)), {}     # kind -> what it says -> scenario -> how many more on X
        for i, k in enumerate(order):
            for R, one in ((A, -1), (X, 1)):
                for e in getattr(R[k], part):
                    t = kind(e)
                    if t in off:
                        if t not in most:
                            most[t] = limit(e)
                        if most[t]:
                            extra[t][rough(e)][i] += one
        for t, said in extra.items():
            steps = []                              # (first scenario, last, what, how many cross each border: > 0 when late)
            for what, at in said.items():
                since, total, cross = None, 0, {}
                for i in sorted(i for i in at if at[i]):
                    if since is not None and i - since > most[t]:
                        since, total, cross = None, 0, {}
                    if total:
                        cross.update((j, -total) for j in range(last, i))
                    since, last, total = i if since is None else since, i, total + at[i]
                    if not total:
                        steps.append((since, i, what, cross))
                        since, cross = None, {}
            steps.sort(key=lambda s: s[:2])
            groups = []
            for s in steps:                         # those that touch are judged together
                if groups and s[0] <= max(x[1] for x in groups[-1]):
                    groups[-1].append(s)
                else:
                    groups.append([s])
            for g in groups:
                gain = Counter()
                for *_, cross in g:
                    for j, n in cross.items():
                        gain[j] += n
                        gain[j + 1] -= n
                # With a counter in it, the effect of one scenario can look the same as that of the next
                if sum(abs(off[t].get(i, 0) + n) for i, n in gain.items()) >= sum(abs(off[t].get(i, 0)) for i in gain):
                    continue
                for *_, what, cross in g:
                    for late in (True, False):
                        for j in sorted((j for j, n in cross.items() if (n > 0) == late), reverse=late):
                            here, there = getattr(X[order[j]], part), getattr(X[order[j + 1]], part)
                            take, give = (there, here) if late else (here, there)
                            found = [i for i, e in enumerate(take) if kind(e) == t and rough(e) == what]
                            found = found[:cross[j]] if late else found[cross[j]:]
                            got = [take[i] for i in found]
                            for i in reversed(found):
                                del take[i]
                            give[len(give) if late else 0:0] = got      # late, it goes last; early, first
                            moved.update(map(named, got))
                            for e in got:
                                far[named(e)] = max(far.get(named(e), 0), max(x[1] - x[0] for x in g if x[2] == what))
    return moved, far


def _by_chance(A, B, N):
    """Whether what a label names runs more or fewer times by chance, as a function of the label.

    A test that creates a random number of rows gives other counts with another seed. Head has the seed of the first base
    run, so there it gives the same counts, and any difference is the code's. A cache that lasts a second gives other counts
    at every run. So, in the scenarios where the two base runs differ: does head agree with the first? It does in all of
    them on Mealie, in less than half on datasette. All labels together say which kind of suite it is, those seen to
    differ in eight scenarios or more if there are any: a name with a random part differs once, whatever the kind. Then
    one label is the exception only if it says so itself; a change in the code makes head disagree here and there."""
    differ, agree = Counter(), Counter()
    count = lambda s: Counter([sql_label(q.text) for q in s.sql] + [_where(o) for o in s.other])
    for name, a in A.items():
        if name in B and name in N:
            x, y = count(a), count(B[name])
            if x != y:
                z = count(N[name])
                for l in x.keys() | y.keys():
                    if x[l] != y[l]:
                        differ[l] += 1
                        agree[l] += x[l] == z[l]
    often = {l for l, n in differ.items() if n >= 8} or set(differ)
    total = sum(differ[l] for l in often)
    seeded = total >= 8 and sum(agree[l] for l in often) >= .85 * total
    if seeded:
        return lambda l: agree[l] < .5 * differ[l]
    return lambda l: differ[l] < 8 or agree[l] < .85 * differ[l]


def _wavering(A, B):
    """In how many scenarios each statement runs more or fewer times in one base run than in the other."""
    out = Counter()
    for name, a in A.items():
        if name in B:
            x, y = (Counter(sql_label(q.text) for q in s.sql) for s in (a, B[name]))
            out.update(l for l in x.keys() | y.keys() if x[l] != y[l])
    return out


def _drop_restless(waver, edits, by_chance):
    """Reads that run more or fewer times by themselves: a cache that lasts a second, a connection for each thread.
    Where that happens in two scenarios or more, that it happens in up to twice as many on head says nothing. Returns them, with in how
    many scenarios the two base runs differ, for the report to say so."""
    keys = [k for k, e in edits.by_key.items() if k[:1] == ("sql",) and k[1] in ("no longer runs", "now also runs") and e.is_read]
    out = {}
    for k in keys:
        if waver[k[2]] >= 2 and by_chance(k[2]) and len(edits.by_key[k].scenarios) <= 2 * waver[k[2]]:
            del edits.by_key[k]
            out[k[2]] = waver[k[2]]
    return out


def _drop_restless_logs(A, B, N, rough, by_chance):
    """The same for the lines of a log, each told by its text without numbers and random values: what a task writes at
    moments of its own. They are left out of all the runs, unless head agrees with the first run, whose seed it has, wherever
    the two old ones differ. Returns by the name of the log in how many scenarios they varied."""
    lines = lambda s: Counter(rough(e) for e in s.other if e.kind == "log")
    between, agree, now, label = Counter(), Counter(), Counter(), {}
    for k, a in A.items():
        if k in B and k in N and a.other + B[k].other + N[k].other:
            x, y, z = map(lines, (a, B[k], N[k]))
            vary = [l for l in x.keys() | y.keys() if x[l] != y[l]]
            between.update(vary)
            agree.update(l for l in vary if x[l] == z[l])
            now.update(l for l in x.keys() | z.keys() if x[l] != z[l])
    drop = {l for l, n in now.items() if between[l] >= 2 and n <= 2 * between[l] and agree[l] < between[l]}
    if drop:
        label = {rough(e): _where(e) for R in (A, B) for s in R.values() for e in s.other if e.kind == "log"}
        drop = {l for l in drop if by_chance(label[l])}
    out = Counter()
    for l in drop:
        out[label[l]] = max(out[label[l]], between[l])
    for s in (s for R in (A, B, N) for s in R.values()) if drop else ():
        s.other = [e for e in s.other if e.kind != "log" or rough(e) not in drop]
    return dict(out)


def _uneven(A, B):
    """What happens more or fewer times in one base run than in the other, wherever that is."""
    count = lambda s: Counter([sql_label(q.text) for q in s.sql] + [_where(o) for o in s.other])
    out = set()
    for name, a in A.items():
        if name in B:
            x, y = count(a), count(B[name])
            out.update(l for l in x.keys() | y.keys() if x[l] != y[l])
    return out


def _about(title, labels):
    return title.startswith(tuple(l + end for l in labels for end in (" ", ":")))


_BYTES = re.compile(r"\b(\d+)(?= ?bytes\b)")


def _a_few_bytes(e):
    """Whether only a size said in words changed, and by 3 bytes at most: a time inside, such as `1798538425.12`, is now and
    then written with a digit less."""
    p, q = str(e.before), str(e.after)
    a, b = _BYTES.findall(p), _BYTES.findall(q)
    return p != q and _BYTES.sub("", p) == _BYTES.sub("", q) and all(abs(int(x) - int(y)) <= 3 for x, y in zip(a, b))


def _doubtful(edits, uneven):
    """The labels of what changed, reads aside, though it can vary by itself: a second run of head tells."""
    edits = [e for e in edits if not e.is_read]
    return sorted({l for l in uneven if any(_about(e.title, [l]) for e in edits)} | {e.title.rpartition(":")[0] or e.title for e in edits if _a_few_bytes(e)})


def _keep_repeated(edits, other, about=None):
    """Leave only the changes seen in a second run of head too, scenario by scenario, or only those about some labels.
    Returns the titles of the others, with in how many scenarios each was seen once."""
    seen, once = {(e.title, s) for e in other["edits"] for s in e.scenarios}, Counter()
    for key, e in list(edits.by_key.items()):
        if about is not None and not _about(e.title, about):
            continue
        gone = {s for s in e.scenarios if (e.title, s) not in seen}
        if gone:
            once[e.title] += len(gone)
            e.scenarios -= gone
            e.count = max(e.count - len(gone), len(e.scenarios))
            if not e.scenarios:
                del edits.by_key[key]
            elif e.shown_in in gone:
                e.shown_in = min(e.scenarios)
    edits.opened = {k: v for k, v in edits.opened.items() if k in other["opened_how"]}
    return dict(once)


def _id_shifts(A, N):
    """For each scenario, by how much an automatic id may have moved back and forward: the rows that head inserted in one
    table less and more than base, up to there. Only where rows leave a mark on the ids of later scenarios: MySQL, MariaDB,
    and SQLite when the test's writes are not undone by a rollback. PostgreSQL's sequences are pinned."""
    if not any(s.ids_grow for s in (*A.values(), *N.values())):
        return {}
    rows = lambda s: Counter(sql_label(q.text) for q in s.sql if s.ids_grow and q.text[:6].upper() == "INSERT")
    less, more, out = Counter(), Counter(), {}
    for k, a in A.items():
        if k not in N:
            less += rows(a)
    for k, n in N.items():
        old, new = rows(A[k]) if k in A else Counter(), rows(n)
        less += old - new
        more += new - old
        out[k] = (max(less.values(), default=0), max(more.values(), default=0))
    return out


def _set_aside(edits, rules):
    """The changes that the project asked not to count, by rule, and the others. A test that now fails is never one."""
    kept, out = [], []
    for e in edits:
        rule = next((r for r in rules if _matches(r["where"], e.title)), None)
        if rule is None:
            kept.append(e)
            continue
        got = next((x for x in out if x["where"] == rule["where"]), None)
        if got is None:
            out.append(got := dict(rule, titles=[], scenarios=set()))
        got["titles"].append(e.title)
        got["scenarios"] |= e.scenarios
    return kept, [dict(x, titles=sorted(set(x["titles"])), scenarios=sorted(x["scenarios"])) for x in out]


def compare(base, again, head, repeat=None, ignore=(), about=None):
    """Each argument maps scenario name to its raw record. Returns the report data. `repeat` is a second run of head:
    a change that it does not show too is set aside, or only one about the labels in `about`. `ignore` holds the project's
    own rules, each with `where` and `why`. `doubtful` in the result says for what a second run of head is worth it."""
    other = compare(base, again, repeat) if repeat else None
    polled = _asked_until_ready(base, again)
    A, B, N = ({k: Scenario(v, polled) for k, v in d.items()} for d in (base, again, head))
    _mask_serials(A, B, N)
    waver = _wavering(A, B)
    by_chance = _by_chance(A, B, N)
    rough, uneven = _rough(A, B), _uneven(A, B)
    moved, _ = _settle(A, N, rough, {l: n for l, n in _settle(A, B, rough)[1].items() if by_chance(l)})
    quiet = _drop_restless_logs(A, B, N, rough, by_chance)
    volatile, edits = learn_volatile(A, B, N), Edits()
    edits.by_chance, shifts = by_chance, _id_shifts(A, N)
    broken, fixed, missing, fixed_why, mock_gone = [], [], [], {}, {}
    inserts = lambda s: Counter(sql_label(q.text) for q in s.sql if q.text[:6].upper() == "INSERT")
    edits.ids_move = set(A) != set(N) or any(a.ok != N[k].ok or inserts(a) != inserts(N[k]) for k, a in A.items())
    # pytest records a file that does not import as a failed scenario named after the file
    uncollected = {k: _reason(a.error) for k, a in A.items()
                   if "::" not in k and not a.ok and k not in N and any(m.startswith(k + "::") for m in N)}
    for name, a in A.items():
        n = N.get(name)
        if name in uncollected:
            continue
        if n is None:
            missing.append(name)
            continue
        if a.ok and not n.ok:
            broken.append((name, _reason(n.error)))
            if _unused_mocks(a, n):
                mock_gone[name] = _unused_mocks(a, n)
        elif n.ok and not a.ok:
            fixed.append(name)
            fixed_why[name] = _reason(a.error)
        b = B.get(name)
        if b is None:
            continue
        edits.shift = shifts.get(name, (0, 0))
        compare_writes(name, a.sql, b.sql, n.sql, volatile, edits)
        compare_others(name, a.other, b.other, n.other, edits)
        compare_masked(name, a, b, n, edits)
    restless = {**_drop_restless(waver, edits, by_chance), **quiet}
    once = _keep_repeated(edits, other, about) if other else {}
    every = edits.list()
    kept, ignored = _set_aside(every, ignore)
    touched = {s for e in kept for s in e.scenarios}
    # Scenarios that ran on head only, or that now pass, went further than on base: they can leave data
    # behind for the ones after them, when they share a database.
    order = {k: i for i, k in enumerate(N)}
    further = {k for k in N if k not in A} | set(fixed)
    first = min((order[k] for k in further if k in order), default=None)
    # what follows from the code, not from the data: the shape of a response, a statement or call that now runs
    shape = re.compile(r": (new field|field removed|new column) | (now also|no longer) (runs|happens)$")
    after = [] if first is None else list(dict.fromkeys(
        e.title for e in kept if not e.is_read and not shape.search(e.title) and e.scenarios - further
        and min(order.get(s, -1) for s in e.scenarios - further) > first))
    risks = find_risks(A, B, N, every, edits.opened)
    return dict(scenarios=len(A) - len(uncollected), effects=sum(a.size for a in A.values()), changed=len(touched),
                broken=broken, mock_gone=mock_gone, doubtful=_doubtful(kept, filter(by_chance, uneven)), after_further=after, further=len(further), uncollected=uncollected,
                head_only=sorted(k for k in N if k not in A), fixed=fixed, fixed_why=fixed_why, missing=missing, edits=kept, ignored=ignored, outside=edits.outside, restless=restless, once=once,
                moved={k: n for k, n in moved.items() if not (k in waver and k.startswith(_QUIET))},      # those are in restless
                opened=sorted(edits.opened), opened_how=edits.opened, risks=risks,
                expectations=check_expectations(A, N, every, broken, fixed, missing, {id(e) for e in every} - {id(e) for e in kept}))


def _titles(edits, most=4):
    """Distinct titles, most important first (writes and effects before reads), with a count when repeated."""
    seen = Counter(e.title for e in edits)
    order = list(dict.fromkeys(e.title for e in sorted(edits, key=lambda e: e.is_read)))
    out = [t + (f" ({seen[t]})" if seen[t] > 1 else "") for t in order[:most]]
    return ", ".join(out) + (f" and {len(order) - most} more" if len(order) > most else "")


def _matches(where, title):
    """`where` is a piece of the title, case ignored; `*` stands for any one path segment, as in the report."""
    rx = ".*?".join(re.escape(p) for p in where.split("*")).replace(".*?", "[^/\\s]*")
    return re.search(rx, title, re.I) is not None


def _names(sc):
    """What a scenario did, by the names the report gives effects, to tell whether `where` names any of it."""
    return {_where(o) for o in sc.other} | {o.name for o in sc.other} | {sql_label(q.text) for q in sc.sql} | \
        {q.text for q in sc.sql}


def check_expectations(A, N, edits, broken, fixed, missing, aside=frozenset()):
    """Each declared expectation against what was observed. Facts only: changed or not, and where. The changes in `aside`,
    which a rule of the project ignores, can meet a declared change and do not break a declared `same`."""
    out = []
    order = list(A)                                     # the order the scenarios ran in
    writers = {s for e in edits if not e.is_read for s in e.scenarios}
    for name in sorted(set(A) | set(N)):
        x = (N.get(name) or A.get(name)).expect
        if not x or x.get("what") not in ("change", "same"):
            continue
        where = (x.get("where") or "").lower()
        # A read has no outside effect: it counts only when `where` names it.
        mine = [e for e in edits if name in e.scenarios and (not e.is_read or where)]
        if x["what"] == "same":
            mine = [e for e in mine if id(e) not in aside]
        hits = [e for e in mine if _matches(where, e.title)] if where else mine
        status = name in {b for b, _ in broken} or name in fixed
        if name in missing or name not in A:
            ok, detail = False, "the scenario did not run on both versions"
        elif not A[name].ok and not N[name].ok and not hits:
            ok, detail = False, f"not checked: the scenario fails on both versions ({_reason(N[name].error)})"
        elif x["what"] == "change":
            ok = bool(hits) or (status and not where)
            detail = (f"{len(hits)} change{'s' * (len(hits) != 1)} observed"
                      if ok else "expected a change" + (f" matching {x['where']!r}" if where else "") + ", none observed"
                      + (f" (other changes: {_titles(mine)})" if mine and where else ""))
        elif where and not hits and not status and not any(_matches(where, t) for t in _names(A[name]) | _names(N[name])):
            ok, detail = False, f"not checked: nothing matching {x['where']!r} happened on either version"
        else:
            ok = not hits and not status
            detail = "no change observed" if ok else (
                "expected no change, but: " + _titles(hits) if hits else "expected no change, but the result changed")
            before = [s for s in order[:order.index(name)] if s in writers] if name in order else []
            if not ok and before:
                more = f" and {len(before) - 2} more" if len(before) > 2 else ""
                detail += (f". Note: an earlier scenario changed what it writes ({', '.join(before[:2])}{more}): "
                           "if they share data, as with fixtures kept across tests, the change may come from there")
        out.append(dict(scenario=name, what=x["what"], where=x.get("where"), ok=ok, detail=detail))
    return out
