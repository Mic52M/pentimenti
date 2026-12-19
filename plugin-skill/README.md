# pentimenti for Claude Code

A coding agent says what its change does. This plugin lets the agent check it: [pentimenti](https://github.com/Mic52M/pentimenti) runs the old and the new version of a Python app (Django, FastAPI, Flask) on the same scenarios, compares responses, database writes, emails, outgoing HTTP, files and processes, and reports every claim the running code contradicts.

This is the version listed in the Claude directory: the skill alone. The version in the repository's own marketplace adds a check before stopping, which asks Claude once per turn to run pentimenti on a Python change it has not checked (see the [main plugin](https://github.com/Mic52M/pentimenti/blob/main/plugin/README.md)).

## Install

The plugin needs the `pentimenti` command in the project's Python environment:

```bash
pip install pentimenti
```

## What it adds

**The `pentimenti` skill.** Claude uses it after finishing a change and when reviewing a pull request; you can also call it with `/pentimenti:pentimenti`, optionally followed by a base revision and the claims to check. The skill turns each claim into a scenario with a declared expectation, runs `pentimenti`, and reports in this order: claims the code contradicts, risks nobody asked for (a route answered without credentials, a weakened cookie, a new outside host or email recipient, a new delete), what users will see differently, and what was not observed. It asks before installing anything.

## What it runs, stores and sends

- The plugin holds only instructions for Claude: no hooks, scripts or servers.
- The skill runs `pentimenti` and `git` in your project, through Claude's own Bash tool, so your permission settings apply to every command. `pentimenti` runs your tests three times in temporary git worktrees, and keeps the old version's results in `~/.cache/pentimenti`.
- Nothing is sent over the network, and no telemetry is collected. The plugin installs nothing by itself.

## License

Apache-2.0, like pentimenti.
