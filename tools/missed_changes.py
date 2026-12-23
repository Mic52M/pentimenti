"""How many changes does pentimenti miss? Makes one small edit at a time in an app and asks pentimenti about it.

    python tools/missed_changes.py REPO OUT.jsonl --path hc --count 40 --seed 1 -- python manage.py test

REPO must be a clean clone made for this: its files are edited, then put back. Each line of OUT holds one edit
and what became of it:

    reported    the report lists a change, or a scenario that now fails
    silent      the edited line ran, and the report says that nothing changed
    same value  see below
    not run     no scenario ran the edited line, and the report says so
    error       pentimenti gave no report

Read `changes` too: an edit is found only if what the report lists comes from it. A silent edit is not always a miss: some edits change nothing anyone could see. For a comparison, an and/or and
arithmetic, a silent edit is tried again with both forms side by side: `same value` means that they never gave
different values while the tests ran, so there was nothing to report. The rest is told apart by reading.
"""
import argparse
import ast
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import time

LEFT_OUT = ("test", "migrations", "settings", "config", "wsgi", "asgi", "locale", "node_modules", "/management/", "conftest")
COMPARE = {ast.Eq: "!=", ast.NotEq: "==", ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">",
           ast.In: "not in", ast.NotIn: "in", ast.Is: "is not", ast.IsNot: "is"}
ARITHMETIC = {ast.Add: "-", ast.Sub: "+", ast.Mult: "+"}


