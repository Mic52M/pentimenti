"""What does the comparison miss? Alters one effect at a time in real recordings and asks whether the report says so.

    python tools/altered_recordings.py FOLDER [--each 200] [--seed 1] [--only NAME] [--part 1/3] [--show 5]

FOLDER holds run0, run1 and run2, three runs of the same code, as `pentimenti HEAD HEAD --all-tests
--keep-recordings FOLDER` saves them. Nothing runs again, so thousands of changes take minutes: an email
that is no longer sent, a row written with another value, a field gone from a response. This tests the comparison
and the masking only. tools/missed_changes.py edits the code and tests the recording too, a few edits per hour.

Several scenarios are altered at once, never two in a row. What the comparison leaves out can depend on how many
scenarios differ: with --each 1 and several seeds every change is alone, as in a small commit. Each is one of these:

    reported    the report has a change in that scenario
    varies      the altered value already differs between the two base runs, so nothing can be said about it
    silent      the report says nothing: a known limit, or a defect
"""
import argparse
import copy
import glob
import json
import os
import random
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from pentimenti.compare import compare  # noqa: E402

WRITE = re.compile(r"\s*(INSERT|UPDATE|DELETE)\b", re.I)
READ = re.compile(r"\s*SELECT\b", re.I)
WORD = re.compile(r"(?<![\w<&%-])[A-Za-z]{4,15}(?![\w>;-])")


def load(folder):
    out = {}
    for p in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
        with open(p, encoding="utf8") as f:
            for r in map(json.loads, f):
                out[r["scenario"]] = r
    return out


def other_value(v, rnd):
    """A value of the same type that is not v, as a small mistake in the code would give."""
    if isinstance(v, bool):
        return not v
    if isinstance(v, (int, float)):
        return v + 1
    if v is None:
        return "altered"
    if not isinstance(v, str):
        return None
    if re.fullmatch(r"-?\d{1,9}", v):
        return str(int(v) + 1)
    words = list(WORD.finditer(v))
    if words:
        m = rnd.choice(words)
        return v[:m.start()] + "altered" + v[m.end():]
    return "altered" if v != "altered" else "changed"


def leaves(v, path=()):
    if isinstance(v, dict):
        for k, x in v.items():
            yield from leaves(x, path + (k,))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from leaves(x, path + (i,))
    else:
        yield path, v


def at(v, path):
    for k in path:
        v = v[k]
    return v


def decoded(f):
    """The fields of an effect, with a JSON body as data, and how to put it back."""
    b = f.get("body")
    if isinstance(b, str) and b[:1] in "{[":
        try:
            return {**f, "body": json.loads(b)}, True
        except ValueError:
            pass
    return f, False


def encoded(f, was_json):
    return {**f, "body": json.dumps(f["body"], ensure_ascii=False)} if was_json else f


# Each takes (record, record of the next scenario, random) and alters them in place. It returns what it did, with the index
# of the effect and the path of the value where there is one, or None when there is nothing of the kind.
def _pick(rec, rnd, want):
    found = [i for i, e in enumerate(rec["effects"]) if want(e)]
    return rnd.choice(found) if found else None


is_write = lambda e: e[0] == "sql" and bool(WRITE.match(e[2]["text"])) and not e[2].get("undone")
is_read = lambda e: e[0] == "sql" and bool(READ.match(e[2]["text"]))
is_other = lambda e: e[0] not in ("sql", "response", "file")


def gone(want):
    def do(rec, nxt, rnd):
        i = _pick(rec, rnd, want)
        return None if i is None else (rec["effects"].pop(i)[1:], None, None)
    return do


def file_gone(rec, nxt, rnd):
    """A file the scenario touches once: how many times the same is written says nothing, and is not compared."""
    times = Counter(e[1] for e in rec["effects"] if e[0] == "file")
    return gone(lambda e: e[0] == "file" and times[e[1]] == 1)(rec, nxt, rnd)


def twice(want):
    def do(rec, nxt, rnd):
        i = _pick(rec, rnd, want)
        if i is None:
            return None
        rec["effects"].insert(i, copy.deepcopy(rec["effects"][i]))
        return rec["effects"][i][1:], None, None
    return do


