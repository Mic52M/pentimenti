"""Text and Markdown output."""
import re
import textwrap

from .compare import _QUIET

NAMES = dict(response="Responses", cli="Command line", write="Database writes", email="Email", http="Outgoing HTTP", mock="Mocked calls", call="Watched calls",
             socket="Connections the app opens itself", task="Queued tasks", redis="Redis", aws="AWS calls", session="Sessions",
             file="Files", process="Processes", log="Logs")


def section(e):
    return "read" if e.is_read else "write" if e.kind == "sql" else e.kind


def _short(s, n=160):
    s = re.sub(r"(?<!\s)\s*[\r\n\t\f\v]\s*", " ", str(s)).strip()    # one line, but spaces inside a value stay as they are
    return s if len(s) <= n else s[: n - 1] + "…"


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _prefix(r):
    """The start shared by all scenario names, up to a separator, when it is long enough to be worth saying once."""
    import os
    names = {s for e in r["edits"] for s in e.scenarios} | {x["scenario"] for x in r.get("expectations") or []}
    names |= {a for a, _ in r["broken"]} | set(r["fixed"]) | set(r["missing"])
    if not names:
        return ""
    if len(names) == 1:                     # a long name: everything before the test's own name
        (n,) = names
        if len(n) <= 70:
            return ""
        cut = n.rfind("::") + 1 if "::" in n else n.rfind(".")
        p = n[:cut + 1] if cut > 0 else ""
        return p if len(p) >= 12 else ""
    first, last = min(names), max(names)    # what these two share, all the others share
    p = first[:next((i for i, (a, b) in enumerate(zip(first, last)) if a != b), min(len(first), len(last)))]
    cut = max(p.rfind(c) for c in ".:/")
    p = p[:cut + 1] if cut >= 0 else ""
    return p if len(p) >= 12 else ""


_GENERATED = re.compile(r"^(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{8,}$")    # random slugs such as 4564j5rhcj


def _loose(title):
    """The title with generated path segments as `*`: only to show the same change on several of them once."""
    m = re.match(r"^([A-Z]+ )([^\s:]+)(.*)$", title)
    if not m:
        return title
    path = "/".join("*" if _GENERATED.match(p) else p for p in m[2].split("/"))
    return m[1] + path + m[3]


def _merge(edits):
    """Changes that read the same once cut to the shown length are one entry, as are the same change
    on paths that differ only in a generated segment."""
    import copy
    out, seen = [], {}
    code = lambda v: str(v or "").split(" ", 1)[0]
    for e in edits:
        t = _loose(e.title)
        if t != e.title and e.title.endswith(": status"):
            k = (e.kind, t, code(e.before), code(e.after))
        elif t != e.title:
            k = (e.kind, t, _short(e.before or ""), _short(e.after or ""))
        else:
            k = (e.kind, e.title, _short(e.before or ""), _short(e.after or ""))
        if k in seen:
            m = seen[k]
            if m.title != e.title:
                m.title = t
                m.varies = m.varies or (m.before, m.after) != (e.before, e.after)
            m.scenarios = m.scenarios | e.scenarios
            m.varies = m.varies or e.varies
            m.count += e.count
        else:
            m = seen[k] = copy.copy(e)
            m.scenarios = set(e.scenarios)
            out.append(m)
    return out


_ROUTE = re.compile(r"^([A-Z]+ \S+): (.+)$")
_PARAM = re.compile(r"\bparameter (\d+)\b")


