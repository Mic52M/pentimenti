# pentimenti for Claude Code

A coding agent says what its change does. This plugin lets the agent check it: [pentimenti](https://github.com/Mic52M/pentimenti) runs the old and the new version of a Python app (Django, FastAPI, Flask) on the same scenarios, compares responses, database writes, emails, outgoing HTTP, files and processes, and reports every claim the running code contradicts.

The plugin is the skill alone: instructions for Claude, with no hooks, scripts or servers.

## Install

The plugin needs the `pentimenti` command, outside the project's environment (it finds the one the tests run in) or inside it:

```bash
pipx install pentimenti        # or: uv tool install pentimenti, or pip install pentimenti in the project's environment
```

## What it adds

**The `pentimenti` skill.** Claude uses it after finishing a change and when reviewing a pull request; you can also call it with `/pentimenti:pentimenti`, optionally followed by a base revision and the claims to check. The skill turns each claim into a scenario with a declared expectation, runs `pentimenti`, and reports in this order: claims the code contradicts, risks nobody asked for (a route answered without credentials, a weakened cookie, a new outside host or email recipient, a new delete), what users will see differently, and what was not observed. It asks before installing anything.

## What it runs, stores and sends

- The skill runs `pentimenti` and `git` in your project, through Claude's own Bash tool, so your permission settings apply to every command. `pentimenti` runs your tests three times in temporary git worktrees, and keeps the old version's results in `~/.cache/pentimenti`.
- Nothing is sent over the network, and no telemetry is collected. The plugin installs nothing by itself.

## License

Apache-2.0, like pentimenti.