def edits(path, source):
    """Every edit this file allows, as (line, kind, start, end, new text), offsets in bytes."""
    data = source.encode()
    starts = [0]
    for l in data.splitlines(keepends=True):
        starts.append(starts[-1] + len(l))
    at = lambda line, col: starts[line - 1] + col
    span = lambda n: (at(n.lineno, n.col_offset), at(n.end_lineno, n.end_col_offset))
    text = lambda n: data[slice(*span(n))].decode()
    out = []

    def visit(node, inside, quiet):
        """`inside`: in a function body. `quiet`: in a place where a constant is not behaviour (an f-string part)."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
            for n in body:
                visit(n, True, False)
            return
        if inside:
            add = lambda kind, n, new: out.append((n.lineno, kind, *span(n), new))
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
                add("comparison", node, f"({text(node.left)} {COMPARE[type(node.ops[0])]} {text(node.comparators[0])})")
            elif isinstance(node, ast.BoolOp):
                word = " or " if isinstance(node.op, ast.And) else " and "
                add("and/or", node, "(" + word.join(f"({text(v)})" for v in node.values) + ")")
            elif isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC and not isinstance(node.left, (ast.Constant, ast.JoinedStr)):
                add("arithmetic", node, f"({text(node.left)} {ARITHMETIC[type(node.op)]} {text(node.right)})")
            elif isinstance(node, ast.Constant) and not quiet:
                if isinstance(node.value, bool):
                    add("constant", node, str(not node.value))
                elif isinstance(node.value, int):
                    add("constant", node, str(node.value + 1))
                elif isinstance(node.value, str) and node.value and node.lineno == node.end_lineno:
                    add("text", node, repr(node.value + "X"))
            if isinstance(node, ast.If):
                add("condition", node.test, f"(not ({text(node.test)}))")
            elif isinstance(node, ast.Return) and node.value is not None and not (
                    isinstance(node.value, ast.Constant) and node.value.value is None):
                add("return", node, "return None")
            elif isinstance(node, ast.Expr) and isinstance(node.value, (ast.Call, ast.Await)):
                add("call removed", node, "pass")
            elif isinstance(node, (ast.Assign, ast.AugAssign)) and isinstance(
                    node.targets[0] if isinstance(node, ast.Assign) else node.target, ast.Attribute):
                add("assignment removed", node, "pass")
        quiet = isinstance(node, (ast.JoinedStr, ast.FormattedValue))
        for child in ast.iter_child_nodes(node):
            visit(child, inside, quiet)

    visit(ast.parse(source), False, False)
    return out


def candidates(repo, paths):
    files = subprocess.run(["git", "ls-files", "-z", "--", *paths], cwd=repo, capture_output=True, text=True, check=True).stdout
    for f in sorted(filter(None, files.split("\0"))):
        if not f.endswith(".py") or any(w in "/" + f for w in LEFT_OUT):
            continue
        source = open(os.path.join(repo, f), encoding="utf8", newline="").read()
        for line, kind, a, b, new in edits(f, source):
            changed = source.encode()[:a] + new.encode() + source.encode()[b:]
            try:
                compile(changed, f, "exec")
            except (SyntaxError, ValueError):
                continue
            yield dict(file=f, line=line, kind=kind, start=a, end=b, new=new, old=source.encode()[a:b].decode())


def sample(found, count, seed):
    """The same number of edits of each kind, as far as there are enough, so that texts do not crowd out the rest."""
    rnd, by_kind = random.Random(seed), {}
    for e in found:
        by_kind.setdefault(e["kind"], []).append(e)
    for l in by_kind.values():
        rnd.shuffle(l)
    out = []
    while len(out) < count and any(by_kind.values()):
        for k in sorted(by_kind):
            if by_kind[k] and len(out) < count:
                out.append(by_kind[k].pop())
    return out


def ask(repo, edit, options, command, tool):
    path = os.path.join(repo, edit["file"])
    before = open(path, "rb").read()
    with tempfile.TemporaryDirectory() as d:
        report = os.path.join(d, "o.json")
        try:
            with open(path, "wb") as f:
                f.write(before[:edit["start"]] + edit["new"].encode() + before[edit["end"]:])
            t = time.time()
            r = subprocess.run([*tool, "--json", report, *options, "--", *command], cwd=repo, capture_output=True, text=True)
            took = round(time.time() - t, 1)
        finally:
            with open(path, "wb") as f:
                f.write(before)
        try:
            data = json.load(open(report))
        except (OSError, ValueError):
            none = "no test ran" in r.stderr or "reach" in r.stdout
            return dict(edit, verdict="not run" if none else "error", took=took, output=(r.stdout + r.stderr)[-1500:])
    # What changed, to check by reading that it comes from the edit: a false change would count as a find
    changes = [[e["title"], str(e["before"])[:200], str(e["after"])[:200]] for e in data["edits"][:12]]
    unseen = data["unseen"].get("files", {})
    if data["edits"] or data["broken"] or data["fixed"] or data["missing"]:
        verdict = "reported"
    elif unseen or data["unseen"].get("unavailable") or not data["scenarios"]:
        verdict = "not run"
    else:
        verdict = "silent"
    return dict(edit, verdict=verdict, took=took, effects=len(data["edits"]), broken=len(data["broken"]),
                scenarios=data["scenarios"], changes=changes, unseen=data["unseen"],
                selection={k: v for k, v in (data.get("selection") or {}).items() if isinstance(v, (int, str))})


def never_differed(repo, edit, options, command, tool):
    """Whether the old and the new expression gave the same value every time a test evaluated them."""
    with tempfile.TemporaryDirectory() as d:
        mark = os.path.join(d, "differed")
        both = (f"(lambda a, b: (a, a is not b and a != b and open({mark!r}, 'a').write('x'))[0])"
                f"(({edit['old']}), ({edit['new']}))")
        got = ask(repo, {**edit, "new": both}, options, command, tool)
        return got["verdict"] == "silent" and not os.path.exists(mark)


def main():
    argv = sys.argv[1:]
    command = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repo")
    p.add_argument("out")
    p.add_argument("--path", action="append", default=[], help="folder to edit files in; repeatable")
    p.add_argument("--count", type=int, default=40)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--part", default="1/1", help="which share of the sample to run, as 1/3, 2/3, 3/3, each on a clone of its own")
    p.add_argument("--option", action="append", default=[], help="option to hand to pentimenti; repeatable")
    o = p.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    repo = os.path.abspath(o.repo)
    if subprocess.run(["git", "status", "--porcelain", "-uno"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip():
        sys.exit("the clone has uncommitted changes: use a clean one made for this")
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))      # so that an edited file is put back
    part, parts = map(int, o.part.split("/"))
    chosen = sample(candidates(repo, o.path or ["."]), o.count, o.seed)[part - 1::parts]
    done = set()
    if os.path.exists(o.out):
        done = {(e["file"], e["start"], e["new"]) for e in map(json.loads, open(o.out, encoding="utf8"))}
    for e in chosen:
        if (e["file"], e["start"], e["new"]) in done:
            continue
        got = ask(repo, e, o.option, command, [sys.executable, "-m", "pentimenti"])
        if got["verdict"] == "silent" and e["kind"] in ("comparison", "and/or", "arithmetic"):
            if never_differed(repo, e, o.option, command, [sys.executable, "-m", "pentimenti"]):
                got["verdict"] = "same value"
        with open(o.out, "a", encoding="utf8") as f:
            f.write(json.dumps(got, ensure_ascii=False) + "\n")
        print(f"{got['verdict']:10} {got['took']:6}s  {e['kind']:18} {e['file']}:{e['line']}  {e['old'][:60]!r} -> {e['new'][:60]!r}", flush=True)


if __name__ == "__main__":
    main()
