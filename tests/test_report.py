from pentimenti.compare import compare
from pentimenti.report import render

LONG = "hc.integrations.telegram.tests.test_claims.ClaimsTestCase."


def rec(name, body, x=None):
    import json
    r = {"scenario": name, "ok": True, "error": "",
         "effects": [["response", "POST /bot", {"status": 200, "type": "application/json", "location": None, "body": json.dumps(body)}]]}
    if x:
        r["expect"] = x
    return r


def run(base, head):
    r = compare(base, base, head)
    r.update(base="a", head="b")
    return render(r)


def test_shared_prefix_of_scenario_names_is_said_once():
    names = [LONG + "test_missing_token_is_refused", LONG + "test_wrong_token_is_refused"]
    base = {n: rec(n, {"ok": 1}, {"what": "change", "where": None}) for n in names}
    head = {n: rec(n, {"ok": 2}, {"what": "change", "where": None}) for n in names}
    out = run(base, head)
    assert out.count(LONG) == 1, out
    assert "e.g. test_missing_token_is_refused]" in out
    assert "ok test_wrong_token_is_refused (expected change)" in out


def test_a_single_name_keeps_its_file():
    base = {"test_x.py::test_a": rec("test_x.py::test_a", {"ok": 1})}
    head = {"test_x.py::test_a": rec("test_x.py::test_a", {"ok": 2})}
    out = run(base, head)
    assert "Scenario names" not in out


def test_a_met_expectation_does_not_repeat_where():
    base = {"t": rec("t", {"ok": 1}, {"what": "change", "where": "POST /bot"})}
    head = {"t": rec("t", {"ok": 2}, {"what": "change", "where": "POST /bot"})}
    out = run(base, head)
    assert out.count("'POST /bot'") == 1, out


def test_a_change_in_whitespace_alone_is_visible():
    def ical(body):
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
            ["response", "GET /ical", {"status": 200, "type": "text/calendar", "location": None, "body": body}]]}}
    out = run(ical("END:VEVENT\r\nEND:VCALENDAR\r\n"), ical("END:VEVENT\r\nEND:VCALENDAR"))
    was = next(l for l in out.splitlines() if "was:" in l)
    now = next(l for l in out.splitlines() if "now:" in l)
    assert was.split(":", 1)[1] != now.split(":", 1)[1] and "\\r\\n" in was, out


def test_an_outside_server_answering_differently_is_listed_apart():
    def call(status, query=""):
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
            ["http", "GET example.com/page", {"query": query, "status": status}]]}}
    out = run(call(200), call(403))
    assert "No change observed" in out and "OUTSIDE SERVERS" in out, out
    assert "example.com answered 403 instead of 200 to the same request" in out, out
    out = run(call(200), call(403, "a=2"))          # the code asked something else: that is a change
    assert "GET example.com/page: status" in out and "may answer differently on its own" in out, out


def test_nothing_compared_is_not_reported_as_no_change():
    base = {"t": {"scenario": "t", "ok": False, "error": "OperationalError: no such table", "effects": []}}
    r = compare(base, base, base)
    r.update(base="a", head="b", failing_base=1)
    out = render(r)
    assert "No change observed" not in out.splitlines()[2], out
    assert "Nothing was compared" in out and "Verdict" not in out


def test_passing_scenarios_without_effects_say_so():
    base = {"t": {"scenario": "t", "ok": True, "error": "", "effects": []}}
    r = compare(base, base, base)
    r.update(base="a", head="b", failing_base=0)
    assert "they recorded no effect" in render(r)


def test_only_reads_changed_is_not_called_a_change_in_behaviour():
    q = lambda t: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
        ["sql", "", {"text": t, "params": []}]]}}
    out = run(q("SELECT a FROM p ORDER BY id"), q("SELECT a FROM p ORDER BY next_date"))
    head = out.splitlines()[2]
    assert head == "No change in outside effects in 1 scenario; 1 change in database reads only.", out


def test_changes_that_look_the_same_once_cut_are_shown_once():
    long = "x " * 100
    mail = lambda body: ["email", "email", {"subject": "S", "to": ["a@b.c"], "sender": "f", "body": body}]
    sc = lambda name, body: {name: {"scenario": name, "ok": True, "error": "", "effects": [mail(body)]}}
    base = {**sc("t1", "Head " + long + "A1"), **sc("t2", "Head " + long + "A2")}
    head = {**sc("t1", "Head new " + long + "B1"), **sc("t2", "Head new " + long + "B2")}
    r = compare(base, base, head)
    r.update(base="a", head="b")
    out = render(r)
    assert out.count('email to a@b.c "S": body') == 1, out
    assert "1 change in behaviour, seen in 2 of 2 scenarios." in out, out


