"""The options a project keeps in `[tool.pentimenti]` of its pyproject.toml, so that nobody types them again."""
import os
import re
import shlex

try:
    import tomllib
except ImportError:             # Python 3.10
    import tomli as tomllib

FILE = "pyproject.toml"
TYPES = {"command": (str, list), "base": str, "tests": str, "cwd": str, "copy": list, "fresh-db": list, "timeout": int, "limit": int,
         "confirm": bool, "all-tests": bool, "fail-on": (str, list), "watch": list, "env": dict, "ignore": list}


class Bad(Exception):
    pass


def table(text, where=FILE):
    """The table, checked, or None when the file has none."""
    try:
        got = tomllib.loads(text).get("tool", {}).get("pentimenti")
    except ValueError as e:
        if "tool.pentimenti" not in text:
            return None         # not ours to complain about
        raise Bad(f"{where} cannot be read: {e}")
    if got is None:
        return None
    if not isinstance(got, dict):
        raise Bad(f"{where}: tool.pentimenti must be a table")
    for k, v in got.items():
        if k not in TYPES:
            raise Bad(f"{where}: [tool.pentimenti] has no option {k!r}. It takes: {', '.join(TYPES)}")
        if not isinstance(v, TYPES[k]) or isinstance(v, bool) and TYPES[k] is not bool:
            names = " or ".join({str: "a string", list: "a list", int: "a number", bool: "true or false", dict: "a table"}[t]
                                for t in (TYPES[k] if isinstance(TYPES[k], tuple) else (TYPES[k],)))
            raise Bad(f"{where}: {k} must be {names}")
        if isinstance(v, list) and k != "ignore" and not all(isinstance(x, str) for x in v):
            raise Bad(f"{where}: {k} must be a list of strings")
    if got.get("tests", "base") not in ("base", "head"):
        raise Bad(f"{where}: tests must be \"base\" or \"head\"")
    got["fail-on"] = [got["fail-on"]] if isinstance(got.get("fail-on"), str) else got.get("fail-on", [])
    if set(got["fail-on"]) - {"risk", "change"}:
        raise Bad(f"{where}: fail-on takes \"risk\" and \"change\"")
    for w in got.get("watch", []):
        if not re.fullmatch(r"[\w.]+:[\w.]+", w):
            raise Bad(f"{where}: watch takes module:function or module:Class.method, not {w!r}")
    for k, v in got.get("env", {}).items():
        if not isinstance(v, str):
            raise Bad(f"{where}: env takes names and texts: {k} = {str(v).lower() if isinstance(v, bool) else v!s} needs quotes")
        if k in ("PYTHONPATH", "PYTHONHASHSEED", "TMPDIR") or k.startswith("PENTIMENTI_"):
            raise Bad(f"{where}: env cannot set {k}, which pentimenti sets itself")
    for r in got.get("ignore", []):
        if not isinstance(r, dict) or set(r) != {"where", "why"} or not all(isinstance(x, str) and x.strip() for x in r.values()):
            raise Bad(f"{where}: each ignore rule needs `where`, a piece of a title in the report, and `why`")
        if len(re.sub(r"[\W_]", "", r["where"])) < 3:
            raise Bad(f"{where}: the ignore rule {r['where']!r} would match almost anything: name the effect")
    return got


def others(text):
    """What a pyproject.toml says to everyone else: all but our table. The text itself when it cannot be read."""
    try:
        got = tomllib.loads(text or "")
    except ValueError:
        return text
    tool = {k: v for k, v in got.pop("tool", {}).items() if k != "pentimenti"}
    return {**got, "tool": tool}


def find(here, root):
    """The nearest pyproject.toml with the table, from this folder up to the repository's: (its folder, the table)."""
    at, root = os.path.realpath(here), os.path.realpath(root)
    while True:
        p = os.path.join(at, FILE)
        if os.path.isfile(p):
            with open(p, encoding="utf8", errors="replace") as f:
                got = table(f.read(), os.path.relpath(p, root))
            if got is not None:
                return at, got
        if at == root or os.path.dirname(at) == at:
            return None, {}
        at = os.path.dirname(at)


def command(got, folder):
    """The test command as a list. A program given by a path is looked for from the file's folder."""
    cmd = got.get("command")
    cmd = shlex.split(cmd) if isinstance(cmd, str) else list(cmd or [])
    if cmd and os.sep in cmd[0] and os.path.exists(os.path.join(folder, cmd[0])):
        cmd[0] = os.path.abspath(os.path.join(folder, cmd[0]))
    return cmd
