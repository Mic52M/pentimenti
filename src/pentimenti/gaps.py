"""What a scenario must do to reach the changed lines that never ran: the function that holds them, the conditions
on the way there, and a test that starts the function already. Read from the code, nothing is run."""
import ast


def _text(node, most=90):
    t = " ".join(ast.unparse(node).split())
    return t if len(t) <= most else t[:most - 1] + "…"


def _not(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _text(node.operand)
    if isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.Constant)):
        return f"not {_text(node)}"
    return f"not ({_text(node)})"


def _parts(s):
    """(what must hold, statements) for each block inside a statement."""
    kind = type(s).__name__
    if kind == "If":
        yield _text(s.test), s.body
        yield _not(s.test), s.orelse
    elif kind == "While":
        yield None if isinstance(s.test, ast.Constant) else _text(s.test), s.body       # while True
        yield None, s.orelse
    elif kind in ("For", "AsyncFor"):
        yield f"{_text(s.iter)} is not empty", s.body
        yield None, s.orelse
    elif kind in ("Try", "TryStar"):
        yield None, s.body
        for x in s.handlers:
            yield f"{_text(x.type) if x.type else 'an error'} is raised", x.body
        yield None, s.orelse
        yield None, s.finalbody
    elif kind == "Match":
        for c in s.cases:
            yield f"{_text(s.subject)} matches {_text(c.pattern)}" + (f" and {_text(c.guard)}" if c.guard else ""), c.body
    elif kind in ("With", "AsyncWith"):
        yield None, s.body


def places(text, missed):
    """[{function, lines, when}] for the lines `missed` of a file, in order. `when` holds the conditions between the
    start of the function and the first of those lines, outermost first. Lines that sit under another line that never
    ran are listed with it: reaching that one comes first."""
    missed, out = set(missed), []

    def lines_of(node):
        return sorted(n for n in missed if node.lineno <= n <= node.end_lineno)

    def block(body, name, when, prefix):
        for s in body:
            if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if s.lineno in missed and name:
                    add(name, when, [s.lineno])
                block(s.body, prefix + s.name, [], prefix + s.name + ".<locals>.")
            elif isinstance(s, ast.ClassDef):
                block(s.body, name, when, prefix + s.name + ".")
            elif lines_of(s):
                inner = list(_parts(s))
                first = min((b[0].lineno for _, b in inner if b), default=s.end_lineno + 1)
                if any(s.lineno <= n < max(first, s.lineno + 1) for n in missed):
                    add(name, when, lines_of(s))
                else:
                    for cond, b in inner:
                        block(b, name, when + [cond] if cond else when, prefix)

    def add(name, when, ns):
        if out and out[-1]["function"] == name and out[-1]["when"] == when:
            out[-1]["lines"] = sorted({*out[-1]["lines"], *ns})
        else:
            out.append(dict(function=name, lines=ns, when=when))

    block(ast.parse(text).body, None, [], "")
    return out


def starters(test_map, f, function):
    """The tests that start this function on base, or None when that is not known."""
    if not test_map or not function:
        return None
    name = f"{f}::{function.split('.<locals>.')[0]}"
    if name not in test_map["names"]:
        return []
    i = test_map["names"].index(name)
    return sorted(s for s, used in test_map["scenarios"].items() if i in used)
