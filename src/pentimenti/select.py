"""Which tests reach a change: from the diff, the functions whose body changed; from a map of what each
test ran on base, the tests that start them.

Running only those is safe when the change stays inside function bodies. Anything that runs on import
(module and class level code, signatures, decorators, a new module) or outside a single test (a fixture
shared by several tests, setUpClass) can reach any test, and then every test runs.
"""
import ast
import re

# Files whose change cannot alter what a Python test observes.
IGNORED = re.compile(
    r"\.(md|rst|adoc|png|jpe?g|gif|ico|webp|ts|tsx|js|jsx|mjs|cjs|vue|svelte|css|scss|sass|less)$"
    r"|(^|/)(LICENSE|AUTHORS|CHANGELOG|NOTICE|CODEOWNERS)[^/]*$"
    r"|(^|/)(package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|\.gitignore|\.dockerignore|Dockerfile)$"
    r"|(^|/)\.github/", re.I)
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def hunks(diff):
    """{file: [(base start, base count, head start, head count)]} from `git diff -U0`."""
    out, cur, old = {}, None, None
    for l in diff.splitlines():
        if l.startswith("--- "):
            old = l[6:] if l.startswith("--- a/") else None
        elif l.startswith("+++ "):
            cur = l[6:] if l.startswith("+++ b/") else old      # a removed file is named on the --- line
        m = HUNK.match(l)
        if m and cur:
            out.setdefault(cur, []).append((int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)))
    return out


class Source:
    """The parts of one version of a file that matter for selection."""

    def __init__(self, text):
        self.lines = text.splitlines()
        self.tree = ast.parse(text)
        self.bodies = []        # (first line after the signature, last line, qualified name)
        self.statements = []    # (first, last, node) of module and class level statements
        self.defs = []          # (first, last, qualified name, node) of functions defined at module or class level
        self._walk(self.tree, "", top=True)

    def _walk(self, node, prefix, top):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if top:
                    self.statements.append((self._first(ch), ch.end_lineno, ch))
                    self.defs.append((self._first(ch), ch.end_lineno, prefix + ch.name, ch))
                self.bodies.append((ch.body[0].lineno - 1, ch.end_lineno, prefix + ch.name))
                self._walk(ch, prefix + ch.name + ".<locals>.", top=False)
            elif isinstance(ch, ast.ClassDef):
                if top:
                    self.statements.append((self._first(ch), ch.end_lineno, ch))
                self._walk(ch, prefix + ch.name + ".", top=top)
            elif isinstance(ch, ast.stmt) and top:
                self.statements.append((self._first(ch), ch.end_lineno, ch))
                self._walk(ch, prefix, top=top)          # definitions under `if` or `try` at module level
            elif not isinstance(ch, ast.stmt):
                continue
            else:
                self._walk(ch, prefix, top=top)

    @staticmethod
    def _first(n):
        return min([d.lineno for d in getattr(n, "decorator_list", [])] + [n.lineno])

    def function_at(self, n):
        """The innermost function whose body holds line n."""
        best = None
        for start, end, name in self.bodies:
            if start < n <= end and (best is None or start >= best[0]):
                best = (start, end, name)
        return best[2] if best else None

    def between(self, n):
        """The innermost function whose body holds the gap after line n."""
        best = None
        for start, end, name in self.bodies:
            if start <= n < end and (best is None or start >= best[0]):
                best = (start, end, name)
        return best[2] if best else None

    def signature_name(self, n):
        return _signature(self, n)

    def blank(self, n):
        t = self.lines[n - 1].strip() if 0 < n <= len(self.lines) else ""
        return not t or t.startswith("#")

    def statement_at(self, n):
        """The innermost module or class level statement that holds line n, if it is not inside a function."""
        best = None
        for start, end, node in self.statements:
            if start <= n <= end and (best is None or start >= best[0]):
                best = (start, end, node)
        return best[2] if best else None

    def bindings(self, node=None):
        """(bound name, what it binds) of the imports at module or class level, or of one import."""
        nodes = [node] if node else [x for _, _, x in self.statements if isinstance(x, (ast.Import, ast.ImportFrom))]
        out = set()
        for x in nodes:
            for a in x.names:
                if isinstance(x, ast.Import):
                    out.add((a.asname or a.name.split(".")[0], a.name if a.asname else a.name.split(".")[0]))
                else:
                    out.add((a.asname or a.name, "." * x.level + (x.module or "") + ":" + a.name))
        return out

    def uses(self, name):
        return any(isinstance(x, ast.Name) and x.id == name or isinstance(x, ast.Attribute) and x.attr == name
                   for x in ast.walk(self.tree))


def _harmless(src, n, other):
    """A module level line whose change does not run anything: an import (whose names, if removed, are not
    used any more) or a docstring."""
    node = src.statement_at(n)
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        if other is None:
            return True
        kept = other.bindings()
        return all(b in kept or not other.uses(b[0]) for b in src.bindings(node))
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)


