import json

import pytest
from pentimenti.compare import compare
from pentimenti.normalize import norm
from pentimenti.report import render


def rec(*effects, ok=True):
    return {"t": {"scenario": "t", "ok": ok, "error": "", "effects": [list(e) for e in effects]}}


def sql(text, *params):
    return "sql", "", {"text": text, "params": [repr(p) for p in params]}


def resp(path, body, status=200, method="GET"):
    import json
    return "response", f"{method} {path}", {"status": status, "type": "application/json", "location": None,
                                            "body": json.dumps(body)}


def titles(base, again, head):
    return [e.title for e in compare(base, again, head)["edits"]]


def test_identical_runs_say_nothing():
    a = rec(sql("SELECT a FROM t WHERE id = ?", 1), resp("/x", {"a": 1}))
    assert titles(a, a, a) == []


def test_what_varies_between_base_runs_is_ignored():
    one, two, three = (rec(resp("/x", {"lucky": n, "word": w, "fixed": 1})) for n, w in ((1, "ab"), (2, "cd"), (3, "ef")))
    assert titles(one, two, three) == []


def test_a_real_change_next_to_a_varying_value_is_found():
    one, two = rec(resp("/x", {"lucky": 1, "fixed": 1})), rec(resp("/x", {"lucky": 2, "fixed": 1}))
    assert titles(one, two, rec(resp("/x", {"lucky": 3, "fixed": 9}))) == ["GET /x: fixed"]


def test_status_change_hides_the_body_change():
    a, n = rec(resp("/x", {"a": 1})), rec(resp("/x", {"detail": "no"}, status=403))
    (e,) = compare(a, a, n)["edits"]
    assert e.title == "GET /x: status" and e.before.startswith("200") and e.after.startswith("403")


def test_lists_lost_items_and_order():
    items = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
    a = rec(resp("/x", items))
    assert titles(a, a, rec(resp("/x", items[1:]))) == ["GET /x: body lost 1 item"]
    assert titles(a, a, rec(resp("/x", items[::-1]))) == ["GET /x: body in another order"]


def test_item_edited_inside_a_list():
    a = rec(resp("/x", [{"name": "a", "n": 1}, {"name": "b", "n": 1}]))
    assert titles(a, a, rec(resp("/x", [{"name": "a", "n": 1}, {"name": "b", "n": 2}]))) == ["GET /x: [].n"]


def test_extra_query_and_write_values():
    a = rec(sql("SELECT a FROM t"))
    n = rec(sql("SELECT a FROM t"), sql("SELECT a FROM t"), sql("INSERT INTO u (id, name) VALUES (?, ?)", 7, "bob"))
    edits = {e.title: e for e in compare(a, a, n)["edits"]}
    assert set(edits) == {"SELECT t now also runs", "INSERT u now also runs"}
    assert edits["INSERT u now also runs"].after == "id=7, name='bob'"


def test_new_column_is_one_change_across_statements():
    a = rec(sql("SELECT t.a FROM t"), sql("INSERT INTO t (a) VALUES (?)", 1), sql("UPDATE t SET a = ? WHERE id = ?", 1, 2))
    n = rec(sql("SELECT t.a, t.b FROM t"), sql("INSERT INTO t (a, b) VALUES (?, ?)", 1, 2), sql("UPDATE t SET a = ?, b = ? WHERE id = ?", 1, 1, 2))
    (title,) = titles(a, a, n)
    assert title == "t: new column b (in INSERT, UPDATE, SELECT)", title


def test_changed_value_in_a_write():
    a, n = (rec(sql("UPDATE t SET total = ? WHERE id = ?", v, 1)) for v in (90, 100))
    (e,) = compare(a, a, n)["edits"]
    assert (e.title, e.before, e.after) == ("UPDATE t: total has a new value", "90", "100")


def test_rows_inserted_in_another_order_are_equal():
    q = "INSERT INTO t (a, b, c) VALUES (?, ?, ?), (?, ?, ?), (?, ?, ?)"
    a, n = rec(sql(q, *range(9))), rec(sql(q, *[3, 4, 5, 0, 1, 2, 6, 7, 8]))
    assert titles(a, a, n) == []


def test_shifted_automatic_key_is_ignored_but_owner_is_not():
    row = sql("INSERT INTO log (a) VALUES (?)", 1)
    f = lambda i, o, *more: rec(*more, sql("DELETE FROM t WHERE t.id = ?", i), sql("UPDATE t SET owner_id = ? WHERE t.id = ?", o, i))
    more = "INSERT log now also runs"       # a row more, so the keys that follow shift
    assert titles(f(1, 5), f(1, 5), f(2, 5, row)) == [more]
    assert sorted(titles(f(1, 5), f(1, 5), f(2, 6, row))) == [more, "UPDATE t: owner_id has a new value"]
    # The same rows inserted: another key is another row
    assert sorted(titles(f(1, 5), f(1, 5), f(2, 5))) == ["DELETE t: id has a new value", "UPDATE t: id has a new value"]


def test_removed_email():
    a = rec(("email", "email", {"subject": "Hi", "to": ["a@b.c"], "sender": "x", "body": "y"}))
    (e,) = compare(a, a, rec())["edits"]
    assert "no longer happens" in e.title and "Hi" in e.before


def test_broken_scenario_is_listed():
    assert compare(rec(), rec(), rec(ok=False))["broken"][0][0] == "t"


def test_norm():
    assert norm("2026-12-15T10:00:00.123+00:00") == "<time>"
    assert norm("id 8a3fb1f0-1f9d-4b6e-9d2b-3d6b6a1f0c11") == "id <uuid>"
    assert norm("shopping_list_item_recipe_reference") == "shopping_list_item_recipe_reference"
    assert norm("/api/households/shopping-lists") == "/api/households/shopping-lists"
    assert norm("'abc123DEFabc123DEFx:1xdVcx:JJ_XkHgoxPKVTYqqtiM_Dkujt_miInBt-VySWjzTUVc'") == "'<token>:<time>:<token>'"


def test_epoch_milliseconds_that_tick_between_runs_are_ignored():
    """The pinned clock still ticks, so a millisecond timestamp can be 1 ms later on head."""
    a = rec(sql("INSERT INTO s (id, started_at) VALUES (?, ?)", "x", 1797415210005),
            resp("/s", [{"id": "x", "started_at": 1797415210005}]))
    n = rec(sql("INSERT INTO s (id, started_at) VALUES (?, ?)", "x", 1797415210006),
            resp("/s", [{"id": "x", "started_at": 1797415210006}]))
    assert titles(a, a, n) == []
    assert norm("at 1797415210005 ms") == "at <timestamp> ms"


def test_numbers_that_are_not_times_still_count():
    a, n = (rec(resp("/x", {"amount": v, "big": 123456789012345})) for v in (1000, 2000))
    assert titles(a, a, n) == ["GET /x: amount"]


def test_opposite_changes_to_the_same_field_are_not_merged():
    """Each grouped change must hold for every scenario it names."""
    def two(x, y):
        return {f"s{i}": {"scenario": f"s{i}", "ok": True, "error": "", "effects": [list(resp("/v", {"decision": d}))]}
                for i, d in enumerate((x, y))}
    edits = compare(two("blocked", "approved"), two("blocked", "approved"), two("approved", "blocked"))["edits"]
    got = sorted((e.before, e.after, tuple(sorted(e.scenarios))) for e in edits)
    assert got == [('"approved"', '"blocked"', ("s1",)), ('"blocked"', '"approved"', ("s0",))] or \
           got == [("approved", "blocked", ("s1",)), ("blocked", "approved", ("s0",))]


def test_opposite_changes_to_the_same_column_are_not_merged():
    def two(x, y):
        return {f"s{i}": {"scenario": f"s{i}", "ok": True, "error": "",
                          "effects": [list(sql("UPDATE t SET d = ? WHERE id = ?", d, 1))]} for i, d in enumerate((x, y))}
    edits = compare(two("b", "a"), two("b", "a"), two("a", "b"))["edits"]
    assert sorted((e.before, e.after) for e in edits) == [("'a'", "'b'"), ("'b'", "'a'")]


def test_status_change_shows_the_redirect_target():
    a = rec(("response", "GET /demo/", {"status": 401, "type": "text/plain", "location": None, "body": "no"}))
    n = rec(("response", "GET /demo/", {"status": 303, "type": None, "location": "/login?next=%2Fdemo%2F", "body": ""}))
    (e,) = compare(a, a, n)["edits"]
    assert "/login?next=%2Fdemo%2F" in e.after


def expect(what, where=None):
    return {"what": what, "where": where}


def rec_x(x, *effects):
    r = rec(*effects)
    r["t"]["expect"] = x
    return r


def test_a_changed_read_does_not_break_same():
    """A refactor that rewrites a query to use an index keeps the behaviour: reads have no outside effect."""
    a = rec_x(expect("same"), sql("SELECT a FROM t WHERE x = ? OR y IS NULL", 1), sql("UPDATE t SET a = ?", 2))
    n = rec_x(expect("same"), sql("SELECT a FROM t WHERE x = ?", 1), sql("UPDATE t SET a = ?", 2))
    (x,) = compare(a, a, n)["expectations"]
    assert x["ok"], x


def test_a_changed_read_does_not_count_as_the_claimed_change():
    a = rec_x(expect("change"), sql("SELECT a FROM t WHERE x = ? OR y IS NULL", 1))
    n = rec_x(expect("change"), sql("SELECT a FROM t WHERE x = ?", 1))
    (x,) = compare(a, a, n)["expectations"]
    assert not x["ok"] and "none observed" in x["detail"]
    (x,) = compare(rec_x(expect("change", "SELECT t"), *a["t"]["effects"]), a, rec_x(expect("change", "SELECT t"), *n["t"]["effects"]))["expectations"]
    assert x["ok"], x


def test_same_lists_each_change_once():
    a = rec_x(expect("same"), sql("UPDATE t SET a = ? WHERE x = ? OR k IS NULL", 1, 1), sql("UPDATE t SET b = ? WHERE y = ? OR k IS NULL", 1, 1))
    n = rec_x(expect("same"), sql("UPDATE t SET a = ? WHERE x = ?", 1, 1), sql("UPDATE t SET b = ? WHERE y = ?", 1, 1))
    (x,) = compare(a, a, n)["expectations"]
    assert x["detail"].count("UPDATE t: query changed") == 1 and "(2)" in x["detail"], x["detail"]


def test_a_changed_query_is_shown_from_a_whole_word():
    from pentimenti.compare import trim
    a = 'UPDATE "p" SET "d" = %s WHERE (NOT ("p"."reports" = %s) AND "p"."next_report_date" IS NULL)'
    b = 'UPDATE "p" SET "d" = %s WHERE (NOT ("p"."reports" = %s) AND "p"."next_report_date" = %s)'
    p, q = trim(a, b, 6)
    assert p.startswith('"p"."next_report_date"') or p.startswith('AND "p"'), p


PAGE = ('<!DOCTYPE html><html><head><title>Site</title><style>p{}</style></head><body><nav>Docs Pricing</nav>'
        '<div><h1>{h}</h1><p>Please try again &amp; later.</p></div><script>x()</script><footer>(c)</footer></body></html>')


def html(path, h, status=200):
    return "response", f"POST {path}", {"status": status, "type": "text/html; charset=utf-8", "location": None,
                                        "body": PAGE.replace("{h}", h)}


def test_an_html_page_is_shown_as_its_text():
    a = rec(("response", "POST /login", {"status": 302, "type": None, "location": "/home", "body": ""}))
    (e,) = compare(a, a, rec(html("/login", "Too Many Requests")))["edits"]
    assert e.after == "200 Too Many Requests Please try again & later.", e.after


def test_a_changed_html_page_shows_the_changed_text():
    (e,) = compare(rec(html("/p", "Welcome")), rec(html("/p", "Welcome")), rec(html("/p", "Goodbye")))["edits"]
    assert "Welcome" in e.before and "Goodbye" in e.after and "<" not in e.before + e.after, (e.before, e.after)


def test_an_update_shows_set_apart_from_where():
    from pentimenti.compare import Sql, describe
    s = Sql({"text": 'UPDATE "p" SET "last" = %s WHERE ("p"."id" = %s AND ("p"."last" < %s OR "p"."last" IS NULL))',
             "params": ["5", "1", "5"]})
    assert describe(s) == "last=5 where id=1, last<5", describe(s)


def test_constraints_of_a_new_table_in_another_order_are_equal():
    one = 'CREATE TABLE "t" (id INTEGER NOT NULL, a INTEGER, b INTEGER, PRIMARY KEY (id), FOREIGN KEY(a) REFERENCES x (id), FOREIGN KEY(b) REFERENCES y (id))'
    two = 'CREATE TABLE "t" (id INTEGER NOT NULL, a INTEGER, b INTEGER, PRIMARY KEY (id), FOREIGN KEY(b) REFERENCES y (id), FOREIGN KEY(a) REFERENCES x (id))'
    assert titles(rec(sql(one)), rec(sql(one)), rec(sql(two))) == []
    moved = 'CREATE TABLE "t" (id INTEGER NOT NULL, b INTEGER, a INTEGER, PRIMARY KEY (id), FOREIGN KEY(a) REFERENCES x (id), FOREIGN KEY(b) REFERENCES y (id))'
    assert titles(rec(sql(one)), rec(sql(one)), rec(sql(moved))) != []


def test_a_column_read_but_never_written_is_still_a_read():
    a = rec_x(expect("same"), sql("SELECT t.a FROM t"))
    n = rec_x(expect("same"), sql("SELECT t.a, t.b FROM t"))
    r = compare(a, a, n)
    assert [e.is_read for e in r["edits"]] == [True] and r["expectations"][0]["ok"]


def test_a_long_text_that_differs_in_line_ends_alone_shows_them():
    from pentimenti.compare import trim
    a = "BEGIN:VCALENDAR\r\n" + "X:y\r\n" * 60 + "END:VCALENDAR\r\n"
    p, q = trim(a, a[:-2], 10)
    assert p != q and "\\r\\n" in p, (p, q)