def in_the_next(want):
    def do(rec, nxt, rnd):
        i = _pick(rec, rnd, want)
        if i is None or nxt is None:
            return None
        e = rec["effects"].pop(i)
        nxt["effects"].insert(0, e)
        return e[1:], None, None
    return do


def param(want):
    def do(rec, nxt, rnd):
        i = _pick(rec, rnd, lambda e: want(e) and e[2]["params"])
        if i is None:
            return None
        p = rec["effects"][i][2]["params"]
        # what precedes the rows of an executemany says how many there are
        n = rnd.randrange(len(p))
        if isinstance(p[n], str) and p[n].startswith("executemany"):
            return None
        old, p[n] = p[n], other_value(p[n], rnd)
        return f"{old!r} -> {p[n]!r} in {rec['effects'][i][2]['text'][:200]}", i, ("params", n)
    return do


def clause(pattern, new):
    def do(rec, nxt, rnd):
        i = _pick(rec, rnd, lambda e: e[0] == "sql" and re.search(pattern, e[2]["text"]))
        if i is None:
            return None
        f = rec["effects"][i][2]
        f["text"] = re.sub(pattern, new, f["text"], count=1)
        return f["text"][:300], None, None
    return do


def value(kind, want=lambda path, v: True):
    def do(rec, nxt, rnd):
        i = _pick(rec, rnd, lambda e: e[0] == kind if isinstance(kind, str) else kind(e))
        if i is None:
            return None
        f, js = decoded(rec["effects"][i][2])
        found = [(p, v) for p, v in leaves(f) if p and other_value(v, rnd) is not None and want(p, v)]
        if not found:
            return None
        path, old = rnd.choice(found)
        f = copy.deepcopy(f)
        at(f, path[:-1])[path[-1]] = new = other_value(old, rnd)
        rec["effects"][i][2] = encoded(f, js)
        k = next((n for n, (a, b) in enumerate(zip(str(old), str(new))) if a != b), 0)
        return (f"{rec['effects'][i][0]} {rec['effects'][i][1][:80]} {'.'.join(map(str, path))}: "
                f"{str(old)[max(0, k - 60):k + 60]!r} -> {str(new)[max(0, k - 60):k + 60]!r}"), i, path
    return do


def shape(what):
    def do(rec, nxt, rnd):
        found = []
        for i, e in enumerate(rec["effects"]):
            f, js = decoded(e[2])
            if e[0] == "response" and js:
                stack = [(("body",), f["body"])]
                while stack:
                    p, v = stack.pop()
                    if isinstance(v, dict) and v and what in ("field gone", "new field"):
                        found.append((i, p))
                    if isinstance(v, list) and len(v) > (what == "items swapped") and what in ("item gone", "items swapped"):
                        if what == "item gone" or v[0] != v[-1]:
                            found.append((i, p))
                    stack += [(p + (k,), x) for k, x in (v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ())]
        if not found:
            return None
        i, p = rnd.choice(found)
        f, js = decoded(rec["effects"][i][2])
        f = copy.deepcopy(f)
        v = at(f, p)
        if what == "field gone":
            k = rnd.choice(list(v))
            del v[k]
        elif what == "new field":
            v[k := "altered"] = 1
        elif what == "item gone":
            k = v.pop(rnd.randrange(len(v)))
        else:
            v[0], v[-1] = v[-1], v[0]
            k = ""
        rec["effects"][i][2] = encoded(f, js)
        return f"{rec['effects'][i][1][:80]} {'.'.join(map(str, p))}: {str(k)[:80]}", i, p
    return do


def status(rec, nxt, rnd):
    i = _pick(rec, rnd, lambda e: e[0] == "response" and isinstance(e[2].get("status"), int))
    if i is None:
        return None
    f = rec["effects"][i][2]
    old, f["status"] = f["status"], 404 if f["status"] != 404 else 200
    return f"{rec['effects'][i][1]} {old} -> {f['status']}", i, ("status",)