def _fold(edits, least=3):
    """Two kinds of repetition shown once: the same change on several routes, and one title whose values
    change in many cases (ids that shifted, or every parameter of a bulk insert after a missing row).
    The JSON keeps every case."""
    import copy
    out, by = [], {}
    for e in edits:
        m = _ROUTE.match(e.title) if e.kind == "response" else None
        k = ("route", m[2], _short(e.before or ""), _short(e.after or "")) if m else None
        if k and k in by:
            f = by[k]
            f.routes.append(m[1])
            f.scenarios = f.scenarios | e.scenarios
            f.count += e.count
            f.varies = f.varies or e.varies
            continue
        e = copy.copy(e)
        e.routes = [m[1]] if m else []
        if k:
            by[k] = e
        out.append(e)
    for e in out:
        if len(e.routes) > 1:
            e.title = _ROUTE.match(e.title)[2]
            if e.title == "status":
                first = lambda v: str(v).split(" ", 1)[0] if v else "none"
                e.title = f"status {first(e.before)} -> {first(e.after)}"
    shape = lambda e: (e.kind, _PARAM.sub("parameter N", e.title)) if len(e.routes) <= 1 else None
    groups = {}
    for e in out:
        groups.setdefault(shape(e), []).append(e)
    done, final = set(), []
    for e in out:
        g = groups.get(shape(e)) if shape(e) else None
        if not g or len(g) < least or any(x.before == x.after for x in g):
            final.append(e)
            continue
        if id(g) in done:
            continue
        done.add(id(g))
        first = min(g, key=lambda x: int((_PARAM.search(x.title) or [0, 0])[1]))
        f = copy.copy(first)
        t = _PARAM.sub("parameter N", first.title)
        f.title = (t.replace("parameter N has a new value", f"{len(g)} parameters have new values")
                   if "parameter N has a new value" in t else f"{t} ({len(g)} cases)")
        f.scenarios = set().union(*(x.scenarios for x in g))
        f.count = sum(x.count for x in g)
        f.varies = True
        final.append(f)
    return final


def _together(group):
    """Entries with the same title next to each other, each labelled by what sets it apart."""
    order = {}
    for e in group:
        order.setdefault(e.title, len(order))
    group = sorted(group, key=lambda e: order[e.title])           # stable: keeps the order inside a title
    count, seen, out = {t: sum(e.title == t for e in group) for t in order}, {}, []
    for e in group:
        label = e.title
        if count[e.title] > 1:
            seen[e.title] = seen.get(e.title, 0) + 1
            first = lambda v: str(v).split(" ", 1)[0] if v else "none"
            label = (f"{e.title} {first(e.before)} -> {first(e.after)}" if e.title.endswith(": status")
                     else f"{e.title} (case {seen[e.title]} of {count[e.title]})")
        out.append((e, label))
    return out


def _verdict(r):
    """One line: claims, scenarios that now fail, risks, coverage."""
    parts = []
    ex = r.get("expectations") or []
    if ex:
        bad = sum(not x["ok"] for x in ex)
        parts.append(f"{bad} of {_plural(len(ex), 'claim')} not met" if bad else f"all {_plural(len(ex), 'claim')} met")
    if r.get("broken"):
        k, m = len(r["broken"]), len(r.get("mock_gone") or {})
        parts.append(f"{_plural(k, 'scenario')} now fail{'s' * (k == 1)}"
                     + (f" ({'all' if m == k else m} where the test's mock is no longer called)" if m else ""))
    if r.get("uncollected"):
        k = sum(1 for s in r.get("head_only", []) if any(s.startswith(f + "::") for f in r["uncollected"]))
        parts.append(f"{_plural(k, 'new test')} cannot run on base")
    if r.get("weak_tests"):
        k = len(r["weak_tests"])
        parts.append(f"{_plural(k, 'new test')} pass{'es' * (k == 1)} on base too")
    risks = r.get("risks") or []
    parts.append(_plural(len(risks), "risk") if risks else "no risk found")
    u = r.get("unseen")
    if u is not None and "unavailable" not in u and u.get("total"):
        missed = sum(len(v) for v in u["files"].values())
        parts.append(f"{_plural(missed, 'changed line')} never executed" if missed else "every changed line executed")
    elif u is not None and not u.get("total") and u.get("untracked"):
        parts.append(f"coverage of {_plural(len(u['untracked']), 'changed file')} not tracked")
    return "Verdict: " + ", ".join(parts) + "."