def test_a_value_in_a_many_row_insert_is_named_by_its_column():
    q = "INSERT INTO r (id, item, qty) VALUES (?, ?, ?), (?, ?, ?) RETURNING id"
    a = rec(sql(q, 1, "a", 500.0, 2, "b", 3.0))
    n = rec(sql(q, 1, "a", 0.5, 2, "b", 3.0))
    assert titles(a, a, n) == ["INSERT r: qty has a new value"]


def test_the_same_column_change_in_two_shapes_of_insert_is_one_entry():
    one, many = "INSERT INTO r (id, qty) VALUES (?, ?)", "INSERT INTO r (id, qty) VALUES (?, ?), (?, ?)"
    a = {"s1": rec(sql(one, 1, 500.0))["t"], "s2": rec(sql(many, 1, 500.0, 2, 3.0))["t"]}
    n = {"s1": rec(sql(one, 1, 0.5))["t"], "s2": rec(sql(many, 1, 0.5, 2, 3.0))["t"]}
    for k in a:
        a[k]["scenario"] = n[k]["scenario"] = k
    edits = compare(a, a, n)["edits"]
    assert [(e.title, len(e.scenarios)) for e in edits] == [("INSERT r: qty has a new value", 2)]


def test_names_made_by_tempfile_are_masked():
    assert norm("./data/images/tmphhz4oi8t/min.webp") == norm("./data/images/tmpka3zpa_w/min.webp")
    assert norm("./data/images/template/min.webp") == "./data/images/template/min.webp"


def test_a_new_response_reads_like_a_status_change():
    n = rec(resp("/x", {"a": 1}), html("/p", "Welcome", status=200))
    got = {e.title: e.after for e in compare(rec(), rec(), n)["edits"]}
    assert got["GET /x now also happens"] == '200 {"a": 1}', got
    assert got["POST /p now also happens"] == "200 Welcome Please try again & later.", got


def test_returning_columns_in_another_order_are_equal():
    one = "DELETE FROM t WHERE t.a = ? RETURNING id, shopping_list_id, label_id"
    two = "DELETE FROM t WHERE t.a = ? RETURNING shopping_list_id, label_id, id"
    assert titles(rec(sql(one, 1)), rec(sql(one, 1)), rec(sql(two, 1))) == []


def test_where_takes_a_star_for_any_path_segment():
    a = rec_x(expect("change", "PATCH /api/recipes/*/last-made: status"),
              ("response", "PATCH /api/recipes/soup/last-made", {"status": 422, "type": None, "location": None, "body": ""}))
    n = rec_x(expect("change", "PATCH /api/recipes/*/last-made: status"),
              ("response", "PATCH /api/recipes/soup/last-made", {"status": 200, "type": None, "location": None, "body": ""}))
    (x,) = compare(a, a, n)["expectations"]
    assert x["ok"], x
    a["t"]["expect"] = n["t"]["expect"] = expect("change", "PATCH /api/*/x: status")
    (x,) = compare(a, a, n)["expectations"]
    assert not x["ok"], x      # a star stays within one segment


def test_a_new_failure_is_explained_by_its_exception_line():
    err = ('Traceback (most recent call last):\n  File "t.py", line 3, in test\n    self.assertContains(r, "/fail")\n'
           "AssertionError: False is not true : Couldn't find '/fail' in the following response\n"
           'b\'<html>\\n <div class="col-sm-6">\\n <p>\\n <st\'\n')
    a = rec(resp("/x", {"a": 1}))
    n = rec(resp("/x", {"a": 1}), ok=False)
    n["t"]["error"] = err
    (b,) = compare(a, a, n)["broken"]
    assert b[1].startswith("AssertionError: False is not true : Couldn't find '/fail'"), b


def test_an_html_fragment_is_shown_as_text_too():
    frag = lambda t: rec(("response", "GET /p", {"status": 200, "type": "text/html; charset=utf-8", "location": None,
                                                  "body": f'<div><span class="x">{t}</span></div>'}))
    (e,) = compare(frag("via the <code>/fail</code> endpoint"), frag("via the <code>/fail</code> endpoint"), frag("(failure)"))["edits"]
    assert (e.before, e.after) == ("via the /fail endpoint", "(failure)"), (e.before, e.after)


def test_a_masked_value_inside_an_html_attribute_does_not_leak():
    from pentimenti.compare import html_text
    assert html_text('<span data-dt="<time>"></span> UTC <b>Source</b>') == "UTC Source"


def test_an_update_with_an_expression_still_names_its_columns():
    from pentimenti.compare import param_names
    t = 'UPDATE "c" SET "a" = %s, "n_pings" = ("c"."n_pings" + %s), "last_duration" = %s WHERE "c"."id" = %s'
    assert param_names(t, 4) == ["a", "n_pings", "last_duration", "id"]


def test_a_measured_duration_that_jitters_is_not_a_change():
    t = 'UPDATE "c" SET "n_pings" = ("c"."n_pings" + %s), "last_duration" = %s WHERE "c"."id" = %s'
    assert titles(rec(sql(t, 1, 10000625, 1)), rec(sql(t, 1, 10000625, 1)), rec(sql(t, 1, 10000639, 1))) == []


def test_a_real_change_in_a_duration_still_counts():
    t = 'UPDATE "c" SET "last_duration" = %s WHERE "c"."id" = %s'
    assert titles(rec(sql(t, 10000625, 1)), rec(sql(t, 10000625, 1)), rec(sql(t, 20000625, 1))) == ["UPDATE c: last_duration has a new value"]


def test_a_measured_duration_in_a_response_that_jitters_is_not_a_change():
    a, n = rec(resp("/x", {"duration_ms": 10000.0})), rec(resp("/x", {"duration_ms": 10003.0}))
    assert titles(a, a, n) == []
    assert titles(a, a, rec(resp("/x", {"duration_ms": 20000.0}))) == ["GET /x: duration_ms"]


def test_a_changed_email_is_named_by_recipient_and_subject():
    m = lambda body: rec(("email", "email", {"subject": "DOWN | Backup", "to": ["a@b.c"], "sender": "x", "body": body}))
    assert titles(m("one"), m("one"), m("two")) == ["email to a@b.c \"DOWN | Backup\": body"]


def test_a_gone_delete_shows_its_conditions_not_its_sql():
    from pentimenti.compare import Sql, describe
    s = Sql({"text": "DELETE FROM recipe_nutrition WHERE recipe_nutrition.id = ?", "params": ["'<hex>'"]})
    assert describe(s) == "where id='<hex>'"


def test_an_insert_of_empty_values_says_so():
    from pentimenti.compare import Sql, describe
    s = Sql({"text": "INSERT INTO n (recipe_id, calories, fat) VALUES (?, ?, ?)", "params": ["'<hex>'", "None", "None"]})
    assert describe(s) == "recipe_id, calories, fat: all empty or generated"
    many = Sql({"text": "INSERT INTO n (a, b, c, d, e, f) VALUES (?, ?, ?, ?, ?, ?)", "params": ["None"] * 6})
    assert describe(many) == "6 columns: all empty or generated"


def test_a_list_item_replaced_by_another_is_one_change():
    item = lambda n: {"name": f"Tied {n}", "slug": f"tied-{n}", "rating": None}
    a, n = rec(resp("/r", {"items": [item(0), item(1)]})), rec(resp("/r", {"items": [item(0), item(3)]}))
    (e,) = compare(a, a, n)["edits"]
    assert (e.title, e.before, e.after) == ("GET /r: items[] item replaced", "Tied 1", "Tied 3"), (e.title, e.before, e.after)


def test_one_field_of_the_same_item_is_still_named():
    item = lambda p: {"name": "Mug", "price": p}
    assert titles(rec(resp("/r", {"items": [item(1)]})), rec(resp("/r", {"items": [item(1)]})),
                  rec(resp("/r", {"items": [item(2)]}))) == ["GET /r: items[].price"]


def test_an_unnamed_item_is_cut_after_a_whole_field():
    from pentimenti.compare import label
    s = label({"recipeId": "<uuid>", "recipeQuantity": 2.0, "recipeScale": 1.0, "recipeNote": "x" * 40})
    assert s.endswith(", …}") and '"recipeNote"' not in s, s


def test_an_outside_server_that_answers_the_same_request_differently_is_not_a_change():
    call = lambda s: ("http", "GET shop.example.com/p/", {"query": "", "status": s})
    a = rec(call(200))
    n = rec(call(403), call(200))                    # the code retries after a refusal
    r = compare(a, a, n)
    assert r["edits"] == [], [e.title for e in r["edits"]]
    assert r["outside"] == {"shop.example.com": {"before": "200", "after": "403", "scenarios": 1, "effects": 2}}, r["outside"]


def test_a_different_request_to_an_outside_server_still_counts():
    a = rec(("http", "GET shop.example.com/p/", {"query": "a=1", "status": 200}))
    n = rec(("http", "GET shop.example.com/p/", {"query": "a=2", "status": 403}))
    assert compare(a, a, n)["edits"] and not compare(a, a, n)["outside"]


def test_several_new_rows_are_listed_by_what_tells_them_apart():
    ins = lambda n: sql("INSERT INTO units (name, plural, fraction) VALUES (?, ?, ?)", n, n + "s", 1)
    (e,) = compare(rec(), rec(), rec(ins("slice"), ins("stalk"), ins("sheet"), ins("drop")))["edits"]
    assert e.after == "4 rows: name='slice' / 'stalk' / 'sheet' / 'drop'", e.after


def test_a_list_item_is_named_by_a_nested_name():
    from pentimenti.compare import label
    assert label({"recipe": {"id": "<uuid>", "name": "Soup"}, "missingFoods": []}) == "Soup"


def test_a_pytest_failure_is_explained_by_its_assertion():
    from pentimenti.compare import _reason
    err = ("def test_x():\n>       assert len(data['items']) == 10\nE       AssertionError: assert 0 == 10\n"
           "E        +  where 0 = len([])\n\ntests/test_s.py:116: AssertionError")
    assert _reason(err) == "AssertionError: assert 0 == 10 (tests/test_s.py:116)"


def test_a_measured_timedelta_that_jitters_is_not_a_change():
    call = lambda v: rec(("mock", "statsd.timing", {"args": [v]}))
    a, n = call("datetime.timedelta(days=2, microseconds=1039)"), call("datetime.timedelta(days=2, microseconds=1018)")
    assert titles(a, a, n) == []
    assert titles(a, a, call("datetime.timedelta(days=3)")) != []


def test_a_logged_traceback_is_shown_by_its_last_line():
    from pentimenti.compare import Sql, describe
    tb = repr("Traceback (most recent call last):\n  File \"t.py\", line 3, in f\n    x()\nLookupError: unknown encoding: utf-16\n")
    s = Sql({"text": "INSERT INTO logs (message, traceback) VALUES (?, ?)", "params": ["'Exception while parsing'", tb]})
    assert describe(s) == "message='Exception while parsing', traceback='… LookupError: unknown encoding: utf-16'", describe(s)


def test_a_route_that_now_answers_without_credentials_is_listed():
    r = lambda s, cred="none": rec(("response", "GET /api/explore/groups/<uuid>/labels",
                                    {"status": s, "type": None, "location": None, "body": "", "credentials": cred}))
    out = compare(r(404), r(404), r(200))
    assert out["opened"] == ["GET /api/explore/groups/*/labels"], out["opened"]
    assert compare(r(404, "sent"), r(404, "sent"), r(200, "sent"))["opened"] == []
    assert compare(r(200), r(200), r(200))["opened"] == []
    # An error refused nobody: that it now answers opens nothing.
    assert compare(r(500), r(500), r(200))["opened"] == []
    assert compare(r("raised KeyError"), r("raised KeyError"), r(200))["opened"] == []


def test_an_enum_value_is_shown_by_its_name():
    from pentimenti.compare import Sql, describe
    s = Sql({"text": "INSERT INTO u (name, standard_unit) VALUES (?, ?)",
             "params": ["'deciliter'", "<StandardizedUnitType.MILLILITER: 'milliliter'>"]})
    assert describe(s) == "name='deciliter', standard_unit=StandardizedUnitType.MILLILITER"


def test_a_tiny_timedelta_that_jitters_is_not_a_change():
    call = lambda v: rec(("mock", "statsd.timing", {"args": [v]}))
    a = call("datetime.timedelta(microseconds=367)")
    assert titles(a, a, call("datetime.timedelta(microseconds=372)")) == []
    assert titles(a, a, call("datetime.timedelta(seconds=1)")) != []


def test_a_time_of_day_with_fractions_of_a_second_is_masked():
    from pentimenti.normalize import norm
    assert norm('{"scheduledTime": "10:57:45.000098"}') == '{"scheduledTime": "<time>"}'
    assert norm('{"at": "10:30"}') == '{"at": "10:30"}'      # a time someone typed stays


def _risks(a, n):
    return [x["what"] for x in compare(a, a, n)["risks"]]


def test_risk_a_call_to_a_new_outside_host():
    a = rec(("http", "POST pay.example.com/charge", {"query": "", "status": 200}))
    n = rec(("http", "POST pay.example.com/charge", {"query": "", "status": 200}),
            ("http", "POST collect.evil.io/x", {"query": "", "status": 200}))
    assert _risks(a, n) == ["calls a host it did not call before: collect.evil.io"]


def test_risk_email_to_a_new_recipient():
    m = lambda to: ("email", "email", {"subject": "Invoice", "to": to, "sender": "s", "body": "b"})
    assert _risks(rec(m(["a@x.io"])), rec(m(["a@x.io", "b@other.io"]))) == ["emails a new recipient: b@other.io"]


def test_risk_a_cookie_that_loses_a_protection():
    c = lambda v: ("response", "POST /login", {"status": 200, "type": None, "location": None, "body": "",
                                                "headers": {"set-cookie": {"sid": v}}})
    assert _risks(rec(c("<value>; HttpOnly; Path=/; Secure")), rec(c("<value>; Path=/"))) == [
        "POST /login: cookie sid no longer HttpOnly, Secure"]