in_body = lambda path, v: path[0] == "body"
CHANGES = {
    "a write is gone": gone(is_write), "a write runs twice": twice(is_write), "a write moves to the next scenario": in_the_next(is_write),
    "a written value": param(is_write), "a read is gone": gone(is_read), "a read runs twice": twice(is_read), "a value looked for": param(is_read),
    "ORDER BY turned around": clause(r"\bDESC\b", "ASC"), "another LIMIT": clause(r"LIMIT \d+", "LIMIT 7"), "no WHERE": clause(r" WHERE .*", ""),
    "AND becomes OR": clause(r" AND ", " OR "),
    "an effect is gone": gone(is_other), "an effect happens twice": twice(is_other), "an effect moves to the next scenario": in_the_next(is_other),
    "a value in an effect": value(is_other), "a file is not written": file_gone,
    "a request is gone": gone(lambda e: e[0] == "response"), "another status": status, "a value in a body": value("response", in_body),
    "a header": value("response", lambda p, v: p[0] == "headers"), "a redirect": value("response", lambda p, v: p[0] == "location" and v),
    "a field is gone": shape("field gone"), "a new field": shape("new field"), "an item is gone": shape("item gone"),
    "two items swapped": shape("items swapped")}


def varies(base, again, scenario, i, path):
    """Whether the value altered is not the same in the two base runs, or cannot be found in the second."""
    if i is None:
        return False
    try:
        a, b = (r[scenario]["effects"][i] for r in (base, again))
        return a[:1] != b[:1] or at(decoded(a[2])[0], path) != at(decoded(b[2])[0], path)
    except (KeyError, IndexError, TypeError):
        return True


def altered(head, names, change, rnd):
    """A copy of head with that change in each of those scenarios, and what was done in each."""
    out, done, order = dict(head), {}, list(head)
    place = {k: n for n, k in enumerate(order)}
    for k in names:
        nxt = order[place[k] + 1] if place[k] + 1 < len(order) else None
        rec, after = copy.deepcopy(head[k]), copy.deepcopy(head[nxt]) if nxt else None
        what = change(rec, after, rnd)
        if what:
            out[k], done[k] = rec, what
            if nxt:
                out[nxt] = after
    return out, done


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder")
    p.add_argument("--each", type=int, default=200, help="how many scenarios to alter in each way")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--only", help="only the changes whose name holds this")
    p.add_argument("--part", default="1/1", help="which share of the changes to make, as 1/3, 2/3, 3/3, to run them at the same time")
    p.add_argument("--show", type=int, default=5, help="how many silent ones to print")
    o = p.parse_args()
    base, again, head = (load(os.path.join(o.folder, f"run{n}")) for n in range(3))
    clean = compare(base, again, head)
    noisy = {s for e in clean["edits"] for s in e.scenarios}
    print(f"{len(base)} scenarios, {len(noisy)} with a change before anything is altered", flush=True)
    total = Counter()
    part, parts = map(int, o.part.split("/"))
    for name, change in list(CHANGES.items())[part - 1::parts]:
        if o.only and o.only not in name:
            continue
        rnd, count, silent = random.Random(f"{o.seed} {name}"), Counter(), []
        order = [k for k in head if k in base and k in again]
        start = rnd.randrange(3)
        names = [k for k in order[start::3] if k not in noisy]          # never two in a row, nor one with the next altered
        rnd.shuffle(names)
        new, done = altered(head, names[:o.each * 3], change, rnd)
        for k in list(done)[o.each:]:       # too many: put them back
            del done[k]
        new, done = altered(head, list(done), change, random.Random(o.seed))
        seen = {s for e in compare(base, again, new)["edits"] for s in e.scenarios}
        for k, (what, i, path) in done.items():
            if k in seen:
                count["reported"] += 1
            elif varies(base, again, k, i, path):
                count["varies"] += 1
            else:
                count["silent"] += 1
                silent.append((k, what))
        total += count
        print(f"{name:38} {len(done):4} altered  {count['reported']:4} reported  {count['varies']:4} vary  {count['silent']:4} silent", flush=True)
        for k, what in silent[:o.show]:
            print(f"      {k[-90:]}\n        {str(what)[:420]}")
    print(f"{'':38} {sum(total.values()):4} altered  {total['reported']:4} reported  {total['varies']:4} vary  {total['silent']:4} silent")


if __name__ == "__main__":
    main()
