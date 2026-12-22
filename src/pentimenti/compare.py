"""Compares the effects of one scenario in three runs: base, base again, head.

What differs between the two base runs changes by itself and is never reported.
"""
import difflib
import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from dataclasses import dataclass, field

from .normalize import norm

TOKEN = re.compile(r"\w+|\W")


# Statements that leave nothing behind by themselves. What a rollback undoes is said of the write it undoes.
_QUIET = ("SELECT", "SAVEPOINT", "RELEASE", "PRAGMA", "BEGIN", "START TRANSACTION", "COMMIT", "ROLLBACK")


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
                    count=self.count, scenarios=sorted(self.scenarios), shown_in=self.shown_in,
                    values_differ_between_scenarios=self.varies)


class Edits:
    """Changes grouped across scenarios. A group's before and after hold for every scenario in it."""

    def __init__(self):
        self.by_key = {}
        self.outside = {}       # host -> what it answered on base and on head, to the same request
        self.opened = {}        # route -> (status on base, on head): refused before, answered now, with no credentials

    def add(self, scenario, key, kind, title, before="", after=""):
        e = self.by_key.setdefault((kind,) + key, Edit(kind, title, before, after, shown_in=scenario))
        if (before, after) != (e.before, e.after):
            e.varies = True
        e.scenarios.add(scenario)
        e.count += 1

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


def sql_text(s):
    return _returning(_ddl(_IN.sub("IN (...)", re.sub(r"\s+", " ", norm(s)).strip())))


def sql_label(s):
    verb = (_VERB.match(s) or [0, "SQL"])[1].upper()
    t = _TABLE.search(s)
    if t:
        return f"{verb} {t[1]}"
    s = " ".join(s.split())                     # no table: the statement is short enough to name itself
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
    m = re.match(r"(SELECT (?:DISTINCT )?)(.*?)( FROM .*)$", s)
    if m:
        return m[1] + "..." + m[3], tuple(_clean(c) for c in _split(m[2]))
    m = re.match(r"(INSERT INTO (\S+) \()([^)]*)\) VALUES .*?( RETURNING .*| ON CONFLICT.*)?$", s)
    if m:
        t = _clean(m[2])
        return m[1] + "..." + (m[4] or ""), tuple(f"{t}.{_clean(c)}" for c in _split(m[3]))
    m = re.match(r"(UPDATE (\S+) SET )(.*?)( WHERE .*)?$", s)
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


def param_names(text, n):
    """Names for the parameters of a simple INSERT or UPDATE, when they line up."""
    m = re.match(r"INSERT INTO \S+ \(([^)]*)\) VALUES ((?:\([^()]*\)(?:, ?)?)+)", text)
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


ELAPSED = re.compile(r"duration|elapsed|latency|took|_ms$|millis|time", re.I)
MEASURED = re.compile(r"duration|elapsed|latency|took|_ms$|millis", re.I)


_TD = re.compile(r"^datetime\.timedelta\(((?:\w+=-?\d+(?:, )?)*|0)\)$")
_HMS = re.compile(r"^(?:(-?\d+) (?:days?, )?)?(\d+):(\d\d):(\d\d(?:\.\d{1,6})?)$")     # str() of a timedelta, or Django's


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
    except ValueError:
        return False
    return bool(MEASURED.search(name)) and abs(a - b) <= 0.01 * max(abs(a), abs(b))


CLOCKY = re.compile(r"^(<time>|<timestamp>|-?\d+(\.\d+)?|datetime\.timedelta\(.*\))$")


class Sql:
    """One executed statement, normalised."""
    __slots__ = ("text", "params", "wild", "undone")

    def __init__(self, f):
        self.text = sql_text(f["text"])
        self.params = [norm(str(p)) for p in f["params"]]
        if f.get("spans"):          # microseconds, where the database has no type for a duration
            spans = {(c, str(v)) for c, v in f["spans"]}
            self.params = [repr(timedelta(microseconds=int(raw))) if (c, str(raw)) in spans else p
                           for c, raw, p in zip(param_names(self.text, len(self.params)), f["params"], self.params)]
        self.wild = set()
        self.undone = bool(f.get("undone"))

    def matches(self, o):
        return self.text == o.text and len(self.params) == len(o.params) and all(
            i in self.wild or p == q for i, (p, q) in enumerate(zip(self.params, o.params)))