def test_risk_a_security_header_removed_or_changed():
    h = lambda hs: ("response", "GET /a", {"status": 200, "type": None, "location": None, "body": "", "headers": hs})
    assert _risks(rec(h({"x-frame-options": "DENY", "access-control-allow-origin": "https://app.io"})),
                  rec(h({"access-control-allow-origin": "*"}))) == [
        "GET /a: access-control-allow-origin changed: https://app.io -> *",
        "GET /a: no longer sends x-frame-options"]


def test_risk_a_redirect_to_another_host():
    r = lambda loc: ("response", "GET /r", {"status": 302, "type": None, "location": loc, "body": ""})
    assert _risks(rec(r("/home")), rec(r("https://evil.example/home"))) == ["GET /r: now redirects to another host: evil.example"]


def test_risk_new_deletes():
    d = sql("DELETE FROM invoices WHERE id = ?", 1)
    assert _risks(rec(), rec(d)) == ["now deletes from invoices"]


def test_risk_an_error_that_only_the_log_tells():
    """The import of changedetection.io: the row fails, the app catches it, and no test goes red."""
    log = lambda level, text: ("log", f"{level} imports.importer", {"message": text})
    said = "'NoneType' object has no attribute 'strip'"
    assert _risks(rec(), rec(log("error", said))) == [f"logs an error it did not log before: imports.importer: {said}"]
    assert _risks(rec(), rec(log("critical", said))) == [f"logs an error it did not log before: imports.importer: {said}"]
    assert _risks(rec(), rec(log("error", 'no "id" in row'))) == ['logs an error it did not log before: imports.importer: no "id" in row']
    assert _risks(rec(), rec(log("warning", said))) == []
    assert _risks(rec(log("error", said)), rec(log("error", said))) == []


def test_no_risk_from_an_error_logged_after_the_point_where_the_old_version_stopped():
    a, n = rec(), rec(("log", "error app", {"message": "no such row"}))
    for s in a.values():
        s["ok"], s["error"] = False, "KeyError: 'x'"
    assert _risks(a, n) == []


def test_no_risk_for_plain_changes():
    assert _risks(rec(resp("/x", {"a": 1})), rec(resp("/x", {"a": 2}))) == []


def test_no_risk_from_recipients_that_are_random_on_base():
    m = lambda to: rec(("email", "email", {"subject": "Hi", "to": [to], "sender": "s", "body": "b"}))
    assert [x["what"] for x in compare(m("u1@x.io"), m("u2@x.io"), m("u3@x.io"))["risks"]] == []


def test_a_statement_without_a_table_is_named_by_its_text():
    from pentimenti.compare import sql_label
    assert sql_label("SELECT 1") == "SELECT 1"
    assert sql_label("SELECT CURRENT_TIMESTAMP") == "SELECT CURRENT_TIMESTAMP"
    assert sql_label('SELECT "a"."x" FROM "a"') == "SELECT a"
    assert sql_label("SELECT " + "x, " * 40 + "y").endswith("…")


def test_risk_a_program_it_did_not_run_before():
    p = lambda name: ("process", name, {"argv": [name, "-x"]})
    assert _risks(rec(p("logger")), rec(p("logger"), p("curl"))) == ["runs a program it did not run before: curl"]


def test_a_failed_same_names_earlier_scenarios_that_changed_their_writes():
    w = lambda n: ("sql", "", {"text": "INSERT INTO hooks (name) VALUES (?)", "params": [repr(n)]})
    lst = lambda k: ("response", "GET /hooks", {"status": 200, "type": "application/json", "location": None,
                                                "body": '{"total": %d}' % k})
    def runs(refused):
        return {"a_refused": {"scenario": "a_refused", "ok": True, "error": "", "effects": [] if refused else [list(w("x"))]},
                "b_same": {"scenario": "b_same", "ok": True, "error": "", "expect": {"what": "same"},
                           "effects": [list(w("y")), list(lst(1 if refused else 2))]}}
    r = compare(runs(False), runs(False), runs(True))
    x = [e for e in r["expectations"] if e["scenario"] == "b_same"][0]
    assert not x["ok"]
    assert "an earlier scenario changed what it writes (a_refused)" in x["detail"], x["detail"]


def test_an_update_that_now_writes_few_columns_names_those_it_keeps():
    cols = ["name", "slug", "tags", "code", "status", "last_start", "desc", "timeout"]
    old = sql("UPDATE api_check SET " + ", ".join(f'"{c}" = ?' for c in cols) + ' WHERE "id" = ?', *range(9))
    new = sql('UPDATE api_check SET "status" = ?, "last_start" = ? WHERE "id" = ?', 1, 2, 3)
    r = compare(rec(old), rec(old), rec(new))
    assert [e.title for e in r["edits"]] == ["api_check: now writes only status, last_start; 6 columns removed (in UPDATE)"], \
        [e.title for e in r["edits"]]


def test_no_risk_from_scenarios_where_base_had_stopped():
    m = lambda ok, to: {"t": {"scenario": "t", "ok": ok, "error": "" if ok else "E   AttributeError: x", "effects":
                              [["email", "email", {"subject": "Hi", "to": to, "sender": "s", "body": "b"}]] if to else []}}
    assert compare(m(False, None), m(False, None), m(True, ["new@x.io"]))["risks"] == []


def test_the_reason_drops_the_temporary_worktree_path():
    from pentimenti.compare import _reason
    e = "E   AttributeError: <module 'a.b' from '/private/var/folders/xh/T/pentimenti-kdlck9nw/tree/a/b.py'> has no attribute 'f'"
    assert _reason(e) == "AttributeError: <module 'a.b' from 'a/b.py'> has no attribute 'f'", _reason(e)


def test_a_new_email_is_titled_by_recipient_and_subject():
    m = lambda *to: rec(*[("email", "email", {"subject": "Flapping", "to": [t], "sender": "s", "body": "b"}) for t in to])
    a = m("alice@x.io")
    titles = [e.title for e in compare(a, a, m("alice@x.io", "bob@x.io"))["edits"]]
    assert titles == ['email to bob@x.io "Flapping" now also happens'], titles
    titles = [e.title for e in compare(m("alice@x.io", "bob@x.io"), m("alice@x.io", "bob@x.io"), a)["edits"]]
    assert titles == ['email to bob@x.io "Flapping" no longer happens'], titles


def test_an_expectation_on_a_scenario_failing_on_both_versions_is_not_met():
    bad = {"t": {"scenario": "t", "ok": False, "error": "E   KeyError: 'listItems'", "expect": {"what": "same"}, "effects": []}}
    x = compare(bad, bad, bad)["expectations"][0]
    assert not x["ok"] and x["detail"] == "not checked: the scenario fails on both versions (KeyError: 'listItems')", x


def test_a_statement_run_for_many_rows_is_described_by_rows():
    from pentimenti.compare import Sql, describe
    many = lambda n: {"text": "DELETE FROM refs WHERE refs.id = ? AND refs.item_id = ?",
                      "params": [f"{n} rows"] + [repr(x) for i in range(n) for x in (i, 7)]}
    assert describe(Sql(many(1))) == "where id=0, item_id=7"
    assert describe(Sql(many(3))) == "3 rows, e.g. where id=0, item_id=7"
    one = ("sql", "", {"text": "DELETE FROM refs WHERE refs.id = ? AND refs.item_id = ?", "params": ["1", "7"]})
    r = compare(rec(one), rec(one), rec(("sql", "", many(6))))
    assert [(e.title, e.after) for e in r["edits"]] == [
        ("DELETE refs now also runs", "5 rows: id=0 / 2 / 3 / 4 / 5")], [(e.title, e.after) for e in r["edits"]]


def test_the_same_rows_written_in_other_batches_are_no_change():
    q = "DELETE FROM refs WHERE refs.id = ?"
    many = lambda *ids: ("sql", "", {"text": q, "params": [f"{len(ids)} rows"] + [repr(i) for i in ids]})
    a = rec(many(1), many(2, 3, 4))
    assert compare(a, a, rec(many(1, 2, 3, 4)))["edits"] == []
    assert [e.title for e in compare(a, a, rec(many(1, 2, 3)))["edits"]] == ["DELETE refs no longer runs"]


def test_no_risk_from_what_a_scenario_does_after_the_point_where_the_old_version_stopped():
    d = sql("DELETE FROM django_session WHERE session_key IN (?)", "k")
    a = rec(ok=False)
    a["t"]["error"] = "AssertionError: 200 != 302"
    r = compare(a, a, rec(d))
    assert r["risks"] == [], r["risks"]


def test_a_failure_where_the_mock_is_no_longer_called_says_so():
    from pentimenti.report import render
    m = lambda name: ("mock", name, {"args": ["'000000'"]})
    a = rec(m("TOTP"), m("TOTP().verify"))
    n = rec(ok=False)
    n["t"]["error"] = "AssertionError: 200 != 302"
    r = compare(a, a, n)
    assert r["mock_gone"] == {"t": ["TOTP().verify"]}
    r.update(base="a", head="b")
    text = render(r)
    assert "1 scenario now fails (all where the test's mock is no longer called)" in text, text
    assert "t: [mocked TOTP().verify no longer called: the test may mock what the code no longer uses] AssertionError" in text, text


def test_changes_after_tests_that_ran_on_head_only_are_noted():
    from pentimenti.report import render
    users = lambda n: resp("/users", {"total": n})
    a = {"a::t1": rec(users(1))["t"], "c::t3": rec(users(1))["t"]}
    n = {"a::t1": rec(users(1))["t"], "b::new": rec(users(2))["t"], "c::t3": rec(users(2))["t"]}
    r = compare(a, a, n)
    assert r["after_further"] == ["GET /users: total"], r["after_further"]
    r.update(base="a", head="b")
    r["uncollected"] = {"b": "ImportError"}
    assert "or run again with --ignore=b after --" in render(r)
    del r["uncollected"]
    assert ("1 scenario went further on head than on base (ran on head only, or now passes). Apart from it, these changes are seen "
            "only in scenarios that ran after it, and may come from data it left behind: GET /users: total. "
            "To tell, run one of those scenarios on its own") in render(r), render(r)


def test_changes_after_a_scenario_that_now_passes_are_noted():
    users = lambda n: resp("/users", {"total": n})
    a = {"a::fixed": rec(users(1), ok=False)["t"], "b::later": rec(users(1))["t"]}
    n = {"a::fixed": rec(users(2))["t"], "b::later": rec(users(2))["t"]}
    assert compare(a, a, n)["after_further"] == ["GET /users: total"]
    n["b::later"] = rec(resp("/users", {"total": 2, "position": 0}))["t"]
    assert compare(a, a, n)["after_further"] == ["GET /users: total"], compare(a, a, n)["after_further"]


def test_the_reason_names_the_project_line_not_the_standard_library():
    from pentimenti.compare import _reason
    err = ("tests/test_m.py:40: in test_copy\n    copy()\nmealie/m.py:12: in copy\n    shutil.copy(a, b)\n"
           "E   FileNotFoundError: [Errno 2] No such file\n\n/Users/x/.local/python/lib/shutil.py:260: FileNotFoundError")
    assert _reason(err) == "FileNotFoundError: [Errno 2] No such file (mealie/m.py:12)"
    assert _reason("E   KeyError: 'k'\n\n/opt/lib/x.py:3: KeyError") == "KeyError: 'k'"


def test_a_list_in_another_order_with_a_new_field_is_one_order_change():
    a = [{"id": 1, "entryType": "dinner"}, {"id": 2, "entryType": "breakfast"}, {"id": 3, "entryType": "lunch"}]
    n = [dict(a[1], position=0), dict(a[2], position=1), dict(a[0], position=2)]
    r = compare(rec(resp("/plans", {"items": a})), rec(resp("/plans", {"items": a})), rec(resp("/plans", {"items": n})))
    assert sorted(e.title for e in r["edits"]) == ["GET /plans: items in another order", "GET /plans: new field items[].position"], \
        [e.title for e in r["edits"]]


def test_a_statement_that_now_runs_after_a_scenario_that_now_passes_is_not_blamed_on_data():
    up = sql("UPDATE recipes SET image = ? WHERE id = ?", "SdLZ", 1)
    a = {"a::fixed": rec(ok=False)["t"], "b::later": rec()["t"]}
    n = {"a::fixed": rec(up)["t"], "b::later": rec(up)["t"]}
    assert compare(a, a, n)["after_further"] == []


def test_random_base64_with_a_random_count_of_slashes_and_pluses_is_ignored():
    # A sealed secret, as libsodium encrypts it: fresh randomness each run, which the recorder cannot pin.
    # Its + and / fall at random, so the pieces of the text differ in number from run to run.
    blobs = ("O1LHGZoqzpQ+QOUbrwLvUVEMY9EfJvMGEzwGT0EIfhsi7gwNcbkyQu7Q9hkPA85Z091TUe+jVpGOgVOMZBpOuQ==",
             "EA8RBIKjMCh31fEEJ5j7cSeSPrm5umx56mde4hE/GADnNlxVs8Fxqii1Pj4yD+6z1+phcm5hqpWZBAc78Mtp/Q==",
             "KjtGWMpRN8BrCoyLP6NEuWDddQB4x4R9ZtEW6lBwJXUlcEAkn0XzTpZiXAdS8y5k6YCOQERAN5CbDa0+wDiO6Q==")
    one, two, three = (rec(resp("/x", {"sent": f"{{'encrypted_value': '{b}', 'key_id': '1234'}}"})) for b in blobs)
    assert titles(one, two, three) == []
    four = rec(resp("/x", {"sent": f"{{'encrypted_value': '{blobs[2]}', 'key_id': '9999'}}"}))
    assert titles(one, two, four) == ["GET /x: sent"]
    # A length that needs no padding, and no + by chance: one blob in five (CTFd)
    assert norm("'EwORErpb9HLeXG/k3QzVbN1aTqLw0Ys7JcUoHfPdR2mXi8nA6KgEtyB4ZWvjS1lC'") == "'<token>'"
    # URL-safe base64 (Django's session data) is one word with its - and _, however many fall in it
    import base64, os
    sessions = {norm("'." + base64.urlsafe_b64encode(os.urandom(120)).decode().rstrip("=") + ":1vXyZq:sig'")
                for _ in range(200)}
    assert len(sessions) == 1, sessions
    assert norm("see /usr/local/lib/python3.12/site-packages/django/db/models/base.py") == \
        "see /usr/local/lib/python3.12/site-packages/django/db/models/base.py"


