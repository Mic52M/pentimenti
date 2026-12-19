"""The Claude Code plugin: manifests that agree, one skill, and the check before stopping."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
HOOK = PLUGIN / "hooks" / "check_before_stop.py"


def test_the_marketplace_lists_the_plugin_folder():
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    (entry,) = market["plugins"]
    manifest = json.loads((ROOT / entry["source"] / ".claude-plugin" / "plugin.json").read_text())
    assert entry["source"] == "./plugin" and entry["name"] == manifest["name"] == "pentimenti"
    assert market["name"] != manifest["name"]
    assert manifest["license"] == "Apache-2.0" and (PLUGIN / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()
    version = next(l for l in (ROOT / "pyproject.toml").read_text().splitlines() if l.startswith("version"))
    assert manifest["version"] in version


def test_the_readme_names_the_marketplace_that_exists():
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())["name"]
    for readme in (ROOT / "README.md", PLUGIN / "README.md"):
        assert f"/plugin install pentimenti@{market}" in readme.read_text(), readme


def test_the_skill_used_in_this_repository_is_the_plugin_skill():
    assert (ROOT / ".claude/skills/pentimenti/SKILL.md").read_text() == (PLUGIN / "skills/pentimenti/SKILL.md").read_text()


def test_every_hook_runs_the_script_from_the_plugin():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    assert set(hooks) == {"UserPromptSubmit", "PostToolUse", "Stop"}
    for groups in hooks.values():
        for g in groups:
            for h in g["hooks"]:
                assert h["command"] == '"${CLAUDE_PLUGIN_ROOT}/hooks/check_before_stop.py"'
    assert os.access(HOOK, os.X_OK) and HOOK.read_text().startswith("#!/usr/bin/env python3\n")


@pytest.mark.skipif(not shutil.which("claude"), reason="the claude command is not installed")
def test_claude_validates_the_plugin_and_the_marketplace():
    for path in (PLUGIN, ROOT):
        args = ["claude", "plugin", "validate", str(path), "--strict"] + (["--profile", "directory"] if path == PLUGIN else [])
        r = subprocess.run(args, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr


class Session:
    def __init__(self, tmp_path, **env):
        self.env = {**os.environ, "CLAUDE_PLUGIN_DATA": str(tmp_path / "data"), **env}
        self.cwd = str(tmp_path / "app")

    def send(self, name, **fields):
        event = {"hook_event_name": name, "session_id": "s-1", "cwd": self.cwd, **fields}
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=self.env)
        assert r.returncode == 0 and not r.stderr, r.stderr
        return json.loads(r.stdout) if r.stdout.strip() else None

    def edit(self, path, tool="Edit"):
        return self.send("PostToolUse", tool_name=tool, tool_input={"file_path": os.path.join(self.cwd, path)})

    def bash(self, command):
        return self.send("PostToolUse", tool_name="Bash", tool_input={"command": command})

    def stop(self, again=False):
        return self.send("Stop", stop_hook_active=again)


def test_an_edit_to_app_code_asks_once_to_run_pentimenti(tmp_path):
    s = Session(tmp_path)
    s.send("UserPromptSubmit", prompt="fix the order total")
    s.edit("shop/orders.py")
    s.edit("shop/orders.py", tool="Write")
    out = s.stop()["hookSpecificOutput"]
    assert out["hookEventName"] == "Stop" and "shop/orders.py)" in out["additionalContext"] and "pentimenti skill" in out["additionalContext"]
    assert s.stop(again=True) is None                 # Claude Code says it is already continuing
    assert s.stop() is None                           # and it is asked only once per turn
    s.send("UserPromptSubmit", prompt="now the discount")
    s.edit("shop/discounts.py")
    assert s.stop()["hookSpecificOutput"]["additionalContext"]       # a new turn may be asked again


def test_running_pentimenti_in_the_turn_is_enough(tmp_path):
    s = Session(tmp_path)
    s.send("UserPromptSubmit", prompt="x")
    s.edit("app/views.py")
    s.bash("git status")
    s.bash(".venv/bin/pentimenti -s tests/scenario_tmp.py")
    assert s.stop() is None


def test_tests_scenarios_and_other_files_do_not_count(tmp_path):
    s = Session(tmp_path)
    s.send("UserPromptSubmit", prompt="x")
    for path in ("tests/test_orders.py", "app/tests/helpers.py", "conftest.py", "orders_test.py",
                 "tests/scenario_tmp_orders.py", "README.md", "app/templates/page.html"):
        s.edit(path)
    s.send("PostToolUse", tool_name="Edit", tool_input={"file_path": "/elsewhere/lib.py"})
    s.bash("echo pentimentis")
    assert s.stop() is None


def test_the_option_turns_the_check_off(tmp_path):
    s = Session(tmp_path, CLAUDE_PLUGIN_OPTION_CHECK_BEFORE_STOP="false")
    s.send("UserPromptSubmit", prompt="x")
    s.edit("app/views.py")
    assert s.stop() is None


def test_bad_input_never_keeps_the_agent_from_stopping(tmp_path):
    env = {**os.environ, "CLAUDE_PLUGIN_DATA": str(tmp_path / "data")}
    for given in ("", "not json", json.dumps({"hook_event_name": "Stop"}), json.dumps({"hook_event_name": "PostToolUse", "tool_input": None})):
        r = subprocess.run([sys.executable, str(HOOK)], input=given, capture_output=True, text=True, env=env)
        assert r.returncode == 0 and not r.stdout and not r.stderr, (given, r)
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "sessions").mkdir(exist_ok=True)
    (tmp_path / "data" / "sessions" / "s-1.json").write_text("{broken")
    assert Session(tmp_path).stop() is None


def test_notes_stay_private_and_never_go_through_a_link(tmp_path):
    s = Session(tmp_path)
    s.send("UserPromptSubmit", prompt="x")
    assert (tmp_path / "data" / "sessions").stat().st_mode & 0o777 == 0o700
    target = tmp_path / "elsewhere"
    target.mkdir()
    (tmp_path / "linked").symlink_to(target)
    s = Session(tmp_path, CLAUDE_PLUGIN_DATA=str(tmp_path / "linked"))
    s.send("UserPromptSubmit", prompt="x")
    s.edit("app/views.py")
    assert s.stop() is None and not any(target.rglob("*.json"))


def test_the_directory_plugin_is_the_main_plugin_without_hooks():
    # The Claude directory takes command hooks and scripts only from verified organizations,
    # so plugin-skill/ ships the same skill and nothing that runs by itself.
    lite = ROOT / "plugin-skill"
    main = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    main.pop("userConfig")
    assert json.loads((lite / ".claude-plugin" / "plugin.json").read_text()) == main
    assert (lite / "skills/pentimenti/SKILL.md").read_text() == (PLUGIN / "skills/pentimenti/SKILL.md").read_text()
    assert (lite / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()
    files = {p.relative_to(lite).as_posix() for p in lite.rglob("*") if p.is_file()}
    assert files == {".claude-plugin/plugin.json", ".claude-plugin/icon.png", "LICENSE", "README.md",
                     "skills/pentimenti/SKILL.md"}