# Decorators that do not run anything of the project when the function is defined.
PLAIN = {"staticmethod", "classmethod", "property", "cached_property", "cache", "lru_cache", "override", "abstractmethod"}


def _plain(name, node):
    """A definition that runs nothing of the project and that Python does not call by itself."""
    short = name.rsplit(".", 1)[-1]
    decorators = [d.func if isinstance(d, ast.Call) else d for d in node.decorator_list]
    return all((d.id if isinstance(d, ast.Name) else d.attr if isinstance(d, ast.Attribute) else "") in PLAIN
               for d in decorators) and not (short.startswith("__") and short.endswith("__"))


def _whole(src, changed):
    """Functions at module or class level whose every line changed: added or removed as a whole.
    {qualified name: (first, last)}, only for plain ones."""
    return {name: (first, last) for first, last, name, node in src.defs
            if _plain(name, node) and all(n in changed or src.blank(n) for n in range(first, last + 1))}


def _signature(src, n):
    """The plain function whose decorators or signature hold line n (its qualified name), or None."""
    for first, last, name, node in src.defs:
        if first <= n < node.body[0].lineno and _plain(name, node):
            return name
    return None


def changed_functions(changes, read):
    """(names, why not) for `changes` as given by `hunks`. `read(file, side)` returns the text of a file on
    'base' or 'head', or None when it does not exist there. names: 'file::qualified name' of the functions
    whose body changed. why not: a reason to run every test, or None."""
    names = set()
    for f, hs in sorted(changes.items()):
        if IGNORED.search(f):
            continue
        if not f.endswith(".py"):
            return names, f"{f} changed, and what it does cannot be traced to tests"
        texts = {side: read(f, side) for side in ("base", "head")}
        if texts["base"] is None:
            if _is_test(f):
                continue                    # a new test file: its tests are new and run anyway
            return names, f"{f} is a new module, which runs on import"
        try:
            src = {side: Source(t) if t is not None else None for side, t in texts.items()}
        except SyntaxError:
            return names, f"{f} does not parse"
        if src["head"] is None:
            return names, f"{f} was removed"
        changed = {side: {n for h in hs for n in range(h[0 if side == "base" else 2],
                                                         h[0 if side == "base" else 2] + h[1 if side == "base" else 3])}
                   for side in ("base", "head")}
        whole = {side: _whole(src[side], changed[side]) for side in ("base", "head")}
        # A function removed as a whole: the tests that started it. One added: the tests that started any function
        # of the same name, which it may now stand in for (an override). Calls to it are in changed code.
        names.update(f"{f}::{n}" for n in whole["base"])
        names.update(f"*::{n.rsplit('.', 1)[-1]}" for n in whole["head"])
        skip = {side: {n for a, b in whole[side].values() for n in range(a, b + 1)} for side in ("base", "head")}
        for b0, bn, h0, hn in hs:
            for side, start, count, other in (("base", b0, bn, src["head"]), ("head", h0, hn, None)):
                s = src[side]
                if count == 0:
                    continue                # nothing on this side: the other side says where
                for n in range(start, start + count):
                    if n in skip[side]:
                        continue
                    name = s.function_at(n)
                    sig = None if name or s.blank(n) else s.signature_name(n)
                    if name:
                        names.add(f"{f}::{name}")
                    elif sig:
                        # A new name or signature matters to the code that calls it, which starts it. Under
                        # a new name it may also stand in for a function of the same name elsewhere.
                        names.add(f"{f}::{sig}" if side == "base" else f"*::{sig.rsplit('.', 1)[-1]}")
                    elif not s.blank(n) and not _harmless(s, n, other):
                        return names, f"{f}:{n} ({side}) changes code that runs on import"
    return names, None


TEST_FILE = re.compile(r"(^|/)(tests?|testing)/|(^|/)(test_[^/]*|[^/]*_test|tests|conftest)\.py$")


def _is_test(f):
    return bool(TEST_FILE.search(f)) and not f.endswith("conftest.py")


def pick(test_map, functions):
    """(tests to run, why not). Every test that started one of the functions, or a function defined in it."""
    names = test_map["names"]
    hit = set()
    any_named = {x[3:] for x in functions if x.startswith("*::")}
    for i, n in enumerate(names):
        if any(n == x or n.startswith(x + ".<locals>.") for x in functions) or \
                n.split("::", 1)[-1].rsplit(".", 1)[-1] in any_named:
            hit.add(i)
    shared = [names[i] for i in test_map.get("outside", []) if i in hit]
    if shared:
        return None, f"{shared[0]} also runs outside a single test (on import, or in a shared fixture)"
    return {s for s, used in test_map["scenarios"].items() if hit.intersection(used)}, None