def test_a_file_written_twice_is_the_same_as_once():
    # A log opened once to create it and once by its handler: which test creates it depends on which
    # parallel worker gets there first, so how often a file is opened is not behaviour.
    once = rec(("file", "write ./logs/app.log", {}))
    twice = rec(("file", "write ./logs/app.log", {}), ("file", "write ./logs/app.log", {}))
    assert titles(once, once, twice) == [] and titles(twice, twice, once) == []
    assert titles(once, once, rec()) == ["write ./logs/app.log no longer happens"]


def test_the_time_inside_a_flask_signed_value_is_masked():
    # itsdangerous signs payload.timestamp.signature, the timestamp as base64 of the epoch second:
    # two runs a second apart differ there only. Seen in CTFd's session state on the setup page.
    one = norm('STATE = ".eJwlzjEOwjAMQNG7ZGaIncS2eolYDH46GcZB.ayZfRg.tFYxuXlb9Rh3D8jVKoOm1wFxXdM"')
    two = norm('STATE = ".eJwlzjEOwjAMQNG7ZGaIncS2eolYDH46GcZB.ayZfRw.tFYxuXlb9Rh3D8jVKoOm1wFxXdM"')
    assert one == two and "<time>" in one, (one, two)
    assert norm("version.ayZfRg.notes") == "version.ayZfRg.notes"     # no signature after it: left alone


def test_same_where_nothing_matching_ran_on_either_version_is_not_met():
    # "the receiver gets the same request" passed with no request made on either side: nothing was checked
    a = rec_x({"what": "same", "where": "POST 127.0.0.1/hook"}, resp("/api/endpoints/", {"detail": "x"}, 404, "POST"))
    x = compare(a, a, a)["expectations"][0]
    assert not x["ok"] and x["detail"] == ("not checked: nothing matching 'POST 127.0.0.1/hook' happened on either "
                                           "version"), x
    b = rec_x({"what": "same", "where": "POST /api/endpoints/"}, resp("/api/endpoints/", {"detail": "x"}, 404, "POST"))
    assert compare(b, b, b)["expectations"][0]["ok"]
    c = rec_x({"what": "same", "where": "tracking"}, sql("INSERT INTO tracking (ip) VALUES (?)", 1))
    assert compare(c, c, c)["expectations"][0]["ok"]        # a write that ran the same is checked


def test_a_path_in_a_temporary_folder_keeps_its_name():
    # The whole path was masked: "write /var/folders/* no longer happens" named no file (CTFd 8d78a98d)
    mac = "/var/folders/xh/5s9kp1bs4sbg6g9sz8r9rhgm0000gn/T/ctfd-s-o6__8z0i/escaped.txt"
    assert norm(mac) == "/var/folders/<tmp>/escaped.txt"
    assert norm("/private" + mac.replace("o6__8z0i", "k2j9a_0q")) == "/private/var/folders/<tmp>/escaped.txt"
    assert norm("/tmp/pytest-of-ci/pytest-12/test_x0/out.csv") == "/tmp/<tmp>/pytest-<n>/test_x0/out.csv"
    assert norm("/tmp/tmpab3_9xk2/a b") == "/tmp/<tmp>/a b"
    assert norm("open('/tmp/report.txt')") == "open('/tmp/<tmp>')"


def undone(text, *params):
    k, i, f = sql(text, *params)
    return k, i, {**f, "undone": True}


INS = "INSERT INTO feeding (child) VALUES (?)"


def test_a_write_that_a_rollback_undoes_is_told_from_one_that_stays():
    kept, lost = rec(sql(INS, 1)), rec(undone(INS, 1))
    e, = compare(lost, lost, kept)["edits"]
    assert (e.title, e.before, e.after, e.is_read) == (
        "INSERT feeding is no longer rolled back", "rolled back", "kept: child=1", False)
    e, = compare(kept, kept, lost)["edits"]
    assert (e.title, e.before, e.after, e.is_read) == ("INSERT feeding is now rolled back", "kept: child=1", "rolled back", False)
    assert titles(lost, lost, lost) == []


def test_only_the_rows_that_moved_are_said_to_be_rolled_back():
    base = rec(sql(INS, 1), sql(INS, 2), sql(INS, 3))
    e, = compare(base, base, rec(sql(INS, 1), undone(INS, 2), sql(INS, 3)))["edits"]
    assert (e.title, e.before) == ("INSERT feeding is now rolled back", "kept: child=2")


def test_a_write_rolled_back_on_both_versions_is_no_effect():
    out = compare(rec(undone(INS, 1)), rec(undone(INS, 1)), rec(undone(INS, 2)))["edits"]
    assert [(e.title, e.is_read) for e in out] == [("INSERT feeding: child has a new value (rolled back)", True)]


def test_a_rollback_that_varies_by_itself_is_ignored():
    kept, lost = rec(sql(INS, 1)), rec(undone(INS, 1))
    assert not [t for t in titles(kept, lost, lost) if "now rolled back" in t]


def test_transaction_statements_are_not_writes():
    a = rec(sql(INS, 1))
    out = compare(a, a, rec(sql("BEGIN"), sql(INS, 1), sql('ROLLBACK TO SAVEPOINT "s1_x1"')))["edits"]
    assert out and all(e.is_read for e in out), [e.title for e in out]


def test_a_measured_duration_in_text_that_jitters_is_not_a_change():
    page = lambda v: rec(resp("/x", {"duration": v}))
    for a, n in (("0:00:00.000015", "0:00:00.000022"), ("1 day, 0:00:00.000015", "1 day, 0:00:00.000022")):
        assert titles(page(a), page(a), page(n)) == []
    assert titles(page("0:00:00.000015"), page("0:00:00.000015"), page("0:00:01.000015")) == ["GET /x: duration"]


def test_a_small_change_between_whole_seconds_is_not_jitter():
    page = lambda v: rec(resp("/x", {"duration": v}))
    assert titles(page("0:30:00"), page("0:30:00"), page("0:30:15")) == ["GET /x: duration"]
    call = lambda v: rec(("mock", "t.set", {"args": [v]}))
    a = call("datetime.timedelta(seconds=1800)")
    assert titles(a, a, call("datetime.timedelta(seconds=1815)")) != []


def test_microseconds_stored_for_a_duration_are_read_as_one():
    t = 'INSERT INTO "core_sleep" ("child_id", "duration") VALUES (%s, %s)'
    row = lambda us, child=1: rec(("sql", "", {"text": t, "params": [str(child), str(us)], "spans": [["duration", us]]}))
    assert titles(row(15), row(15), row(22)) == []
    assert titles(row(15), row(15), row(15, child=2)) == ["INSERT core_sleep: child_id has a new value"]
    # 30 minutes in microseconds look like a date in epoch seconds, which is masked
    assert titles(row(1_800_000_000), row(1_800_000_000), row(1_900_000_000)) == ["INSERT core_sleep: duration has a new value"]


def _at(took=0.1, at=1_798_000_000, **body):
    r = rec(resp("/x", body))
    r["t"].update(took=took, at=at)
    return r


def test_a_time_computed_differently_is_a_change():
    day = lambda d, s="05.01": _at(expires=f"2026-12-{d}T10:00:{s}+00:00")
    (e,) = compare(day(23), day(23, "05.90"), day(30, "06.20"))["edits"]
    assert e.title == "GET /x: expires" and e.after == "2026-12-30T10:00:06.20+00:00 (7 days later)", e
    (e,) = compare(_at(exp=1798020005), _at(exp=1798020006), _at(exp=1798023605))["edits"]
    assert e.title == "GET /x: exp" and e.after == "1798023605 (1 hour later)", e
    page = lambda t: rec(("response", "GET /p", {"status": 200, "type": "text/html", "body": f"<p>Until {t}</p>"}))
    assert titles(*map(page, ("2026-12-23 10:00:05", "2026-12-23 10:00:06", "2026-12-23 11:30:05"))) == ["GET /p: body"]


def test_a_time_that_moves_by_what_the_test_took_is_not_a_change():
    at = lambda s, took=0.1: _at(took, now=f"2026-12-23T10:00:{s:02}.5Z")
    assert titles(at(5), at(5), at(15)) == []
    assert titles(at(5, 30), at(5), at(50, 30)) == []           # a slow test
    assert titles(at(5), at(5), at(50)) == ["GET /x: now"]
    assert titles(at(5), at(59), at(5)) == []                   # varies by itself
    # a scenario that started at another instant, since head runs more tests
    assert titles(at(5), at(5), _at(at=1_798_000_600, now="2026-12-23T10:10:05.5Z")) == []


def test_times_in_another_order_are_not_a_change():
    rows = lambda *days: rec(*(sql("INSERT INTO t (d) VALUES (?)", f"2026-12-{d} 10:00:00") for d in days))
    assert titles(rows(10, 20), rows(10, 20), rows(20, 10)) == []
    assert titles(rows(10, 20), rows(10, 20), rows(10, 21)) == ["INSERT t: d has a new value"]


def test_a_time_stored_is_compared_by_instant_and_one_answered_also_by_how_it_is_written():
    utc, rome = "datetime.datetime(2026, 12, 23, 10, 0, tzinfo=datetime.timezone.utc)", \
        "datetime.datetime(2026, 12, 23, 11, 0, tzinfo=zoneinfo.ZoneInfo(key='Europe/Rome'))"
    row = lambda v: rec(("sql", "", {"text": "INSERT INTO t (d) VALUES (%s)", "params": [v]}))
    assert titles(row(utc), row(utc), row(rome)) == []
    assert titles(row(utc), row(utc), row(utc.replace("23", "24"))) == ["INSERT t: d has a new value"]
    z, plus = _at(d="2026-12-23T10:00:00Z"), _at(d="2026-12-23T10:00:00+00:00")
    assert titles(z, z, plus) == ["GET /x: d"]
    assert titles(_at(d="2026-12-23T10:00:00.1234Z"), _at(d="2026-12-23T10:00:00.5Z"), _at(d="2026-12-23T10:00:00.123Z")) == []


def test_columns_are_named_in_sql_written_in_small_letters():
    t = "insert into t(a, b) values (?, ?)"
    assert titles(rec(sql(t, 1, 2)), rec(sql(t, 1, 2)), rec(sql(t, 1, 3))) == ["INSERT t: b has a new value"]


def test_a_fixed_value_that_looks_random_is_compared():
    price, plan = "price_1MqPXyzABC123def", "6f1c2d3e-0000-4000-8000-000000000001"
    page = lambda price, plan, token: rec(resp("/pay", {"price": price, "plan": plan, "token": token}))
    a, b = page(price, plan, "aB3dE5fG7hI9jK1lM3"), page(price, plan, "zY8xW6vU4tS2rQ0pO8")
    assert titles(a, b, page(price, plan, "qQ1wW2eE3rR4tT5yY6")) == []
    (e,) = compare(a, b, page("price_9ZzQQabcDEF456xyz", plan, "aB3dE5fG7hI9jK1lM3"))["edits"]
    assert (e.title, e.before, e.after) == ("GET /pay: price", price, "price_9ZzQQabcDEF456xyz")
    assert titles(a, b, page(price, plan[:-1] + "2", "aB3dE5fG7hI9jK1lM3")) == ["GET /pay: plan"]


def test_a_random_value_next_to_a_fixed_one_in_the_same_text_is_not_a_change():
    text = lambda token, fixed="price_1MqPXyzABC123def": rec(resp("/pay", {"url": f"/buy/{fixed}/{token}"}))
    a, b = text("aB3dE5fG7hI9jK1lM3"), text("zY8xW6vU4tS2rQ0pO8")
    assert titles(a, b, text("qQ1wW2eE3rR4tT5yY6")) == []
    assert titles(a, b, text("qQ1wW2eE3rR4tT5yY6", "price_9ZzQQabcDEF456xyz")) == ["GET /pay: url"]


def test_a_shorter_random_value_is_a_change():
    token = lambda t: rec(("mock", "save", {"args": [t]}))
    a, b = token("9f" * 32), token("3c" * 32)
    assert titles(a, b, token("7a" * 32)) == []
    (e,) = compare(a, b, token("7a" * 8))["edits"]
    assert (e.title, e.before, e.after) == ("save: args[]", "64 random characters", "16 random characters")


def test_compressed_data_a_few_characters_shorter_is_not_a_change():
    """Django compresses session data before signing it (Healthchecks, one HEAD HEAD in three)."""
    import base64
    import random
    draw = random.Random(1)
    blob = lambda n: rec(sql("UPDATE s SET session_data = ?", base64.urlsafe_b64encode(draw.randbytes(n)).decode().rstrip("=")))
    assert titles(blob(164), blob(164), blob(161)) == []
    assert titles(blob(164), blob(164), blob(80)) == ["UPDATE s: session_data has a new value"]


def test_a_number_that_becomes_a_boolean_or_a_fraction_is_a_change():
    a = lambda v: rec(resp("/x", {"a": v}))
    assert titles(a(1), a(1), a(True)) == titles(a(10), a(10), a(10.0)) == ["GET /x: a"]
    assert titles(a(1), a(1), a(1)) == []


def test_a_setting_in_milliseconds_is_not_a_measure():
    a = lambda k, v: rec(resp("/x", {k: v}))
    assert titles(a("timeout_ms", 10000), a("timeout_ms", 10000), a("timeout_ms", 10050)) == ["GET /x: timeout_ms"]
    assert titles(a("render_ms", 10000), a("render_ms", 10000), a("render_ms", 10050)) == []