def test_routes_open_without_credentials_come_first():
    r = lambda s: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
        ["response", "GET /p", {"status": s, "type": None, "location": None, "body": "", "credentials": "none"}]]}}
    out = run(r(401), r(200))
    assert "RISKS" in out and out.index("RISKS") < out.index("RESPONSES"), out
    assert " * GET /p: answers without credentials (401 -> 200)" in out, out


def test_a_group_whose_values_differ_says_they_are_an_example():
    def sc(name, field, status, msg):
        return {name: {"scenario": name, "ok": True, "error": "", "effects": [
            ["response", "POST /checks", {"status": status, "type": "application/json", "location": None,
                                          "body": '{"error": "%s"}' % msg if msg else '{"%s": "x"}' % field}]]}}
    base = {**sc("t_name", "name", 201, ""), **sc("t_tags", "tags", 201, "")}
    head = {**sc("t_name", "name", 400, "nul in name"), **sc("t_tags", "tags", 400, "nul in tags")}
    r = compare(base, base, head)
    r.update(base="a", head="b")
    out = render(r)
    assert "     now, e.g.: 400" in out and "e.g. t_name]" in out, out


def test_the_verdict_comes_second_and_sums_up():
    m = lambda to: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
        ["email", "email", {"subject": "Hi", "to": [to], "sender": "s", "body": "b"}]]}}
    r = compare(m("a@x.io"), m("a@x.io"), m("b@y.io"))
    r.update(base="a", head="b", unseen=dict(total=4, files={"app.py": [3]}))
    lines = render(r).splitlines()
    assert lines[3] == "Verdict: 1 risk, 1 changed line never executed.", lines[:5]


def test_a_clean_verdict():
    m = {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["email", "email", {"to": ["a@x.io"], "body": "b"}]]}}
    r = compare(m, m, m)
    r.update(base="a", head="b", unseen=dict(total=2, files={}))
    assert render(r).splitlines()[3] == "Verdict: no risk found, every changed line executed."


def test_markdown_folds_reads_and_long_sections():
    rows = lambda v: {f"t{i}": {"scenario": f"t{i}", "ok": True, "error": "", "effects": [
        ["sql", "", {"text": "SELECT x FROM t WHERE a = ?", "params": [repr(v)]}],
        ["response", f"GET /r{i}", {"status": 200, "type": "application/json", "location": None, "body": '{"v": %d}' % (v * 10 + i)}]]} for i in range(7)}
    r = compare(rows(1), rows(1), rows(2))
    r.update(base="a", head="b")
    md = render(r, markdown=True)
    assert "<details><summary>Responses (7)</summary>\n\n" in md, md
    assert "<details><summary>Database reads (1)</summary>" in md, md
    assert md.count("</details>") == 2, md
    assert "<details>" not in render(r)


def test_repeated_titles_sit_together_and_say_how_they_differ():
    def run(code_t, code_u):
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
                    ["response", "POST /tag", {"status": code_t, "type": None, "location": None, "body": ""}],
                    ["response", "GET /other", {"status": code_t + 1, "type": None, "location": None, "body": ""}]]},
                "u": {"scenario": "u", "ok": True, "error": "", "effects": [
                    ["response", "POST /tag", {"status": code_u, "type": None, "location": None, "body": ""}]]}}
    r = compare(run(200, 500), run(200, 500), run(403, 404))
    r.update(base="a", head="b")
    lines = [l for l in render(r).splitlines() if l.startswith(" * POST /tag")]
    assert lines[0].startswith(" * POST /tag: status 200 -> 403"), lines
    assert lines[1].startswith(" * POST /tag: status 500 -> 404"), lines