def _each_row(s):
    """A statement run for several rows (executemany) as one statement per row, so that the same rows
    written in other batches compare equal. Only when every row was recorded (up to 20)."""
    n, first = _many(s)
    if n == 1 and first is s.params:
        return [s]
    rest = s.params[1:]
    width = len(first)
    if n > 20 or not width or len(rest) != n * width:
        return [s]
    out = []
    for i in range(n):
        one = Sql.__new__(Sql)
        one.text, one.params, one.wild, one.undone = s.text, rest[i * width:(i + 1) * width], set(), s.undone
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


def learn_volatile(base, again):
    """SQL parameters that hold a clock or an elapsed time: volatile for that statement everywhere."""
    seen, out = Counter(), defaultdict(set)
    for name, a in base.items():
        b = again.get(name)
        if b is None or len(a.sql) != len(b.sql):
            continue
        for x, y in zip(a.sql, b.sql):
            if x.text == y.text and len(x.params) == len(y.params):
                for i, (p, q) in enumerate(zip(x.params, y.params)):
                    if p != q and CLOCKY.match(p) and CLOCKY.match(q):
                        seen[x.text, i] += 1
                        if "." in p + q or seen[x.text, i] == 3 or ELAPSED.search(param_names(x.text, len(x.params))[i]):
                            out[x.text].add(i)
    return out


class Scenario:
    def __init__(self, raw):
        self.ok, self.error = raw["ok"], raw.get("error", "")
        self.sql = [q for k, _, f in raw["effects"] if k == "sql" for q in _each_row(Sql(f))]
        # A file event says only that a file was written or removed: how many times is not behaviour
        # (a log opened to create it, then by its handler, depends on which parallel worker came first).
        files = set()
        self.other = [Other(k, i, f) for k, i, f in raw["effects"] if k != "sql"
                      and not (k == "file" and (i in files or files.add(i)))]
        self.size = len(raw["effects"])
        self.expect = raw.get("expect")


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
        compare_sql(name, *undone, volatile, inner)
        edits.merge_undone(inner)


def _take(run, label, k, like):
    """Remove from a run the k statements with this label that are most like the ones given."""
    mine = sorted((s for s in run if sql_label(s.text) == label), key=lambda s: not any(s.matches(o) for o in like))[:k]
    drop = {id(s) for s in mine}
    run[:] = [s for s in run if id(s) not in drop]


def compare_sql(name, a, b, n, volatile, edits):
    pairs, _, _ = align(a, b, lambda s: s.text)
    stable = len(pairs) == len(a) == len(b)
    for x, y in pairs:
        if len(x.params) == len(y.params):
            x.wild = {i for i, (p, q) in enumerate(zip(x.params, y.params)) if p != q}
    for s in a:
        s.wild |= volatile.get(s.text, set())
    # 1. drop everything that matches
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
    new = [s for s in n if id(s) in alive]
    if not stable and (rest or new):
        # The number of statements changes by itself: only the exact same seed is comparable.
        if Counter(s.text for s in a) == Counter(s.text for s in n):
            return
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
            if names[i] == "id" and re.fullmatch(r"\d+ \d+", f"{p} {q}"):
                continue                    # automatic keys shift when an earlier row is added or removed
            if p != q and i not in x.wild and not _jitter(names[i], p, q):
                # a named column with the same values is one change whatever the statement's shape
                where = x.text if names[i].startswith("parameter ") else sql_label(x.text)
                edits.add(name, ("value", where, names[i], p, q), "sql", f"{sql_label(x.text)}: {names[i]} has a new value", p, q)
    # 3. same statement, different columns
    pairs, rest, new = align(rest, new, lambda s: sql_columns(s.text)[0])
    for x, y in pairs:
        _edit_sql(name, x.text, y.text, edits)
    # 4. same verb and table
    pairs, rest, new = align(rest, new, lambda s: sql_label(s.text))
    for x, y in pairs:
        _edit_sql(name, x.text, y.text, edits)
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
_COND = re.compile(r"([\w.\"`]+) ?(=|<=|>=|<>|!=|<|>| LIKE ) ?" + _HOLE)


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


def _many(s):
    """(rows, params of the first row): executemany is recorded as 'N rows' and the values of each row."""
    m = _ROWS.match(s.params[0]) if s.params else None
    if not m:
        return 1, s.params
    n, rest = int(m[1]), s.params[1:]
    width = len(rest) // min(n, 20) if n and rest else 0
    return n, rest[:width]