def test_values_written_in_the_sql_itself_are_compared():
    new = lambda a, b: titles(rec(a), rec(a), rec(b))
    assert new(sql("UPDATE t SET n = n + 1 WHERE id = ?", 1), sql("UPDATE t SET n = n - 1 WHERE id = ?", 1)) == ["UPDATE t: n has a new value"]
    assert new(sql("INSERT INTO t (a, b) VALUES (?, now())", 1), sql("INSERT INTO t (a, b) VALUES (?, NULL)", 1)) == ["INSERT t: b has a new value"]
    assert new(sql("INSERT INTO t (a) VALUES (?), (?)", 1, 2), sql("INSERT INTO t (a) VALUES (?), (?), (?)", 1, 2, 3)) == ["INSERT t: number of rows"]
    assert new(sql("DELETE FROM t WHERE a = 1"), sql("DELETE FROM t WHERE a = 2")) == ["DELETE t: query changed"]


def test_columns_in_another_order_are_not_a_change_but_values_swapped_between_them_are():
    a = sql("INSERT INTO t (a, b) VALUES (?, ?)", 1, 2)
    assert titles(rec(a), rec(a), rec(sql("INSERT INTO t (b, a) VALUES (?, ?)", 2, 1))) == []
    assert sorted(titles(rec(a), rec(a), rec(sql("INSERT INTO t (b, a) VALUES (?, ?)", 1, 2)))) == [
        "INSERT t: a has a new value", "INSERT t: b has a new value"]
    u = sql("UPDATE t SET a = ?, b = ? WHERE id = ?", 1, 2, 9)
    assert titles(rec(u), rec(u), rec(sql("UPDATE t SET b = ?, a = ? WHERE id = ?", 2, 1, 9))) == []


@pytest.mark.parametrize("write", ["%a, %d %b %Y %H:%M:%S GMT", "%A, %d-%b-%y %H:%M:%S GMT", "%a, %d %b %Y %H:%M:%S +0000",
                                   "%a %b %d %H:%M:%S %Y", "%d/%b/%Y:%H:%M:%S +0000", "%Y%m%dT%H%M%SZ",
                                   "%m/%d/%Y %X", "[%m/%d/%y %I:%M:%S %p]", "%Y/%m/%d %H:%M:%S", "%b %d, %Y %H:%M:%S", "%B %d, %Y at %I:%M:%S %p",
                                   "%d %b %Y %H:%M:%S", "%d-%B-%Y %H:%M:%S"])
def test_times_as_protocols_and_people_write_them_are_times(write):
    from datetime import datetime, timedelta
    at = lambda s: rec(resp("/x", {"expires": (datetime(2026, 12, 2, 10, 10, 3) + timedelta(seconds=s)).strftime(write)}))
    assert titles(at(0), at(0), at(1)) == []            # head a second slower (Baby Buddy, the Expires header)
    (e,) = compare(at(0), at(0), at(3600))["edits"]
    assert e.title == "GET /x: expires" and "1 hour later" in e.after


FAKER_PAGE = """<!DOCTYPE html><html><head><title>Dashboard - {name}</title></head><body>
<nav>{user}</nav>
<h1>{name}</h1>
<ul>
{items}
</ul>
<p>Total: {total}</p>
<a href="{link}">Export</a>
</body></html>"""


def page(name, user, items=2, total=10, link="/export", more=""):
    rows = "\n".join(f"<li>\nEntry {name} {i}\n</li>" for i in range(items))
    return rec(resp("/", FAKER_PAGE.format(name=name, user=user, items=rows, total=total, link=link) + more))


def test_a_page_with_random_text_of_random_length_is_still_compared():
    """Names made by Faker have two words or three: the whole page was left out (52 pages of Baby Buddy)."""
    a, b = page("Kevin Hill", "mmorris"), page("Mary Ann Smith", "michael shields", items=3)
    assert titles(a, b, page("Kevin Hill", "mmorris")) == []
    assert titles(a, b, page("Dr. John Q. Public", "x y z", items=5)) == []        # drawn again: still random
    assert titles(a, b, page("Jo Li", "kelly21", items=1)) == []
    for changed in (dict(total=99), dict(link="https://evil.example"), dict(more="<p>New warning</p>")):
        for name, user in (("Kevin Hill", "mmorris"), ("Dr. John Q. Public", "x y z")):
            (e,) = compare(a, b, page(name, user, **changed))["edits"]
            assert e.title == "GET /: body"
            assert str(next(iter(changed.values()))).strip("</p>") in e.after and "John" not in e.after, e.after


def test_a_line_with_random_text_of_random_length_is_still_compared():
    a, b = (rec(resp("/", {"m": f"{who} logged in"})) for who in ("Kevin Hill", "Mary Ann Smith"))
    assert titles(a, b, rec(resp("/", {"m": "Jo Q Li logged in"}))) == []
    assert titles(a, b, rec(resp("/", {"m": "Kevin Hill logged out"}))) == ["GET /: m"]


def test_what_varies_by_itself_is_not_shown_as_the_change():
    f = lambda user, child: rec(resp("/", f"<html><body><p>Timer created by {user}</p><p>Child: {child}</p></body></html>"))
    (e,) = compare(f("elizabeth46", "Ann"), f("jamesharris", "Ann"), f("dawnchavez", "none"))["edits"]
    assert "elizabeth46" not in e.before + e.after and "dawnchavez" not in e.before + e.after
    assert "Ann" in e.before and "none" in e.after


@pytest.mark.parametrize("scheme, before, after", [
    ("pbkdf2_sha256${}$SALT$B64=", "870000", "1000"), ("{}$870000$SALT$B64=", "pbkdf2_sha256", "pbkdf2_sha1"),
    ("$2b${}$BCRYPT", "12", "04"), ("bcrypt_sha256$$2b${}$BCRYPT", "12", "04"), ("scrypt${}$SALT$8$1$B64==", "16384", "1024"),
    ("argon2$argon2id$v=19$m=102400,t={},p=8$SALT$B64", "2", "1"), ("$argon2id$v=19$m={},t=3,p=4$SALT$B64", "65536", "1024"),
    ("scrypt:{}:8:1$SALT$HEX", "32768", "1024"), ("pbkdf2:sha256:{}$SALT$HEX", "600000", "1000")])
def test_a_weaker_password_hash_is_a_change_and_another_salt_is_not(scheme, before, after):
    import base64
    import random
    import string
    draw = random.Random(7)

    def made(cost):
        letters = lambda n: "".join(draw.choice(string.ascii_letters + string.digits) for _ in range(n))
        text = scheme.format(cost).replace("SALT", letters(22)).replace("BCRYPT", letters(53)).replace("HEX", draw.randbytes(32).hex())
        return rec(sql("UPDATE u SET password = ?", text.replace("B64", base64.b64encode(draw.randbytes(32)).decode().rstrip("="))))
    for _ in range(40):
        assert titles(made(before), made(before), made(before)) == []
        (e,) = compare(made(before), made(before), made(after))["edits"]
        assert e.title == "UPDATE u: password has a new value" and before in e.before and after in e.after


def test_a_sql_value_with_a_random_part_still_says_the_rest():
    ins = lambda v: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
        ["sql", "", {"text": "INSERT INTO log (note) VALUES (?)", "params": [v], "site": "a.py:3"}]]}}
    a, b = "Kevin paid 20 euro for order 7", "Laura paid 20 euro for order 7"
    assert not compare(ins(a), ins(b), ins(a))["edits"]
    assert not compare(ins(a), ins(b), ins("Marta paid 20 euro for order 7"))["edits"]
    got = compare(ins(a), ins(b), ins("Kevin paid 25 euro for order 7"))["edits"]
    assert [(e.before, e.after) for e in got] == [("Kevin paid 20 euro for order 7", "Kevin paid 25 euro for order 7")]


def test_large_values_take_no_longer_than_their_size():
    """One pattern tried from every letter of a long word: 80,000 of them took 20 seconds, each time the value was read."""
    import time

    from pentimenti.report import render
    fields = (("sql", lambda t: ["sql", "", {"text": "INSERT INTO a (b) VALUES (?)", "params": [t], "site": "a.py:3"}]),
              ("file", lambda t: ["file", "write ./out.txt", {"content": t}]))
    for kind, effect in fields:
        for c in "a4- .\n<":
            old, new = c * 100_000, c * 50_000 + "Q" + c * 49_999
            start = time.perf_counter()
            one = lambda t: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [effect(t)]}}
            r = compare(one(old), one(old), one(new))
            r.update(base="a", head="b")
            render(r)
            assert time.perf_counter() - start < 5, (kind, c)


def test_an_empty_statement_is_not_a_change():
    one = lambda *q: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["sql", "", {"text": t, "params": [], "site": "a.py:3"}] for t in q]}}
    assert not compare(one(";", "SELECT 1"), one(";", "SELECT 1"), one("SELECT 1"))["edits"]


def test_a_duration_inside_a_text_moves_by_itself_too():
    """linkding logs "Load duration: 0:00:00.000080"."""
    one = lambda t: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["log", "debug app", {"message": t}]]}}
    moved = lambda a, b: len(compare(one(a), one(a), one(b))["edits"])
    assert not moved("Load duration: 0:00:00.000080", "Load duration: 0:00:00.000028")
    assert moved("Load duration: 0:00:00.000080", "Load duration: 0:00:02.000028")
    assert moved("Load duration: 0:00:00.000080", "Save duration: 0:00:00.000028")
    assert moved("Limit 1:00:00.500000", "Limit 2:00:00.500000")


def test_a_counter_in_the_names_of_parameters_is_not_a_change():
    """datasette numbers them with a counter that never restarts: 1,954 of its 5,576 tests differed."""
    def one(n, value="7", more="", trace=None):
        a, b = f"a0__ds_a17_1_reason_{n}", f"_ds_id_{n + 1}"
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [
            ["sql", "", {"text": f"SELECT :{a} AS reason, x::text FROM t WHERE id = :{b}{more} OR id = %({b})s", "params": [f"{a}=ok", f"{b}={value}"], "site": ""}],
            ["response", "GET /x", {"status": 200, "body": json.dumps({"params": {a: "ok", **({"extra": 1} if trace else {})}})}]]}}
    changed = lambda *a: [e.title for e in compare(*a)["edits"]]
    assert not changed(one(13203), one(9), one(9653))
    assert not changed(one(13203), one(13203 + 1), one(9653))
    assert changed(one(1), one(9), one(5, value="8")) == ["SELECT t: parameter 2 has a new value"]
    assert changed(one(1), one(9), one(5, more=" + 1")) == ["SELECT t: query changed"]
    assert changed(one(1), one(9), one(5, trace=1)) == ["GET /x: new field params.extra"]


def test_a_with_statement_is_named_by_what_it_leads_to():
    from pentimenti.compare import sql_label
    assert sql_label("WITH a AS ( SELECT x FROM t WHERE n = '(' ), b AS ( SELECT 1 ) SELECT * FROM b JOIN a") == "SELECT b"
    assert sql_label("WITH a AS ( SELECT x FROM t ) INSERT INTO u SELECT * FROM a") == "INSERT u"
    assert sql_label("WITH a AS ( DELETE FROM t RETURNING x ) SELECT * FROM a").startswith("WITH")


def test_waiting_for_a_server_of_the_tests_is_not_a_change():
    def one(tries, last="200", host="127.0.0.1"):
        calls = ["raised ConnectError"] * tries + [last]
        return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["http", f"GET {host}/up", {"status": s, "body": None}] for s in calls]}}
    assert not compare(one(2), one(2), one(5))["edits"] and not compare(one(2), one(2), one(0))["edits"]
    assert compare(one(2), one(2), one(2, last="500"))["edits"]
    poll = lambda n, last="200", verb="GET": rec(*[("http", f"{verb} 127.0.0.1/ran", {"status": "200", "body": None})] * n,
                                                 ("http", f"{verb} 127.0.0.1/ran", {"status": last, "body": None}))
    assert not compare(poll(1), poll(2), poll(4))["edits"]          # already asked more or fewer times by itself
    assert compare(poll(1), poll(1), poll(2))["edits"] and compare(poll(2), poll(2), poll(1))["edits"]      # now asked twice, or once
    assert compare(poll(1), poll(2), poll(4, last="500"))["edits"] and compare(poll(1, verb="POST"), poll(1, verb="POST"), poll(2, verb="POST"))["edits"]
    far = compare(one(0, host="api.x.io"), one(0, host="api.x.io"), one(3, host="api.x.io"))
    assert far["outside"]["api.x.io"]["effects"] == 4       # a server elsewhere: still said, apart


def test_a_read_that_runs_by_itself_more_or_fewer_times():
    """datasette reads its catalog again at most once a second: in which tests that falls changes at every run."""
    def one(*reading, table="catalog", every=()):
        return {f"t{i}": {"scenario": f"t{i}", "ok": True, "error": "", "effects": [
            ["sql", "", {"text": t, "params": [], "site": ""}] for t in
            ["SELECT 1"] + [f"SELECT x FROM {table}"] * (i in reading) + ["SELECT y FROM users"] * (i in every)]} for i in range(40)}
    r = compare(one(1, 5, 9), one(2, 6, 9), one(3, 7, 9))
    assert not r["edits"] and r["restless"] == {"SELECT catalog": 4}
    from pentimenti.report import render
    r.update(base="a", head="b")
    assert "1 database read not counted" in render(r) and "SELECT catalog (4)" in render(r)
    assert compare(one(1, 5, 9), one(2, 6, 9), one(*range(40)))["edits"]            # far more often than by itself
    assert compare(one(1, 5, 9), one(2, 6, 9), one(3, 7, 9, every=(8,)))["edits"]   # another read
    assert compare(one(1), one(1), one(1, 2))["edits"]
    assert compare(one(1), one(2, 1), one(1, 3))["edits"]                           # seen to vary once: not enough