def test_effects_after_the_old_test_stopped_are_set_apart():
    def run(ok, effects):
        return {"t": {"scenario": "t", "ok": ok, "error": "" if ok else "AssertionError", "effects": effects}}
    put = lambda code: ["response", "PUT /e/1", {"status": code, "type": None, "location": None, "body": ""}]
    get = ["response", "GET /e/1", {"status": 200, "type": None, "location": None, "body": ""}]
    old = run(False, [put(200)])
    r = compare(old, old, run(True, [put(403), get]))
    r.update(base="a", head="b")
    out = render(r)
    assert "PUT /e/*: status" in out.split("SCENARIOS THAT NOW PASS")[0], out
    assert "GET /e/* now also happens" not in out.split("SCENARIOS THAT NOW PASS")[0], out
    assert "Where the old version had already stopped, the new one went on to: GET /e/*" in out, out
    assert out.splitlines()[2].startswith("1 change in behaviour"), out


def test_changed_files_with_nothing_to_track_are_named():
    m = {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["email", "email", {"to": ["a@x.io"], "body": "b"}]]}}
    r = compare(m, m, m)
    r.update(base="a", head="b", unseen=dict(total=0, files={}, untracked=["docker/run.sh", "docker/gunicorn.conf.py"]))
    out = render(r)
    assert "Verdict: no risk found, coverage of 2 changed files not tracked." in out, out
    assert "NOT OBSERVED\nNo line of these changed files sits inside a Python function, so whether they ran is not tracked: docker/run.sh, docker/gunicorn.conf.py" in out, out


def test_one_changed_line_reads_well():
    m = {"t": {"scenario": "t", "ok": True, "error": "", "effects": []}}
    r = compare(m, m, m)
    r.update(base="a", head="b", unseen=dict(total=1, files={}))
    assert "The 1 changed line inside a function was executed." in render(r)
    r.update(unseen=dict(total=8, files={"a.py": [3]}))
    assert "1 of 8 changed lines was never executed" in render(r)


def test_scenarios_that_now_pass_say_how_they_failed_before():
    old = {"t": {"scenario": "t", "ok": False, "effects": [],
                 "error": "E   ImportError: cannot import name 'f' from 'app'"}}
    new = {"t": {"scenario": "t", "ok": True, "error": "", "effects": []}}
    r = compare(old, old, new)
    r.update(base="a", head="b")
    assert " * t: was ImportError: cannot import name 'f' from 'app'" in render(r), render(r)
    assert r["fixed"] == ["t"]


def test_the_title_does_not_say_no_change_when_a_scenario_now_fails():
    ok = {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["email", "email", {"to": ["a@x.io"], "body": "b"}]]}}
    bad = {"t": {"scenario": "t", "ok": False, "error": "E   AssertionError: x", "effects": [["email", "email", {"to": ["a@x.io"], "body": "b"}]]}}
    r = compare(ok, ok, bad)
    r.update(base="a", head="b")
    assert render(r).splitlines()[2] == "No change in effects in 1 scenario, but 1 scenario now fails.", render(r)
    r = compare(bad, bad, ok)
    r.update(base="a", head="b")
    assert render(r).splitlines()[2] == "No change in effects in 1 scenario, but 1 scenario now passes.", render(r)


def test_the_headline_counts_reads_apart():
    from test_compare import rec as one, resp, sql
    a = one(resp("/v", {"valid": False}))
    n = one(resp("/v", {"valid": True}), sql("SELECT a FROM users WHERE id = ?", 1))
    out = run(a, n)
    assert "1 change in behaviour, seen in 1 of 1 scenario; 1 more in database reads." in out, out


def test_a_headline_with_reads_only_still_says_what_now_fails():
    from test_compare import rec as one, sql
    a = one(sql("SELECT a FROM users WHERE id = ?", 1))
    n = one(sql("SELECT b FROM users WHERE id = ?", 1), ok=False)
    n["t"]["error"] = "E   AssertionError"
    out = run(a, n)
    assert "database reads only, but 1 scenario now fails." in out, out


def test_the_same_change_on_generated_slugs_is_one_entry():
    from test_compare import rec as one, resp
    def runs(*slugs):
        return {s: one(resp(f"/api/recipes/{s}", {"name": s}, status=st, method="PATCH"))["t"] for s, st in slugs}
    a = runs(("4564j5rhcj", 400), ("96t29ekue9", 400), ("apple-pie", 400))
    n = runs(("4564j5rhcj", 200), ("96t29ekue9", 200), ("apple-pie", 200))
    out = run(a, n)
    assert "PATCH /api/recipes/*: status  [2 scenarios" in out, out
    assert "PATCH /api/recipes/apple-pie: status" in out, out


