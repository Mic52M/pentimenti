from textwrap import dedent

from pentimenti.gaps import places, starters


def at(src, *marks):
    src = dedent(src)
    lines = [i for i, l in enumerate(src.splitlines(), 1) if any(f"# {m}" in l for m in marks)]
    return [(g["function"], g["lines"], g["when"]) for g in places(src, lines)]


def test_the_conditions_on_the_way_outermost_first():
    assert at("""
        class Shop:
            def buy(self, items, user):
                if user.is_admin:
                    pass
                elif items:
                    for i in items:
                        ship(i)     # a
        """, "a") == [("Shop.buy", [8], ["not user.is_admin", "items", "items is not empty"])]


def test_lines_under_a_line_that_never_ran_come_with_it():
    assert at("""
        def f(a, b):
            if a:
                if b:       # x
                    g()     # x
                h()         # x
        """, "x") == [("f", [4, 5, 6], ["a"])]


def test_errors_matches_and_else():
    assert at("""
        def f(a, b):
            try:
                g()
            except (KeyError, OSError):
                h()             # x
            with a:
                while a > 1:
                    k()         # x
            match b:
                case {"kind": 1} if a:
                    m()         # x
            if a == 1 or b:
                n()
            else:
                o()             # x
        """, "x") == [("f", [6], ["(KeyError, OSError) is raised"]), ("f", [9], ["a > 1"]),
                      ("f", [12], ["b matches {'kind': 1} and a"]), ("f", [16], ["not (a == 1 or b)"])]


def test_a_function_inside_another_and_lines_outside_of_functions():
    assert at("""
        X = 1       # x
        def f():
            def g():
                return 1    # x
            return g
        async def h():
            async with a:
                await b()   # x
        """, "x") == [(None, [2], []), ("f.<locals>.g", [5], []), ("h", [9], [])]


def test_no_line_is_lost():
    import ast
    import inspect

    from pentimenti import cli, compare, gaps, report
    from pentimenti.cli import watched_statements
    for m in (cli, compare, gaps, report):
        src = inspect.getsource(m)
        lines = watched_statements(src, ast.parse(src), set(range(1, 100_000)))
        for some in (lines, set(sorted(lines)[::7])):
            assert sorted(n for g in places(src, some) for n in g["lines"]) == sorted(some)


def test_the_tests_that_start_a_function():
    m = {"names": ["app.py::f", "app.py::A.g"], "scenarios": {"t.py::two": [0, 1], "t.py::one": [1]}}
    assert starters(m, "app.py", "A.g") == ["t.py::one", "t.py::two"]
    assert starters(m, "app.py", "A.g.<locals>.h") == ["t.py::one", "t.py::two"]
    assert starters(m, "app.py", "new") == []
    assert starters(None, "app.py", "f") is None and starters(m, "app.py", None) is None
