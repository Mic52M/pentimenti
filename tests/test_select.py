"""Which tests reach a change, and when every test must run."""
import textwrap

from pentimenti.select import changed_functions, hunks, pick

BASE = textwrap.dedent('''\
    """Orders."""
    import os

    RATE = 2


    class Order:
        kind = "plain"

        def total(self, price):
            # the price times the rate
            return price * RATE

        def tax(self, price):
            def round2(x):
                return round(x, 2)
            return round2(price * 0.2)


    @cached
    def refund(x):
        return -x
    ''')


def diff(base, head, name="shop.py"):
    import difflib
    lines = difflib.unified_diff(base.splitlines(), head.splitlines(), f"a/{name}", f"b/{name}", n=0, lineterm="")
    return "\n".join(lines)


def changed(head, base=BASE, name="shop.py"):
    read = lambda f, side: {"base": base, "head": head}[side] if f == name else None
    return changed_functions(hunks(diff(base, head, name)), read)


def test_a_change_inside_a_method_names_it():
    assert changed(BASE.replace("price * RATE", "price * RATE + 1")) == ({"shop.py::Order.total"}, None)


def test_a_change_in_a_nested_function_names_the_innermost():
    assert changed(BASE.replace("round(x, 2)", "round(x, 3)")) == ({"shop.py::Order.tax.<locals>.round2"}, None)


def test_comments_blank_lines_and_new_imports_do_not_count():
    head = BASE.replace("import os\n", "import os\nimport sys\n").replace("# the price", "# the full price")
    assert changed(head) == (set(), None)


def test_an_import_that_keeps_its_names_does_not_count():
    head = BASE.replace("import os\n", "import os, sys\n").replace("return -x", "return -x if os else x")
    assert changed(head, base=head.replace("import os, sys", "import os")) == (set(), None)
    moved = head.replace("import os, sys", "from os import path as os")
    assert "runs on import" in changed(moved, base=head)[1]


def test_a_removed_import_counts_only_if_still_used():
    assert changed(BASE.replace("import os\n", "")) == (set(), None)
    used = BASE.replace("return -x", "return -x if os else x")
    assert changed(used.replace("import os\n", ""), base=used)[1] == "shop.py:2 (base) changes code that runs on import"


def test_code_that_runs_on_import_means_every_test():
    for old, new in (("RATE = 2", "RATE = 3"), ('kind = "plain"', 'kind = "rich"'), ("@cached\n", ""),
                     ("def refund(x):", "def refund(x, y=1):")):
        names, why = changed(BASE.replace(old, new))
        assert why and "runs on import" in why, (old, why)


def test_a_renamed_method_names_the_old_name_and_what_the_new_one_may_stand_in_for():
    head = BASE.replace("def total(self, price):", "def full_total(self, price, rate=2):")
    assert changed(head) == ({"shop.py::Order.total", "*::full_total"}, None)
    static = BASE.replace("    def total(self, price):", "    @staticmethod\n    def total(self, price):")
    assert changed(static) == ({"*::total"}, None)


def test_a_new_special_method_means_every_test():
    head = BASE.replace("    def tax(self, price):", "    def __eq__(self, other):\n        return True\n\n    def tax(self, price):")
    assert "runs on import" in changed(head)[1]


def test_a_new_or_removed_method_names_what_it_may_stand_in_for():
    new = "    @staticmethod\n    def cost(price):\n        return price\n\n"
    head = BASE.replace("    def tax(self, price):", new + "    def tax(self, price):")
    assert changed(head) == ({"*::cost"}, None)
    assert changed(BASE, base=head) == ({"shop.py::Order.cost"}, None)
    odd = head.replace("@staticmethod", "@register")
    assert "runs on import" in changed(odd)[1]


def test_new_test_files_are_fine_and_new_modules_are_not():
    read = lambda f, side: None if side == "base" else "def test_x():\n    pass\n"
    assert changed_functions({"tests/test_new.py": [(0, 0, 1, 2)]}, read) == (set(), None)
    assert "new module" in changed_functions({"shop/new.py": [(0, 0, 1, 2)]}, read)[1]


def test_other_files_count_unless_they_cannot_reach_a_test():
    read = lambda f, side: "x"
    assert changed_functions({"README.md": [(1, 1, 1, 1)], "web/app.ts": [(1, 1, 1, 1)]}, read) == (set(), None)
    assert "cannot be traced" in changed_functions({"data/words.txt": [(1, 1, 1, 1)]}, read)[1]
    assert "cannot be traced" in changed_functions({"templates/page.html": [(1, 1, 1, 1)]}, read)[1]


def test_a_removed_file_is_seen():
    d = "--- a/shop.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-x = 1\n-y = 2\n"
    assert hunks(d) == {"shop.py": [(1, 2, 0, 0)]}


def test_pick_the_tests_that_start_a_changed_function_or_one_inside_it():
    m = {"names": ["shop.py::Order.total", "shop.py::Order.tax.<locals>.round2", "shop.py::refund", "t.py::test_a"],
         "scenarios": {"a": [0, 3], "b": [1], "c": [2]}, "outside": []}
    assert pick(m, {"shop.py::Order.total"}) == ({"a"}, None)
    assert pick(m, {"shop.py::Order.tax"}) == ({"b"}, None)
    assert pick(m, {"*::refund"}) == ({"c"}, None)
    tests, why = pick({**m, "outside": [2]}, {"shop.py::refund"})
    assert tests is None and "outside a single test" in why
