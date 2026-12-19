#!/usr/bin/env python3
"""Ask the agent, once per turn, to check a Python change with pentimenti before it stops.

Claude Code runs this script on three events and passes the event as JSON on stdin:

- UserPromptSubmit: a new turn starts, so the notes of the last one are dropped;
- PostToolUse: note Python files the agent edits, and whether it ran pentimenti;
- Stop: if the turn edited Python code outside tests and pentimenti did not run, ask once to run it.

The notes are one small JSON file per session in the plugin's data folder. Nothing is sent anywhere,
nothing is installed, and any error lets the agent stop as usual.
"""
import json
import os
import re
import stat
import sys
import tempfile
import time

EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
KEEP_DAYS = 7
TEST = re.compile(r"(^|/)(tests?|testing)/|(^|/)(test_[^/]*|[^/]*_test|conftest)\.py$")


def folder():
    """The plugin's data folder from Claude Code, else a private one in the temporary folder."""
    base = os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.join(tempfile.gettempdir(), f"pentimenti-plugin-{os.getuid()}")
    path = os.path.join(base, "sessions")
    os.makedirs(path, mode=0o700, exist_ok=True)
    for p in (base, path):                  # never write into a folder someone else made, or through a link
        st = os.lstat(p)
        if st.st_uid != os.getuid() or stat.S_ISLNK(st.st_mode):
            raise PermissionError(p)
    return path


def notes_path(session):
    return os.path.join(folder(), re.sub(r"[^A-Za-z0-9_.-]", "_", session or "unknown")[:120] + ".json")


def load(session):
    try:
        with open(notes_path(session)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"edited": [], "ran": False, "asked": False}


def save(session, notes):
    path = notes_path(session)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(notes, f)
    os.replace(tmp, path)
    old = time.time() - KEEP_DAYS * 86400
    for name in os.listdir(os.path.dirname(path)):
        p = os.path.join(os.path.dirname(path), name)
        try:
            if os.path.getmtime(p) < old:
                os.remove(p)
        except OSError:
            pass


def enabled():
    value = os.environ.get("CLAUDE_PLUGIN_OPTION_CHECK_BEFORE_STOP", "true")
    return value.strip().lower() not in ("false", "0", "no", "off")


def counts(path, cwd):
    """A Python file of the app: not a test, a scenario or something outside the project."""
    if not path.endswith(".py"):
        return False
    if cwd and os.path.isabs(path):
        rel = os.path.relpath(path, cwd)
        if rel.startswith(".."):
            return False
        path = rel
    path = path.replace(os.sep, "/")
    return not TEST.search(path) and not os.path.basename(path).startswith("scenario")


def reason(edited):
    names = ", ".join(edited[:3]) + (f" and {len(edited) - 3} more" if len(edited) > 3 else "")
    return (f"This turn changed Python code ({names}) and pentimenti did not run. Before you say the change is done, "
            "use the pentimenti skill: run the old and the new version and check that what the app now does matches "
            "what you claim. If the change cannot alter behaviour (comments, type hints, formatting), or the project "
            "has no tests or scenarios it can run, say so in one line and stop. If the pentimenti command is missing, "
            "tell the person how to install it, as the skill says, instead of installing it yourself. "
            "This check comes from the pentimenti plugin, and can be turned off in its settings.")


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(event, dict):
        return
    try:
        import fcntl                        # edits in parallel must not drop each other's notes
        lock = open(os.path.join(folder(), ".lock"), "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
    except ImportError:
        pass
    handle(event)


def handle(event):
    name, session = event.get("hook_event_name"), event.get("session_id")
    if name == "UserPromptSubmit":
        save(session, {"edited": [], "ran": False, "asked": False})
    elif name == "PostToolUse":
        tool, given = event.get("tool_name"), event.get("tool_input") or {}
        notes = load(session)
        if tool in EDITS:
            path = given.get("file_path") or given.get("notebook_path") or ""
            if counts(path, event.get("cwd")):
                shown = os.path.relpath(path, event["cwd"]) if event.get("cwd") and os.path.isabs(path) else path
                if shown not in notes["edited"]:
                    notes["edited"].append(shown)
                    save(session, notes)
        elif tool == "Bash" and re.search(r"(^|[\s/;&|(])pentimenti(\s|$)", given.get("command") or ""):
            notes["ran"] = True
            save(session, notes)
    elif name == "Stop":
        if not enabled() or event.get("stop_hook_active"):
            return
        notes = load(session)
        if notes["edited"] and not notes["ran"] and not notes["asked"]:
            notes["asked"] = True
            save(session, notes)
            # Extra context, not a block: Claude goes on with the check, and the person sees no hook error.
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": reason(notes["edited"])}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:       # a broken check must never keep the agent from stopping
        pass