def describe(s):
    """A write as `column=value` pairs when possible, otherwise the statement."""
    n, first = _many(s)
    if n != 1 or first is not s.params:
        one = Sql.__new__(Sql)
        one.text, one.params, one.wild, one.undone = s.text, first, set(), s.undone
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


def _edit_sql(name, x, y, edits):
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
        return  # same columns in another order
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


def diff_tree(x, m, y, path=""):
    """Differences between x and y that are not already there between x and m.

    Yields (what, path, before, after) with what in value, gone, came, fewer, more, order.
    """
    if isinstance(x, dict) and isinstance(y, dict):
        if not isinstance(m, dict):
            return
        for k in list(x) + [k for k in y if k not in x]:
            p = f"{path}.{k}" if path else k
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
    elif x != y and not _masked(x, m, y):
        yield "value", path, x, y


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
    def __init__(self, kind, ident, f):
        self.kind, self.name = kind, norm(ident)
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


def pair_others(a, b):
    p1, ra, rb = align(a, b, lambda e: (e.kind, e.name))
    p2, ra, rb = align(ra, rb, lambda e: (e.kind, e.loose))
    return p1 + p2, ra, rb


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
        if x.kind == "http" and m is not None and str(x.tree.get("status")) == str(m.tree.get("status")) != str(y.tree.get("status")) \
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


_MASK = re.compile(r"<(time|timestamp|uuid|token|hex|addr|hash|tmp|random|blob|host|savepoint|n|value|msgid)>")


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


def _masked(p, again, q):
    """True when p and q differ only where p already differs from the second base run."""
    if p == again:
        return False
    if not all(isinstance(v, str) for v in (p, again, q)):
        return type(p) is type(again) is type(q) or None in (p, again, q)
    tp, ta, tq = (TOKEN.findall(v) for v in (p, again, q))
    if len(tp) != len(ta):
        return True                     # the length itself is random
    return len(tp) == len(tq) and all(i != j or i == k for i, j, k in zip(tp, ta, tq))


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


_TREE = re.compile(r"[^\s'\"(]*/pentimenti-[^/\s]+/tree/")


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


def find_risks(A, B, N, edits, opened):
    """What changes the app's security surface or reaches the outside world in a new way."""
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
    def hosts(s):
        return {_host(o) for o in s.other if o.kind == "http"}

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


def compare(base, again, head):
    """Each argument maps scenario name to its raw record. Returns the report data."""
    A, B, N = ({k: Scenario(v) for k, v in d.items()} for d in (base, again, head))
    volatile, edits = learn_volatile(A, B), Edits()
    broken, fixed, missing, fixed_why, mock_gone = [], [], [], {}, {}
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
        compare_writes(name, a.sql, b.sql, n.sql, volatile, edits)
        compare_others(name, a.other, b.other, n.other, edits)
    touched = {s for e in edits.by_key.values() for s in e.scenarios}
    # Scenarios that ran on head only, or that now pass, went further than on base: they can leave data
    # behind for the ones after them, when they share a database.
    order = {k: i for i, k in enumerate(N)}
    further = {k for k in N if k not in A} | set(fixed)
    first = min((order[k] for k in further if k in order), default=None)
    # what follows from the code, not from the data: the shape of a response, a statement or call that now runs
    shape = re.compile(r": (new field|field removed|new column) | (now also|no longer) (runs|happens)$")
    after = [] if first is None else list(dict.fromkeys(
        e.title for e in edits.list() if not e.is_read and not shape.search(e.title) and e.scenarios - further
        and min(order.get(s, -1) for s in e.scenarios - further) > first))
    risks = find_risks(A, B, N, edits.list(), edits.opened)
    return dict(scenarios=len(A) - len(uncollected), effects=sum(a.size for a in A.values()), changed=len(touched),
                broken=broken, mock_gone=mock_gone, after_further=after, further=len(further), uncollected=uncollected,
                head_only=sorted(k for k in N if k not in A), fixed=fixed, fixed_why=fixed_why, missing=missing, edits=edits.list(), outside=edits.outside,
                opened=sorted(edits.opened), opened_how=edits.opened, risks=risks,
                expectations=check_expectations(A, N, edits.list(), broken, fixed, missing))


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


def check_expectations(A, N, edits, broken, fixed, missing):
    """Each declared expectation against what was observed. Facts only: changed or not, and where."""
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