def render(r, markdown=False, limit=12):
    h = (lambda s: f"### {s}") if markdown else (lambda s: s.upper())
    code = (lambda s: f"`{s.replace('`', chr(39))}`") if markdown else (lambda s: s)
    out = [f"{'## ' if markdown else ''}pentimenti {r['base']} -> {r['head']}", ""]
    edits = _fold(_merge(r["edits"]))
    fixed = set(r["fixed"])
    late = [e for e in edits if fixed and e.scenarios <= fixed and not e.before
            and e.title.endswith((" now also happens", " now also runs"))]
    edits = [e for e in edits if e not in late]      # the old test had failed before getting there
    n = r["scenarios"]
    tally = [f"{_plural(len(x), 'scenario')} now {one if len(x) == 1 else many}"
             for x, one, many in ((r["broken"], "fails", "fail"), (r["fixed"], "passes", "pass")) if x]
    if edits and all(e.is_read for e in edits):
        out.append(f"No change in outside effects in {_plural(n, 'scenario')}; "
                   f"{_plural(len(edits), 'change')} in database reads only"
                   + (f", but {' and '.join(tally)}." if tally else "."))
    elif edits:
        shown = [e for e in edits if not e.is_read]
        reads = len(edits) - len(shown)
        seen = len(set().union(*(e.scenarios for e in shown)))
        out.append(f"{_plural(len(shown), 'change')} in behaviour, seen in {seen} of {_plural(n, 'scenario')}"
                   + (f"; {reads} more in database reads." if reads else "."))
    elif r["broken"] or r["fixed"]:
        tally = [f"{_plural(len(x), 'scenario')} now {one if len(x) == 1 else many}"
                 for x, one, many in ((r["broken"], "fails", "fail"), (r["fixed"], "passes", "pass")) if x]
        out.append(f"No change in effects in {_plural(n, 'scenario')}, but {' and '.join(tally)}.")
    elif not n and r.get("uncollected"):
        k = len(r.get("head_only") or [])
        out.append(f"Nothing was compared: the {_plural(k, 'test')} cannot run on base, where {'its' if k == 1 else 'their'} "
                   "file does not import. Write a scenario through the public API, or run tests that exist on both versions.")
    elif not n and (r.get("selection") or {}).get("ran") == 0:
        out.append("Nothing was compared: no test reaches the functions the change edits. "
                   "Write a scenario that calls them, or add --all-tests to run every test anyway.")
    elif n and r.get("failing_base", 0) >= n and not r["fixed"]:
        out.append("Nothing was compared: every scenario fails on base, so the absence of changes means nothing. "
                   + (f"The first one: {r['failing_why']}." if r.get("failing_why") else "Run the tests on their own to see why."))
    elif n and not r["effects"]:
        out.append(f"No change observed in {_plural(n, 'scenario')}, but they recorded no effect: "
                   "only whether each test passes was compared.")
    else:
        out.append(f"No change observed in {_plural(n, 'scenario')} ({r['effects']} effects compared).")
    if not out[-1].startswith("Nothing was compared"):
        out.append(f"**{_verdict(r)}**" if markdown else _verdict(r))
    sel = r.get("selection") or {}
    if sel.get("ran"):
        out.append(f"Only the {sel['ran']} of {sel['of']} tests that reach the functions the change edits ran "
                   "(--all-tests runs them all).")
    elif sel.get("why") and sel["why"] != "the two versions do not differ":
        out.append(f"Every test ran: {sel['why']}.")
    if r.get("reused"):
        out.append(f"Base results reused from a run {r['reused']} ago (--no-cache runs it again).")
    if r.get("autovacuum"):
        out.append("PostgreSQL runs autovacuum, which reorders rows and changes query plans at moments of its own: "
                   "rows in another order may be noise. Start the server with -c autovacuum=off to compare.")
    pre = _prefix(r)
    nm = lambda s: s[len(pre):] if pre and s.startswith(pre) else s
    if pre:
        out.append(f"Scenario names below start with {code(pre)}")
    out.append("")
    bullet = "-" if markdown else " *"

    def start(name, count, fold):
        out.append(f"<details><summary>{name} ({count})</summary>\n" if markdown and fold else h(name))

    def end(fold):
        out.append("</details>\n" if markdown and fold else "")

    ex = r.get("expectations") or []
    if ex:
        bad = [x for x in ex if not x["ok"]]
        out.append(h("Expectations"))
        out.append(f"{len(bad)} of {len(ex)} expectations not met." if bad else f"{len(ex)} of {len(ex)} expectations met.")
        for x in bad + [x for x in ex if x["ok"]]:
            mark = ("FAIL" if not x["ok"] else "ok") if not markdown else ("❌" if not x["ok"] else "✅")
            want = x["what"] + (f" in {x['where']!r}" if x.get("where") else "")
            detail = _short(x['detail'].replace(pre, '') if pre else x['detail'], 420)
            if markdown:
                out.append(f"{bullet} {mark} {_short(nm(x['scenario']), 110)} (expected {want}): {detail}")
                continue
            # In a terminal the reason goes below the name, wrapped, with the note on a line of its own
            out.append(f"{bullet} {mark} {_short(nm(x['scenario']), 110)} (expected {want})")
            for i, part in enumerate(detail.split(". Note: ")):
                out.extend(textwrap.wrap(("note: " if i else "") + part, 100, initial_indent="     ", subsequent_indent="     ",
                                         break_long_words=False, break_on_hyphens=False))
        out.append("")
    risks = r.get("risks") or []
    if risks:
        out.append(h("Risks"))
        for x in risks[:limit]:
            many = f"  [{_plural(x['scenarios'], 'scenario')}]" if x["scenarios"] > 1 else ""
            out.append(f"{bullet} {_short(x['what'], 200)}{many}")
        if len(risks) > limit:
            out.append(f"   … and {len(risks) - limit} more")
        out.append("")
    for kind, name in NAMES.items():
        group = [e for e in edits if section(e) == kind]
        if not group:
            continue
        fold = len(group) > 5
        start(name, len(group), fold)
        for e, label in _together(group)[:limit]:
            ex = e.shown_in if e.shown_in in e.scenarios else min(e.scenarios)
            note = "" if n == 1 else f"{_plural(len(e.scenarios), 'scenario')}, e.g. {_short(nm(ex), 90)}"
            routes = getattr(e, "routes", [])
            if len(routes) > 1:
                shown_r = ", ".join(sorted(routes)[:3]) + (", …" if len(routes) > 3 else "")
                note = f"on {len(routes)} routes: {shown_r}" + (f"; {note}" if note else "")
            note = f"  [{note}]" if note else ""
            out.append(f"{bullet} {label}{note}")
            shown = (e.before, e.after)
            if e.before and e.after and e.before != e.after and _short(e.before) == _short(e.after):
                shown = _spaces_visible(e.before, e.after)     # they differ only in spaces or line ends
            for word, value in zip(("was, e.g.", "now, e.g.") if e.varies else ("was", "now"), shown):
                if value:
                    out.append(f"    - {word}: {code(_short(value))}" if markdown else f"     {word}: {_short(value)}")
        if len(group) > limit:
            out.append(f"   … and {len(group) - limit} more (use --json or --limit)")
        end(fold)
    reads = [e for e in edits if e.is_read]
    if reads:
        start("Database reads", len(reads), True)
        for e in reads[:limit]:
            note = "" if n == 1 else f"  [{_plural(len(e.scenarios), 'scenario')}]"
            detail = f": {_short(e.before, 70)} -> {_short(e.after, 70)}" if e.before and e.after else ""
            out.append(f"{bullet} {e.title}{detail}{note}")
        if len(reads) > limit:
            out.append(f"   … and {len(reads) - limit} more")
        end(True)
    for title, items in (("Scenarios that now fail", [f"{nm(a)}: " + (f"[mocked {' and '.join(r['mock_gone'][a])} no longer called: the test may mock what the code no longer uses] "
                                                                     if a in r.get("mock_gone", {}) else "") + b for a, b in r["broken"]]),
                         ("Scenarios that now pass", [nm(s) + (f": was {r['fixed_why'][s]}" if r.get("fixed_why", {}).get(s) else "")
                                                      for s in r["fixed"]]),
                         ("Scenarios that did not run on head", [nm(s) for s in r["missing"]])):
        if items:
            out.append(h(title))
            out += [f"{'-' if markdown else ' *'} {_short(i, 260)}" for i in items[:limit]]
            if title == "Scenarios that now pass" and late:
                names = list(dict.fromkeys(e.title.rsplit(" now also ", 1)[0] for e in late))
                out.append(f"Where the old version had already stopped, the new one went on to: "
                           f"{_short(', '.join(names), 300)}. Not counted as changes.")
            if len(items) > limit:
                out.append(f"   … and {len(items) - limit} more")
            out.append("")
    files = r.get("uncollected") or {}
    if files:
        out.append(h("New tests that cannot run on base"))
        out.append("Their file does not import on the old version, so they test new code; their effects are not compared.")
        for f, why in sorted(files.items()):
            k = sum(1 for s in r.get("head_only", []) if s.startswith(f + "::"))
            out.append(f"{bullet} {f}: {_short(why, 240)}  [{_plural(k, 'test')}]")
        out.append("")
    late = r.get("after_further") or []
    if late:
        k = r.get("further") or 0
        one = k == 1
        shown = ", ".join(late[:5]) + (f" and {len(late) - 5} more" if len(late) > 5 else "")
        out.append(f"{_plural(k, 'scenario')} went further on head than on base (ran on head only, or now "
                   f"pass{'es' * one}). Apart from {'it' if one else 'them'}, these changes are seen only in scenarios that ran after {'it' if one else 'them'}, "
                   f"and may come from data {'it' if one else 'they'} left behind: {shown}. To tell, run one of those "
                   "scenarios on its own" + (", or run again with " + " ".join(f"--ignore={f}" for f in sorted(files)) + " after --" if files else ""))
        out.append("")
    weak = r.get("weak_tests") or []
    if weak:
        out.append(h("New tests that pass on base too"))
        out.append("Added by the change, and passed by the old version too: they may guard the new code, but they do not show what the change does.")
        moved = set().union(*(e.scenarios for e in edits if not e.is_read)) if edits else set()
        out += [f"{bullet} {_short(nm(s), 260)}" + (": its effects changed, yet it passes on both: it does not check that change"
                                                     if s in moved else "") for s in weak[:limit]]
        if len(weak) > limit:
            out.append(f"   … and {len(weak) - limit} more")
        out.append("")
    u = r.get("unseen")
    if u is not None:
        unavailable = "unavailable" in u
        total = u["total"]
        seen = total - sum(len(v) for v in u.get("files", {}).values())
        unread = u.get("unread") or []
        untracked = [f for f in u.get("untracked") or [] if f not in unread]
        if total or untracked or unread:
            out.append(h("Not observed"))
        if total and unavailable:
            out.append(f"Not available: {u['unavailable']}.")
        elif total:
            if seen == total:
                out.append("The 1 changed line inside a function was executed." if total == 1
                           else f"All {total} changed lines inside functions were executed.")
            else:
                missed = total - seen
                out.append(f"{missed} of {_plural(total, 'changed line')} {'was' if missed == 1 else 'were'} never executed, "
                           "so nothing above covers them:")
                places = u.get("where") or [dict(file=f, lines=lines) for f, lines in u["files"].items()]
                for g in places[:limit]:
                    out.append(f"{'-' if markdown else ' *'} {g['file']}: {_ranges(g['lines'])}")
                    out += ["     " + l for l in _way_there(g, nm)]
                if len(places) > limit:
                    out.append(f"   … and {_plural(len(places) - limit, 'more place')}")
                if u.get("where"):
                    out.append("To see what they do, write a scenario that gets there, and run it with: pentimenti … -s FILE")
        if untracked:
            names = ", ".join(untracked[:8]) + (f" and {len(untracked) - 8} more" if len(untracked) > 8 else "")
            out.append(f"No line of {'this changed file' if len(untracked) == 1 else 'these changed files'} sits inside a "
                       f"Python function, so whether {'it' if len(untracked) == 1 else 'they'} ran is not tracked: {names}")
        if unread:
            names = ", ".join(unread[:8]) + (f" and {len(unread) - 8} more" if len(unread) > 8 else "")
            out.append(f"Whether the changed lines ran is not known here, because the Python that runs pentimenti ({u['python']}) cannot "
                       f"parse the file: {names}. If the project uses a newer Python, install pentimenti in the project's environment.")
        if total or untracked or unread:
            out.append("")
    outside = r.get("outside") or {}
    if outside:
        out.append(h("Outside servers"))
        for host, o in sorted(outside.items())[:limit]:
            out.append(f"{'-' if markdown else ' *'} {host} answered {o['after']} instead of {o['before']} to the same request "
                       f"in {_plural(o['scenarios'], 'scenario')}: its {_plural(o['effects'], 'call')} that differ "
                       "are not counted as changes, since the code sent the same thing.")
        out.append("")
    hosts = sorted({e.title.split()[1].split("/")[0] for e in edits if e.kind == "http" and e.title.endswith(": status")})
    if hosts:
        out.append(f"Note: the status of a call to {', '.join(hosts[:3])} changed. If the call reached the real server, "
                   "it may answer differently on its own (rate limits, outages): check before blaming the code.")
    for x in r.get("ignored") or []:
        k = len(x["titles"])
        out.append(f"Note: {_plural(k, 'change')} in {_plural(len(x['scenarios']), 'scenario')} not counted, by the project's own rule "
                   f"{x['where']!r} ({_short(x['why'], 120)}): " + ", ".join(x["titles"][:3]) + (f" and {k - 3} more" if k > 3 else "") + ".")
    once = r.get("once") or {}
    if once:
        out.append(f"Note: {_plural(len(once), 'change')} not counted, because a second run of the new version did not show "
                   f"{'it' if len(once) == 1 else 'them'} again: " + ", ".join(f"{k} ({n})" for k, n in list(once.items())[:5])
                   + (f" and {len(once) - 5} more" if len(once) > 5 else "") + ".")
    moved = r.get("moved") or {}
    if moved:
        out.append(f"Note: {_plural(sum(moved.values()), 'effect')} not counted, because the same happened on both versions, in a "
                   "scenario on one and in the scenario next to it on the other, as already between two runs of the old version: "
                   + ", ".join(f"{k} ({n})" for k, n in list(moved.items())[:5]) + (f" and {len(moved) - 5} more" if len(moved) > 5 else "") + ".")
    restless = r.get("restless") or {}
    if restless:
        most = sorted(restless, key=lambda k: -restless[k])
        logs = sum(not k.startswith(_QUIET) for k in most)
        what = " and ".join(_plural(n, x) for n, x in ((len(most) - logs, "database read"), (logs, "kind of log line")) if n).replace("kind of log lines", "kinds of log line")
        out.append(f"Note: {what} not counted, because between two runs of the old version "
                   f"{'it' if len(most) == 1 else 'they'} already ran more or fewer times, in as many scenarios: "
                   + ", ".join(f"{k} ({restless[k]})" for k in most[:5]) + (f" and {len(most) - 5} more" if len(most) > 5 else "") + ".")
    for w in r.get("warnings", []):
        out.append(f"Note: {w}")
    return "\n".join(out).rstrip() + "\n"


def _spaces_visible(a, b):
    """Both values with spaces and line ends written out, from just before where they differ."""
    import json
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    lo = max(0, i - 40)
    esc = lambda s: ("…" if lo else "") + json.dumps(s[lo:], ensure_ascii=False)[1:-1]
    return esc(a), esc(b)


def _way_there(g, nm):
    """How a scenario reaches lines that never ran: their function, the conditions, a test to start from."""
    if not g.get("function"):
        return []
    when, tests = g["when"], g.get("tests")
    out = [f"in {g['function']}" + (f", when {' and '.join(when[-3:])}" if when else "")]
    if tests:
        out.append(f"{_plural(len(tests), 'test')} {'starts' if len(tests) == 1 else 'start'} that function, e.g. {_short(nm(tests[0]), 160)}")
    elif tests is not None:
        out.append("no test starts that function")
    return out


def _ranges(lines):
    out, start, prev = [], None, None
    for n in sorted(lines) + [None]:
        if prev is not None and n == prev + 1:
            prev = n
            continue
        if start is not None:
            out.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = n
    return ", ".join(out[:12]) + (" …" if len(out) > 12 else "")
