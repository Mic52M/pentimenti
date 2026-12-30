# pentimenti for Claude Code

A coding agent says what its change does. This plugin lets the agent check it: [pentimenti](https://github.com/Mic52M/pentimenti) runs the old and the new version of a Python app (Django, FastAPI, Flask) on the same scenarios, compares responses, database writes, emails, outgoing HTTP, files and processes, and reports every claim the running code contradicts.

## Install

The plugin needs the `pentimenti` command, outside the project's environment (it finds the one the tests run in) or inside it:

```bash
pipx install pentimenti        # or: uv tool install pentimenti, or pip install pentimenti in the project's environment
```

Then, in Claude Code:

```text
/plugin marketplace add Mic52M/pentimenti
/plugin install pentimenti@pentimenti-tools
```

## What it adds

**The `pentimenti` skill.** Claude uses it after finishing a change and when reviewing a pull request; you can also call it with `/pentimenti:pentimenti`, optionally followed by a base revision and the claims to check. The skill turns each claim into a scenario with a declared expectation, runs `pentimenti`, and reports in this order: claims the code contradicts, risks nobody asked for (a route answered without credentials, a weakened cookie, a new outside host or email recipient, a new delete), what users will see differently, and what was not observed. It asks before installing anything.

**A check before stopping.** When a turn changed Python code outside tests and `pentimenti` did not run, the plugin asks Claude, once per turn, to check the change or to say in one line why it cannot change behaviour. Turn it off with the plugin's *Check before stopping* option (`/plugin`, then the plugin's settings).

## What it runs, stores and sends

- The skill runs `pentimenti` and `git` in your project, through Claude's own Bash tool, so your permission settings apply to every command. `pentimenti` runs your tests three times in temporary git worktrees, and keeps the old version's results in `~/.cache/pentimenti`.
- The check is a Python script in `hooks/` with no dependencies. On each prompt, edit, shell command and stop, it reads the event Claude Code passes it, and keeps per session the names of the Python files edited in the turn and whether `pentimenti` ran, in a small JSON file in the plugin's data folder. Files older than seven days are deleted.
- Nothing is sent over the network, and no telemetry is collected. The plugin installs nothing by itself.

The check runs on macOS and Linux, like pentimenti itself, and needs `python3` on the PATH. If it cannot run, Claude stops as usual.

## License

Apache-2.0, like pentimenti.
