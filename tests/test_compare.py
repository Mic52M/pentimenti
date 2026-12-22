from pentimenti.compare import compare
from pentimenti.normalize import norm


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
    f = lambda i, o: rec(sql("DELETE FROM t WHERE t.id = ?", i), sql("UPDATE t SET owner_id = ? WHERE t.id = ?", o, i))
    assert titles(f(1, 5), f(1, 5), f(2, 5)) == []
    assert titles(f(1, 5), f(1, 5), f(2, 6)) == ["UPDATE t: owner_id has a new value"]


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
    five = rec(resp("/x", {"sent": "{'encrypted_value': 'EwORErpb9HLeXG/k3QzVbN1aTqLw0Ys7JcUoHfPdR2mXi8nA6KgEtyB4ZWvjS1lC', 'key_id': '1234'}"}))
    assert titles(one, two, five) == []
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