def test_a_weak_test_whose_effects_changed_is_marked():
    from test_compare import rec as one, resp
    a = {"t::a": one(resp("/tools", {"recipeCount": 1}))["t"], "t::b": one(resp("/x", {"v": 1}))["t"]}
    n = {"t::a": one(resp("/tools", {"recipeCount": 2}))["t"], "t::b": one(resp("/x", {"v": 1}))["t"]}
    r = compare(a, a, n)
    r.update(base="a", head="b", weak_tests=["t::a", "t::b"])
    out = render(r)
    assert " * t::a: its effects changed, yet it passes on both: it does not check that change" in out, out
    assert " * t::b\n" in out, out


def test_a_single_long_scenario_name_keeps_the_test_name():
    from pentimenti.report import _prefix
    name = "tests/integration_tests/user_household_tests/test_group_shopping_lists.py::test_add_recipe_merges"
    r = {"edits": [], "broken": [], "fixed": [name], "missing": []}
    assert _prefix(r) == "tests/integration_tests/user_household_tests/test_group_shopping_lists.py::"
    assert _prefix({**r, "fixed": ["hc.integrations.apprise.tests.test_edit.EditAppriseTestCase.test_instructions_work"]}) \
        == "hc.integrations.apprise.tests.test_edit.EditAppriseTestCase."
    assert _prefix({**r, "fixed": ["test_x.py::test_y"]}) == ""


def _resp(route, body):
    import json
    return ["response", route, {"status": 200, "type": "application/json", "location": None, "body": json.dumps(body)}]


def test_the_same_change_on_several_routes_is_one_entry():
    routes = ["GET /recipes/a", "PUT /recipes/a", "PATCH /recipes/a", "DELETE /recipes/a"]
    def side(steps):
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [_resp(r, {"steps": steps}) for r in routes]}}
    out = run(side(["mix", "bake"]), side(["mix"]))
    entries = [l for l in out.splitlines() if l.startswith(" * ")]
    assert len(entries) == 1, out
    assert "steps lost 1 item" in entries[0] and "4 routes" in entries[0] and "GET /recipes/a" in entries[0], out


def test_many_values_of_one_column_are_one_entry():
    def side(ids):
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
            ["sql", "INSERT INTO subs (ingredient_id, n) VALUES (?, ?)", {"text": "INSERT INTO subs (ingredient_id, n) VALUES (?, ?)",
                                                                       "params": [i, k]}] for k, i in enumerate(ids)]}}
    out = run(side([644, 646, 648, 649, 651]), side([606, 607, 608, 609, 610]))
    entries = [l for l in out.splitlines() if l.startswith(" * ")]
    assert len(entries) == 1, out
    assert "5 cases" in entries[0] and "644" in out and "606" in out, out


def test_spaces_inside_a_value_are_shown_as_they_are():
    def side(item):
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
            ["sql", "", {"text": "INSERT INTO orders (item) VALUES (?)", "params": [repr(item)]}]]}}
    out = run(side("  tea  "), side("tea"))
    assert "'  tea  '" in out, out


def test_an_unmet_expectation_is_explained_on_short_lines_of_its_own():
    base = {"t": rec("t", {"ok": 1}, {"what": "same", "where": None})}
    head = {"t": rec("t", {"ok": 2}, {"what": "same", "where": None})}
    r = compare(base, base, head)
    r.update(base="a", head="b")
    r["expectations"][0]["detail"] = ("expected no change, but: " + ", ".join(f"POST /orders: field{i}" for i in range(12))
                                      + ". Note: an earlier scenario changed what it writes (a, b): if they share data,"
                                      " the change may come from there")
    lines = render(r).splitlines()
    i = lines.index(" * FAIL t (expected same)")
    detail = lines[i + 1:lines.index("", i)]
    assert detail[0].startswith("     expected no change, but: POST /orders: field0"), detail
    assert any(d.startswith("     note: an earlier scenario") for d in detail), detail
    assert all(len(d) <= 100 and d.startswith("     ") for d in detail), detail
    assert "field11" in " ".join(detail)


def test_a_file_this_python_cannot_parse_is_not_said_to_be_outside_functions():
    r = compare({}, {}, {})
    r.update(base="a", head="b", unseen=dict(total=0, files={}, untracked=["app/deps.py"], unread=["app/deps.py"], python="3.13"))
    text = render(r)
    assert "(3.13) cannot parse the file: app/deps.py" in text and "sits inside" not in text