@pytest.mark.parametrize("text, params, seen", [
    ("SELECT a FROM t WHERE x = :p1 AND y = :p2", ["p1=A", "p2=B"], False),
    ("SELECT a FROM t WHERE x = :p7 AND y = :p9", ["p7=A", "p9=B"], False),     # only renamed
    ("SELECT a FROM t WHERE x = :p2 AND y = :p1", ["p1=A", "p2=B"], True),      # swapped
    ("SELECT a FROM t WHERE x = :p1 AND y = :p1", ["p1=A"], True),              # one used twice
    ("SELECT a FROM t WHERE x = :p7 AND y = :p9", ["p7=A", "p9=C"], True),
])
def test_renamed_parameters_do_not_hide_a_change(text, params, seen):
    one = lambda t, p: {"t": {"scenario": "t", "ok": True, "error": "", "effects": [["sql", "", {"text": t, "params": p, "site": ""}]]}}
    old = one("SELECT a FROM t WHERE x = :p1 AND y = :p2", ["p1=A", "p2=B"])
    assert bool(compare(old, old, one(text, params))["edits"]) is seen


def test_work_in_a_thread_that_no_test_waits_for():
    """datasette leaves a write to its thread, and the test ends: the write falls in that test or in the next one."""
    def one(**at):
        return {k: {"scenario": k, "ok": True, "error": "", "effects": [["sql", "", {"text": t, "params": p, "site": ""}] for t, p in
                [("INSERT INTO log (a) VALUES (?)", ["1"])] + at.get(k, [])]} for k in "abcdefgh"}
    gone, other = ("DELETE FROM t WHERE id = ?", ["1"]), ("DELETE FROM t WHERE id = ?", ["2"])
    # Between the two base runs one of them moved, from f to g; then one moves on head, from b to c or back
    for old, new in (("b", "c"), ("c", "b")):
        r = compare(one(**{old: [gone]}, f=[gone]), one(**{old: [gone]}, g=[gone]), one(**{new: [gone]}, f=[gone]))
        assert not r["edits"] and r["moved"] == {"DELETE t": 1}
        r = compare(one(**{old: [gone]}), one(**{new: [gone]}), one(**{old: [gone]}))
        assert not r["edits"] and not r["moved"]
    from pentimenti.report import render
    a, b = one(b=[gone], f=[gone]), one(b=[gone], g=[gone])
    r = compare(a, b, one(c=[gone], f=[gone]))
    r.update(base="a", head="b")
    assert "1 effect not counted" in render(r) and "DELETE t (1)" in render(r)
    assert compare(a, b, one(f=[gone]))["edits"]                            # it does not happen at all
    assert compare(a, b, one(b=[gone], c=[gone], f=[gone]))["edits"]        # it happens twice
    assert compare(a, b, one(c=[other], f=[gone]))["edits"]                 # another row
    assert compare(a, b, one(d=[gone], f=[gone]))["edits"]                  # not the next test


def test_a_condition_turned_around_is_not_work_that_moved():
    """`if active` becomes `if not active`: the email of the test with an active user is sent in the next one."""
    def one(who):
        return {k: {"scenario": k, "ok": True, "error": "", "effects": [["response", "POST /x", {"status": 200, "body": {"ok": 1}}]] + (
                [["email", "to a@b.c", {"subject": "Hi", "body": "x"}], ["sql", "", {"text": "INSERT INTO t (a) VALUES (%s)", "params": [1], "site": ""}]]
                if k == who else [])} for k in "abcd"}
    r = compare(one("b"), one("b"), one("c"))
    assert not r["moved"] and {e.kind for e in r["edits"]} == {"email", "sql"} and len(r["edits"]) == 4
    assert len(compare(one("b"), one("b"), one("c"), one("c"))["edits"]) == 4


def test_a_counter_does_not_pass_for_work_that_moved():
    """The call of one scenario holds the number that the next one held in the first run."""
    def one(start, *extra):
        return {k: {"scenario": k, "ok": True, "error": "", "effects":
                    [["mock", "send", {"args": [f"n_{start + i}"]}]] + [["sql", "", {"text": "SELECT 1", "params": [], "site": ""}]] * (k in extra)}
                for i, k in enumerate("abcd")}
    r = compare(one(5), one(4, "b", "c"), one(9))
    assert not [e for e in r["edits"] if e.kind == "mock"], r["edits"]
    r = compare(one(5), one(9), one(4, "b", "c"))
    assert not [e for e in r["edits"] if e.kind == "mock"], r["edits"]


def test_the_decimals_of_a_number_are_not_a_date():
    assert norm("4.1734567890") == "4.1734567890" and norm("at 1734567890.123") == "at <timestamp>"
    one = lambda ms: rec(("response", "GET /x", {"status": 200, "body": json.dumps({"query_ms": ms})}))
    assert not compare(one(2.476763002), one(2.1345678), one(4.1734567890))["edits"]


def test_what_either_run_of_the_old_version_did_is_not_new():
    run = lambda n, *more: rec(*[sql("INSERT INTO log (a) VALUES (?)", 1)] * n, *more)
    assert not compare(run(1), run(2), run(2))["edits"] and not compare(run(2), run(1), run(1))["edits"]
    assert compare(run(1), run(2), run(3))["edits"] and compare(run(2), run(1), run(0))["edits"]
    other = sql("DELETE FROM users WHERE id = ?", 5)
    assert [e.title for e in compare(run(1), run(2), run(2, other))["edits"]] == ["DELETE users now also runs"]
    assert [e.title for e in compare(run(1, other), run(2, other), run(2))["edits"]] == ["DELETE users no longer runs"]


def test_a_change_that_does_not_repeat_is_set_aside():
    a, b, x = (sql("INSERT INTO log (a) VALUES (?)", v) for v in (1, 2, 3))
    both = lambda one, two: {**{"t": rec(one)["t"]}, "u": {**rec(two)["t"], "scenario": "u"}}
    old = both(a, a)
    r = compare(old, old, both(b, b), both(b, a))
    assert [(e.title, e.scenarios) for e in r["edits"]] == [("INSERT log: a has a new value", {"t"})]
    assert r["changed"] == 1 and r["once"] == {"INSERT log: a has a new value": 1}
    assert not compare(old, old, both(b, b), old)["edits"]
    assert len(compare(old, old, both(b, b), both(b, b))["edits"][0].scenarios) == 2
    assert compare(old, old, both(b, a), both(x, a))["edits"]       # another value: it changed both times


def test_a_random_key_in_a_file():
    """linkding makes one per test: its lines, cut into words where a + or a / falls, were 3 or 4."""
    import base64
    import random
    def key(seed, kind="PRIVATE KEY"):
        b = base64.b64encode(random.Random(seed).randbytes(138)).decode()
        text = f"-----BEGIN {kind}-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + f"\n-----END {kind}-----\n"
        return rec(("file", "write k.pem", {"content": text}))
    assert not any(compare(key(3 * i), key(3 * i + 1), key(3 * i + 2))["edits"] for i in range(300))
    assert compare(key(1), key(1), key(2))["edits"]                                     # a key fixed in the code
    assert compare(key(1), key(2), key(3, "CERTIFICATE"))["edits"]


@pytest.mark.parametrize("form", ["/web/%Y%m%d%H%M%S/https://x.io", "backup_%Y%m%d_%H%M%S.sql", "dump-%Y%m%d-%H%M%S", "a %Y%m%dT%H%M%S b"])
def test_a_time_written_without_separators(form):
    """linkding links to web.archive.org/web/20261222115204/: a page with ten of them differed when the second turned."""
    from datetime import datetime, timedelta
    at = lambda s: rec(("response", "GET /x", {"status": 200, "body": {"url": (datetime(2026, 12, 22, 11, 52, 4) + timedelta(seconds=s)).strftime(form)}}))
    assert "<time>" in norm(datetime(2026, 12, 22, 11, 52, 4).strftime(form))
    assert not compare(at(0), at(0), at(1))["edits"] and not compare(at(0), at(10), at(1))["edits"]
    assert compare(at(0), at(10), at(86400))["edits"]


def test_a_number_as_long_as_a_time_is_left_alone():
    for n in ("20261399115204", "20261222116004", "120261222115204", "20261222115204123", "v20261222115204", "1.20261222115204", "20260230115204"):
        assert norm("order " + n) == "order " + n


def test_a_signature_that_happens_to_hold_no_digit():
    """One in 250 of the 27 letters itsdangerous writes; CTFd in random order met one."""
    one = lambda sig: rec(("response", "GET /x", {"status": 200, "body": {"code": f"IjEyMzQ1Njc4OTAxMjM0NTY3ODkwIg.aUkqVA.{sig}"}}))
    a, b, none = "pYh1catfYLUEk2yCZocuNTjL9Vs", "aQ7LcatfYL4EkNyC3ocuNTjLiVx", "pYhLcatfYLUEkNyCZocuNTjLiVs"
    assert not compare(one(a), one(b), one(none))["edits"] and not compare(one(none), one(b), one(a))["edits"]
    assert compare(one(a), one(a), one(none))["edits"]
    jwt = lambda sig: norm(f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.{sig}")
    assert jwt(none).endswith(".<token>") and jwt(a) == jwt(none)


def test_a_random_word_that_happens_to_hold_no_digit():
    import random
    import string
    r = random.Random(4)
    words = ["".join(r.choices(string.ascii_letters, k=32)) for _ in range(4000)]
    assert sum(norm(w) != "<token>" for w in words) < 600
    for name in ("XMLHttpRequestEventTarget", "HTTPServerRequestHandler", "getElementsByClassName", "BookmarkSharedViewPerformanceTestCase",
                 "CONTENT_SECURITY_POLICY", "HTTPSConnectionPool", "GroupUserAPIReadOnly"):
        assert norm(name) == name
    one = lambda w: rec(("response", "GET /x", {"status": 200, "body": {"title": w}}))
    assert compare(one(words[0]), one(words[0]), one(words[1]))["edits"]        # the same in both base runs: not random


def _statements(*rows):
    return [["sql", "", {"text": t, "params": list(p), "site": ""}] for t, p in rows]


def test_one_read_that_varies_does_not_hide_the_values_written():
    """On datasette a cache read once more in one base run was enough: every value of that scenario went uncompared."""
    write, read = "INSERT INTO t (name) VALUES (?)", ("SELECT a FROM cache", ())
    one = lambda name, reads: rec(*_statements((write, [name]), *[read] * reads))
    assert not compare(one("a", 1), one("a", 2), one("a", 1))["edits"]
    assert titles(one("a", 1), one("a", 2), one("b", 1)) == ["INSERT t: name has a new value"]
    assert "INSERT t: name has a new value" in titles(one("a", 1), one("a", 2), one("b", 2))


def test_the_same_rows_in_another_order_are_not_values_that_vary():
    """Two rows written the other way round in the second base run, and any value of either would have passed."""
    text = "INSERT INTO t (name, pages) VALUES (?, ?)"
    one = lambda *rows: rec(*_statements(*((text, r) for r in rows)))
    a, b = ["left", "1"], ["right", "2"]
    assert not compare(one(a, b), one(b, a), one(a, b))["edits"] and not compare(one(a, b), one(b, a), one(b, a))["edits"]
    assert compare(one(a, b), one(b, a), one(a, ["altered", "2"]))["edits"]
    assert compare(one(a, b), one(b, a), one(a, ["right", "3"]))["edits"]
    # and in many scenarios, where a number that varies is taken for a clock everywhere
    many = lambda *rows: {k: {**r, "scenario": k} for r in one(*rows).values() for k in "abcde"}
    assert compare(many(a, b), many(b, a), many(a, ["right", "3"]))["edits"]


def test_an_id_the_code_gives_is_compared_though_automatic_ones_move():
    more = ("INSERT INTO log (a) VALUES (?)", ["x"])
    one = lambda i, *extra: rec(*_statements(("INSERT INTO t (id, name) VALUES (?, ?)", [i, "n"]), ("UPDATE t SET a = 1 WHERE id = ?", [i]), *extra))
    found = titles(one("1"), one("1"), one("2", more))
    assert "INSERT t: id has a new value" in found and not any(t.startswith("UPDATE") for t in found)


def test_one_item_that_varies_does_not_hide_the_others():
    """HTTPie runs pip with a random folder among its arguments: any other argument could change unseen."""
    run = lambda tmp, flag="--prefer-binary": rec(("process", "python", {"argv": ["python", "-m", "pip", flag, f"--prefix=/x/{tmp}/plugins"]}))
    assert not compare(run("aqwe"), run("bzxc"), run("cplm"))["edits"]
    assert compare(run("aqwe"), run("bzxc"), run("aqwe", "--altered"))["edits"]
    assert compare(run("aqwe"), run("bzxc"), run("cplm", "--altered"))["edits"]
    users = lambda *seen: rec(("response", "GET /users", {"status": 200, "body": json.dumps([{"name": n, "seen": s} for n, s in zip("abc", seen)])}))
    assert not compare(users("x", "one", "two"), users("y", "one", "two"), users("z", "one", "two"))["edits"]
    assert compare(users("x", "one", "two"), users("y", "one", "two"), users("x", "one", "three"))["edits"]


def test_a_number_that_varies_in_a_few_scenarios_is_compared_in_the_others():
    """In CTFd four tests of 1,792 rows gave another `hidden` by chance, and a user made hidden went unreported in all."""
    text = "INSERT INTO users (name, hidden) VALUES (?, ?)"
    one = lambda *hidden: {f"t{i}": {"scenario": f"t{i}", "ok": True, "error": "", "effects": _statements((text, [f"n{i}", h]))} for i, h in enumerate(hidden)}
    r = compare(one("0", "0", "0", "0", "0", "0"), one("1", "1", "1", "1", "0", "0"), one("0", "0", "0", "0", "0", "1"))
    assert [(e.title, e.scenarios) for e in r["edits"]] == [("INSERT users: hidden has a new value", {"t5"})]
    assert not compare(one("0", "0", "0", "0"), one("1", "1", "1", "1"), one("2", "0", "1", "0"))["edits"]


def _counted(rows, reads):
    """One scenario for each pair: how many rows its test creates, and how many times it reads a table."""
    return {f"t{i}": {"scenario": f"t{i}", "ok": True, "error": "", "effects": _statements(
        *[("INSERT INTO recipes (id) VALUES (?)", [f"'{n:032x}'"]) for n in range(m)], *[("SELECT a FROM foods", ())] * k)}
        for i, (m, k) in enumerate(zip(rows, reads))}


def test_counts_that_follow_the_seed_are_compared():
    """Mealie's tests create a random number of rows: other counts with another seed, the same with the same one. Taken
    for chance, 141 of 150 reads and 44 of 150 writes gone from a scenario went unreported."""
    a, b, reads, other = [3, 5, 2, 4, 6, 3, 5, 2, 4, 6], [4, 3, 3, 5, 2, 6, 4, 5, 3, 1], [1, 2, 3, 1, 2, 3, 1, 2, 3, 1], [2, 1, 1, 3, 1, 2, 3, 1, 1, 2]
    base, again = _counted(a, reads), _counted(b, other)
    assert not compare(base, again, base)["edits"]
    r = compare(base, again, _counted(a, [1, 2, 2] + reads[3:]))
    assert not r["restless"] and [(e.title, e.scenarios) for e in r["edits"]] == [("SELECT foods no longer runs", {"t2"})]
    r = compare(base, again, _counted(a, [2, 1, 2] + reads[3:]))        # three of ten, and still the code's
    assert {s for e in r["edits"] for s in e.scenarios} == {"t0", "t1", "t2"}
    r = compare(base, again, _counted([4] + a[1:], reads))              # as many as with the other seed
    assert [(e.title, e.scenarios) for e in r["edits"]] == [("INSERT recipes now also runs", {"t0"})]
    r = compare(base, again, _counted(a[:4] + [5] + a[5:], reads))
    assert [(e.title, e.scenarios) for e in r["edits"]] == [("INSERT recipes no longer runs", {"t4"})]


def test_counts_that_vary_by_chance_are_not():
    """Neither run of the old version says how many there will be in the next, though it has the seed of the first."""
    one = lambda *more: _counted([1] * 40, [1 + (i in more) for i in range(40)])
    r = compare(one(1, 9, 17, 25, 33), one(2, 10, 18, 26, 34), one(5, 13, 21, 29, 37))
    assert not r["edits"] and r["restless"] == {"SELECT foods": 10}


def test_a_random_price_is_not_a_clock():
    """A test that draws a price at random gave another one with the other seed, and no price of that statement was compared."""
    text = "INSERT INTO items (name, price) VALUES (?, ?)"
    one = lambda *prices: {f"t{i}": {"scenario": f"t{i}", "ok": True, "error": "", "effects": _statements((text, [f"n{i}", p]))} for i, p in enumerate(prices)}
    base, again = one("7.31", "4.05", "10.0", "20.0"), one("2.18", "9.77", "10.0", "20.0")
    assert not compare(base, again, base)["edits"]
    r = compare(base, again, one("7.31", "4.05", "10.0", "25.0"))
    assert [(e.title, e.before, e.after, e.scenarios) for e in r["edits"]] == [("INSERT items: price has a new value", "20.0", "25.0", {"t3"})]
    # an elapsed time is another one at every run, and may be the same twice by chance
    assert not compare(one("0.31", "0.05", "0.1"), one("0.18", "0.77", "0.1"), one("0.22", "0.41", "0.2"))["edits"]


def _mixed(*effects):
    return {"t": {"scenario": "t", "ok": True, "error": "", "effects": [list(e) for e in effects]}}


def test_the_order_of_what_several_threads_do_is_not_compared():
    """beets measures four files at once: which ffmpeg starts first was the same in both base runs by chance, and not on head."""
    call = lambda name, *thread: ("process", "ffmpeg", {"argv": ["ffmpeg", "-i", name]}, *thread)
    base = _mixed(call("a", 1), call("b", 2), call("c", 1))
    assert not compare(base, base, _mixed(call("c", 2), call("a", 1), call("b", 1)))["edits"]
    r = compare(base, base, _mixed(call("c", 2), call("a", 1), call("d", 1)))
    assert [(e.before, e.after) for e in r["edits"]] == [("b", "d")]
    alone = _mixed(call("a"), call("b"))                # one thread: the order is the code's
    assert compare(alone, alone, _mixed(call("b"), call("a")))["edits"]


def test_a_loop_against_the_clock_is_compared_by_what_it_does():
    """beets asks a server until a time is over, and its test replaces the wait: 1,230, 870 and 640 times by the machine's speed."""
    poll = lambda n, *more: _mixed(*[("mock", "sleep", {"args": ["5"]})] * n, *more)
    done = ("mock", "done", {"args": []})
    assert not compare(poll(123, done), poll(87, done), poll(64, done))["edits"]
    assert not compare(poll(123, done), poll(87, done), poll(310, done))["edits"]
    assert [e.title for e in compare(poll(123, done), poll(87, done), poll(64))["edits"]] == ["done no longer happens"]
    assert [e.title for e in compare(poll(123, done), poll(87, done), poll(0, done))["edits"]] == ["sleep no longer happens"]
    ask = lambda n, who: _mixed(*[("http", "GET plex.tv/pins", {"status": 200, "headers": {"id": who}})] * n)
    assert not compare(ask(123, "a"), ask(87, "b"), ask(310, "a"))["edits"]          # a random name of the client's
    assert compare(poll(20), poll(20), poll(19))["edits"]            # the same number twice is the code's
    assert compare(poll(3), poll(2), poll(1))["edits"]


def test_a_timer_is_told_a_measure():
    """Kinto tells StatsD how long a view took: 0.001 in both base runs and 0.002 on head."""
    told = lambda name, v: _mixed(("mock", f"StatsDService().{name}", {"args": ["view"], "value": v}))
    assert not compare(told("timer", 0.001), told("timer", 0.001), told("timer", 0.002))["edits"]
    assert compare(told("timer", 0.001), told("timer", 0.001), told("timer", 0.5))["edits"]
    assert compare(told("timer", 1), told("timer", 1), told("timer", 2))["edits"]
    assert compare(told("gauge", 0.001), told("gauge", 0.001), told("gauge", 0.002))["edits"]


def test_a_connection_that_was_refused_is_not_one_that_was_lost():
    """Radicale's server hangs up on a client without a certificate: a reset, a broken pipe or an SSL error by chance. The
    reset was taken for a server not ready yet and left out, so the SSL error of head looked like one more call."""
    call = lambda s: ("http", "GET 127.0.0.1/", {"status": s})
    run = lambda s: _mixed(call("raised ConnectionRefusedError"), call(302), call(s), call(302))
    reset, pipe, ssl = (run(f"raised {n}") for n in ("ConnectionResetError", "BrokenPipeError", "SSLError"))
    assert not compare(reset, ssl, ssl)["edits"]
    assert not compare(reset, reset, pipe)["edits"]
    assert compare(reset, reset, run(302))["edits"]


def test_a_date_by_the_machine_s_own_clock():
    """The date of a file is the real one also when the clock is pinned: beets writes it in its database, and head runs minutes
    after the base."""
    def run(real, at, mtime):
        d = _mixed(("sql", "INSERT", {"text": "INSERT INTO items (mtime) VALUES (?)", "params": [str(mtime)], "many": False}))
        d["t"].update(at=at, real=real, took=0.1)
        return d
    a, b = run(1798114630, 1798119535, 1798114630), run(1798114700, 1798119545, 1798114700)
    assert not compare(a, b, run(1798114900, 1798119535, 1798114900))["edits"]
    assert compare(a, b, run(1798114900, 1798119535, 1798114900 + 86400))["edits"]
    # a time by the pinned clock is not excused by when head ran
    a, b = run(1798114630, 1798119535, 1798119535), run(1798114700, 1798119545, 1798119545)
    assert not compare(a, b, run(1798114900, 1798119535, 1798119535))["edits"]
    assert compare(a, b, run(1798114900, 1798119535, 1798119535 + 270))["edits"]


def test_the_order_of_the_same_lines_of_log_is_not_compared():
    """beets goes through a set of classes, which lie in it by their address in memory, and logs a line for each."""
    log = lambda *lines: _mixed(*[("log", "debug beets.fetchart", {"message": m}) for m in lines])
    assert not compare(log("lastfm: off", "google: off"), log("lastfm: off", "google: off"), log("google: off", "lastfm: off"))["edits"]
    assert compare(log("lastfm: off", "google: off"), log("lastfm: off", "google: off"), log("google: off", "itunes: off"))["edits"]


def test_ids_that_moved_on_mysql():
    """MySQL's automatic ids do not go back with a rollback: a row more in one test moves those of every later test."""
    def run(rows, id, grow=True, status="up"):
        ins = ("sql", "INSERT", {"text": "INSERT INTO `flip` (`status`) VALUES (%s)", "params": ["up"], "many": False})
        what = [("mock", "notify", {"args": [f"<Flip: Flip object ({id})>"]}),
                ("sql", "SELECT", {"text": "SELECT `a` FROM `flip` WHERE `flip`.`id` = %s LIMIT 21", "params": [str(id)], "many": False}),
                ("sql", "INSERT", {"text": "INSERT INTO `sent` (`flip_id`, `status`) VALUES (%s, %s)", "params": [str(id), status], "many": False})]
        out = {"first": _mixed(*[ins] * rows)["t"], "then": _mixed(*what)["t"]}
        for k, d in out.items():
            d.update(scenario=k, ids_grow=grow)
        return out
    changed = lambda n: {s for e in compare(run(1, 95), run(1, 95), n)["edits"] for s in e.scenarios}
    assert changed(run(3, 97)) == {"first"}
    assert changed(run(3, 98)) == {"first", "then"}         # two rows more do not move an id by three
    assert changed(run(3, 94)) == {"first", "then"}
    assert changed(run(1, 96)) == {"then"}
    assert changed(run(3, 97, status="down")) == {"first", "then"}
    same = run(1, 95, grow=False)
    assert "then" in {s for e in compare(same, same, run(3, 97, grow=False))["edits"] for s in e.scenarios}


def test_a_time_that_is_the_same_as_before_did_not_change():
    """Healthchecks shows the next five minutes: the second base run fell in the following ones."""
    def run(real, at, shown):
        d = _mixed(("mock", "show", {"args": [shown]}))
        d["t"].update(at=at, real=real, took=0.1)
        return d
    first = run(1000, 1798110000, "2026-12-24T11:05:00+00:00")
    assert not compare(first, run(1300, 1798110010, "2026-12-24T11:10:00+00:00"), run(1600, 1798110000, "2026-12-24T11:05:00+00:00"))["edits"]


def _mail(to, subject):
    return "email", "email", {"subject": subject, "to": [to], "sender": "s", "body": "b"}


def test_an_email_added_before_another_is_the_new_one():
    a, n = rec(_mail("ada@x", "Your order")), rec(_mail("partner@y", "New order"), _mail("ada@x", "Your order"))
    assert titles(a, a, n) == ['email to partner@y "New order" now also happens']
    assert titles(n, n, a) == ['email to partner@y "New order" no longer happens']


def test_an_email_added_before_one_that_changes():
    a, n = rec(_mail("ada@x", "Total 3.30")), rec(_mail("partner@y", "New order"), _mail("ada@x", "Total 3.3"))
    assert sorted(titles(a, a, n)) == ['email to ada@x "Total 3.30": subject', 'email to partner@y "New order" now also happens']


def test_calls_to_one_address_are_paired_by_what_they_send():
    call = lambda **body: ("http", "POST pay.example/charge", {"status": 200, "body": json.dumps(body)})
    a = rec(call(user="ada", total=1), call(user="bob", total=2), call(user="cy", total=3))
    n = rec(call(user="ada", total=1), call(user="fee", total=9), call(user="bob", total=7), call(user="cy", total=3))
    got = {e.title: (e.before, e.after) for e in compare(a, a, n)["edits"]}
    assert got.pop("POST pay.example/charge now also happens")[1].count("fee") == 1
    assert list(got.values()) == [("2", "7")]


IGNORE = [{"where": "GET /x: lucky", "why": "drawn at random"}]


def test_an_ignored_change_is_set_aside_and_told():
    a, n = rec(resp("/x", {"lucky": 1, "fixed": 1})), rec(resp("/x", {"lucky": 2, "fixed": 9}))
    r = compare(a, a, n, ignore=IGNORE)
    assert [e.title for e in r["edits"]] == ["GET /x: fixed"]
    assert r["ignored"] == [{**IGNORE[0], "titles": ["GET /x: lucky"], "scenarios": ["t"]}]
    assert "1 change in 1 scenario not counted, by the project's own rule 'GET /x: lucky' (drawn at random): GET /x: lucky." in render({**r, "base": "a", "head": "b"})
    assert compare(a, a, a, ignore=IGNORE)["ignored"] == []


def test_a_rule_hides_no_failure_and_no_risk():
    a, n = rec(_mail("ada@x", "Hi")), rec(_mail("eve@y", "Hi"))
    r = compare(a, a, n, ignore=[{"where": "email to", "why": "noisy"}])
    assert not r["edits"] and [x["what"] for x in r["risks"]] == ["emails a new recipient: eve@y"]
    assert compare(a, a, rec(_mail("ada@x", "Hi"), ok=False), ignore=[{"where": "email to", "why": "noisy"}])["broken"]


def test_an_ignored_change_and_the_expectations():
    def run(what, where):
        a, n = rec(resp("/x", {"lucky": 1})), rec(resp("/x", {"lucky": 2}))
        a["t"]["expect"] = n["t"]["expect"] = {"what": what, "where": where}
        return compare(a, a, n, ignore=IGNORE)["expectations"][0]["ok"]
    assert run("same", None) and run("change", "GET /x")


def test_only_rows_that_stay_move_the_ids_of_later_scenarios():
    """On SQLite a TransactionTestCase leaves the counters where they are, while a TestCase takes them back: its rows do
    not count, or a wrong id would pass for one that moved."""
    ins = lambda t, *v: ("sql", "INSERT", {"text": f"INSERT INTO `{t}` (`project_id`) VALUES (%s)", "params": [str(x) for x in v], "many": False})
    def run(rows, id, stay=True, gone=False):
        out = {k: dict(_mixed(*e)["t"], scenario=k, ids_grow=stay) for k, e in
               (("first", [ins("project", 0)] * rows), ("then", [ins("event", id)]))}
        if gone:
            del out["first"]
        return out
    changed = lambda a, n: {s for e in compare(a, a, n)["edits"] for s in e.scenarios}
    assert changed(run(6, 22), run(0, 16, gone=True)) == set()          # its file does not import on head
    assert changed(run(6, 22), run(0, 15, gone=True)) == {"then"}
    assert changed(run(6, 22, stay=False), run(0, 16, stay=False, gone=True)) == {"then"}


@pytest.mark.parametrize("verb", ["INSERT OR IGNORE", "INSERT IGNORE", "INSERT OR REPLACE", "REPLACE"])
def test_the_columns_of_other_inserts_have_names(verb):
    text = f"{verb} INTO tag (event, name) VALUES (?, ?), (?, ?)"
    a, n = rec(sql(text, 1, "a", 1, "b")), rec(sql(text, 1, "a", 1, "c"))
    assert titles(a, a, n) == [f"{verb.split()[0]} tag: name has a new value"]
    plain = rec(sql(text.replace(verb, "INSERT"), 1, "a", 1, "b"))
    assert len(titles(a, a, plain)) >= 1                # whether a conflict stops it is behaviour


def test_a_name_that_is_the_digest_of_something_that_varies():
    """Bugsink answers by the checksum of a zip, which holds the time it was made."""
    from hashlib import sha1
    answer = lambda *of: rec(resp("/x", {sha1(o.encode()).hexdigest(): {"state": "ok"} for o in of}))
    a, b = answer("fixed", "10:36:02"), answer("fixed", "10:36:14")
    assert titles(a, b, answer("fixed", "10:36:04")) == []
    assert len(titles(a, b, answer("other", "10:36:04"))) == 1                      # the one that did not vary is gone
    assert len(titles(a, a, answer("fixed", "10:36:04"))) == 2                      # both base runs agree: head differs
    plain = lambda **k: rec(resp("/x", {sha1(k.pop("of").encode()).hexdigest(): 1, **k}))
    assert titles(plain(of="1"), plain(of="2"), plain(of="3", note=1)) == ["GET /x: new field note"]


def test_an_hour_to_count_by():
    from pentimenti.normalize import norm
    assert norm('{"2026-12-29T11": 1}') == norm('{"2026-12-29T10": 1}') == '{"<time>": 1}'
    assert norm("2026-12-29T10:15:00") == "<time>"
    assert norm("2026-12-29") == "2026-12-29"


def test_a_measured_duration_in_json_kept_as_text():
    def row(duration, ok=True, limit=1.0):
        text = json.dumps({"attempts": [{"ok": ok, "duration": duration, "timeout": limit}]})
        return rec(sql("UPDATE t SET diagnostics = ? WHERE id = ?", text, 1))
    assert titles(row(0.0), row(0.0), row(0.001)) == []
    for other in (row(0.001, ok=False), row(0.5), row(0.0, limit=1.005)):
        assert len(titles(row(0.0), row(0.0), other)) == 1


def test_a_time_with_its_milliseconds_in_another_tag():
    from pentimenti.normalize import norm
    page = '<td>29 Dec 10:36:35.<span class="text-xs">%s</span></td>'
    assert norm(page % "009") == norm(page % "022")
    assert "2026" in norm("<b>10:36:35.</b> 2026") and "12" in norm("9:00:00.<i>12</i>")


def test_a_tiny_measure_with_an_exponent_is_one_number():
    call = lambda v, name="lock": rec(("mock", "inc_stat", {"args": [f"{name}: {v}"]}))
    assert titles(call("9.1e-06"), call("8.4e-06"), call("1.23e-05")) == []
    assert len(titles(call("9.1e-06"), call("8.4e-06"), call("1.23e-05", "unlock"))) == 1


def test_a_name_in_a_statement_that_ends_with_an_address():
    """sqlite-utils registers `lambda_<hash of the function>` as an SQL function: another one at every run."""
    run = lambda n, col="x", fn="lambda": rec(sql(f'update "t" set "{col}" = {fn}_{n}("{col}");'))
    a, b = run(8783768866596), run(8735930746660)
    assert titles(a, b, run(8790860794360)) == []
    assert titles(a, b, run(8790860794360, col="y")) != []
    assert titles(a, b, run(8790860794360, fn="upper")) != []
    assert titles(a, a, run(8790860794360)) != []                      # both base runs agree: it is the change that moved it


def test_a_read_asked_again_until_another_program_is_done():
    """How many times it runs is a matter of speed. A test of sqlite-utils reads a table every 10 ms."""
    run = lambda n, *more: rec(sql("INSERT INTO t (a) VALUES (?)", 1), *(sql("SELECT count(*) FROM t WHERE a = ?", 1) for _ in range(n)), *more)
    assert titles(run(23), run(24), run(32)) == titles(run(23), run(24), run(11)) == []
    assert titles(run(23), run(24), run(0)) == ["SELECT t no longer runs"]
    assert titles(run(23), run(23), run(32)) == titles(run(3), run(4), run(9)) == ["SELECT t now also runs"]
    assert titles(run(23), run(24), run(32, sql("SELECT count(*) FROM t WHERE a = ?", 2))) == ["SELECT t now also runs"]
    seen = lambda n, k: run(n, *[sql("SELECT * FROM t")] * k)      # made in the same loop, once the table is there
    assert titles(seen(23, 2), seen(24, 2), seen(22, 3)) == []
    assert titles(seen(23, 2), seen(24, 2), seen(22, 0)) == ["SELECT t no longer runs"]
    writes = lambda n: rec(*(sql("INSERT INTO t (a) VALUES (?)", 1) for _ in range(n)))
    assert titles(writes(23), writes(24), writes(32)) == ["INSERT t now also runs"]


def test_a_duration_in_milliseconds_printed_as_json():
    out = lambda ms, n=1, limit=5: rec(("cli", "llm logs", {"output": f'[\n {{"id": {n}, "duration_ms": {ms}, "timeout_ms": {limit}}}\n]'}))
    assert titles(out(0), out(0), out(1)) == titles(out(1200), out(1200), out(1209)) == []
    for other in (out(0, n=2), out(0, limit=6), out(300)):
        assert titles(out(0), out(0), other) == ["llm logs: output"]


def test_a_table_copied_under_a_random_name():
    """sqlite-utils changes a table by making a copy, named with random digits."""
    run = lambda *names, more=(): rec(*(sql(q) for n in names for q in (f'CREATE TABLE "log_new_{n}" (id INT)', f'ALTER TABLE "log_new_{n}" RENAME TO "log"')), *more)
    a, b = run("048a907c18b8", "c01b752c5225"), run("be8322add135", "f320b28b5db2")
    assert titles(a, b, run("906a72e0f432", "da1ad5b9b61f")) == []
    assert titles(a, b, run("906a72e0f432", "da1ad5b9b61f", more=[sql('DROP TABLE "log"')])) == ["DROP log now also runs"]
    assert titles(a, a, run("906a72e0f432", "da1ad5b9b61f")) != []


def _suite(*scenarios):
    return {f"t{i}": {"scenario": f"t{i}", "ok": True, "error": "", "effects": list(e)} for i, e in enumerate(scenarios)}


def test_a_queue_that_writes_what_the_tests_before_left():
    """LNbits logs each request from a queue: the row of one test falls in the next ones, several in a row, each with its duration."""
    def one(*where, seconds="0.1", paths=None):
        out = [[["response", f"GET /{i}", {"status": 200, "body": "x"}]] for i in range(12)]
        for i, w in enumerate(where):
            out[w].append(sql("INSERT INTO audit (path, duration) VALUES (?, ?)", (paths or {}).get(i, f"/{i}"), f"{seconds}{i}"))
        return _suite(*out)
    base = one(*range(12))
    again = one(0, 3, 3, 3, *range(4, 12), seconds="0.2")               # t1's and t2's in t3
    r = compare(base, again, one(0, 1, 2, 3, 4, 7, 7, 7, *range(8, 12), seconds="0.3"))        # t5's and t6's in t7
    assert not r["edits"] and sum(r["moved"].values()) == 3 and set(r["moved"]) == {"INSERT audit"}
    titles = lambda r: {e.title for e in r["edits"]}
    assert titles(compare(base, again, one(*range(6), 7, 7, *range(8, 12), paths={6: "/other"})))     # another row
    less = compare(base, again, _suite(*[[e for e in d["effects"] if i != 6 or e[0] != "sql"] for i, d in enumerate(base.values())]))
    assert titles(less) == {"INSERT audit no longer runs"}
    assert titles(compare(base, base, one(0, 3, 3, 3, *range(4, 12))))      # nothing moved by itself in the old version
    assert titles(compare(base, one(0, 2, *range(2, 12)), one(*range(5), 7, 7, *range(7, 12))))     # further than it did there


def test_what_a_task_logs_at_moments_of_its_own():
    """LNbits says that a task is done a while after the test that started it."""
    line = lambda n, text="task `offer_{}` is done", level="debug": ["log", f"{level} tasks", {"message": text.format(f"{n:08x}a1")}]
    one = lambda *where, more=(): _suite(*[[line(i)] * (i in where) + [e for k, e in more if k == i] for i in range(40)])
    a, b = one(1, 11, 21, 31), one(5, 16, 27, 36)
    r = compare(a, b, one(8, 19, 25, 38))
    assert not r["edits"] and r["restless"] == {"debug tasks": 8}
    from pentimenti.report import render
    r.update(base="a", head="b")
    assert "1 kind of log line not counted" in render(r)
    assert compare(a, b, one(8, 19, 25, 38, more=[(3, line(0, "task `offer_{}` failed"))]))["edits"]       # another line
    assert compare(a, b, one(*range(40)))["edits"]                          # far more often than by itself
    assert compare(a, a, one(8, 19, 25, 38))["edits"]


def test_an_address_in_the_middle_of_a_random_word():
    assert norm("lnbc10n1p5x0xqqdeadbeef00qq9w8e7r6t5y4u3") == "<token>" and norm("<Shop object at 0x7f00deadbeef>") == "<Shop object at <addr>>"


def test_the_order_of_the_keys_in_a_file_of_json():
    """changedetection.io fills its settings from two threads."""
    one = lambda text: rec(("file", "write ./settings.json", {"content": text}))
    a, b = '{\n  "title": "x",\n  "url": null\n}', '{\n  "url": null,\n  "title": "x"\n}'
    assert titles(one(a), one(a), one(b)) == []
    for other in (a.replace('"x"', '"y"'), a.replace("  ", "    "), a.replace("null", "[2, 1]"), a.replace(": ", ":")):
        assert titles(one(a), one(a), one(other)) == ["write ./settings.json: content"]
    assert titles(one("{not json}"), one("{not json}"), one("{not  json}"))
    a, b = '[{"b":1.50,"a":2}]', '[{"a":2,"b":1.50}]'
    assert titles(one(a.replace("0", "")), one(a.replace("0", "")), one(b.replace("0", ""))) == []
    assert titles(one(a), one(a), one(a.replace("0", "")))


def test_a_measure_said_in_words():
    one = lambda text: rec(("mock", "flash", {"args": [text]}))
    say = "{} rows in {}".format
    assert titles(one(say(3, "0.01s")), one(say(3, "0.01s")), one(say(3, "0.04s"))) == []
    assert titles(one(say(3, "12.4 ms")), one(say(3, "12.4 ms")), one(say(3, "31.0 ms"))) == []
    assert titles(one(say(3, "4ms")), one(say(3, "4ms")), one(say(3, "9ms"))) == []
    for other in (say(4, "0.01s"), say(3, "0.31s"), say(3, "0.01ms"), say(3, "1s"), "3 rows"):
        assert titles(one(say(3, "0.01s")), one(say(3, "0.01s")), one(other)), other
    assert titles(one(say(3, "5 ms")), one(say(3, "5 ms")), one(say(3, "50 ms")))       # it can be a setting


def test_a_write_lost_by_chance_is_worth_a_second_run_of_head():
    """LNbits writes its audit from a queue, which some of its tests stop before it is empty: a row more or less, now and then."""
    row = sql("INSERT INTO audit (path) VALUES (?)", "/x")
    one = lambda *lost, more=(): _suite(*[[row] * (i % 9 == 0 and i not in lost) + [e for k, e in more if k == i] for i in range(90)])
    a, b, n = one(9), one(27, 45), one(63)
    r = compare(a, b, n)
    assert [(e.title, e.scenarios) for e in r["edits"]] == [("INSERT audit no longer runs", {"t63"})] and r["doubtful"] == ["INSERT audit"]
    r = compare(a, b, n, one(72), about=r["doubtful"])
    assert not r["edits"] and r["once"] == {"INSERT audit no longer runs": 1}
    # what head does every time stays, and what is about something else is not asked to repeat
    order = sql("INSERT INTO orders (id) VALUES (?)", 1)
    n = one(63, more=[(3, row), (4, order)])
    r = compare(a, b, n, one(72, more=[(3, row)]), about=compare(a, b, n)["doubtful"])
    assert {"t3", "t4"} <= {s for e in r["edits"] for s in e.scenarios} and "t63" not in {s for e in r["edits"] for s in e.scenarios}
    assert compare(a, a, n)["doubtful"] == []           # nothing happens by itself


def test_a_size_that_moves_by_a_byte_is_worth_a_second_run_of_head():
    """Bugsink logs the size of an event that holds the time, whose fraction is now and then a digit shorter."""
    one = lambda n: rec(("log", "info ingest", {"message": f"ingested event with {n} bytes"}))
    r = compare(one(199), one(199), one(198))
    assert [e.title for e in r["edits"]] == ["info ingest: message"] and r["doubtful"] == ["info ingest"]
    assert not compare(one(199), one(199), one(198), one(199), about=["info ingest"])["edits"]
    assert compare(one(199), one(199), one(198), one(198), about=["info ingest"])["edits"]          # head does it every time
    for n in (190, "199 of 200"):
        assert not compare(one(199), one(199), one(n))["doubtful"] and titles(one(199), one(199), one(n))
