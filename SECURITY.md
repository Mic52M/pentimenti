# Security

## What to know before running it

- pentimenti runs your project's tests, from both versions, with your permissions. It is not a sandbox: use it only on code you would run anyway. On pull requests from strangers, run it where running their tests is already safe.
- What the tests do is recorded in temporary files, and the old version's results are kept in `~/.cache/pentimenti`: request and response bodies, SQL parameters, the content of written files. If your tests use real data, those files hold it. They can be read only by the user who ran pentimenti (since 0.2.0). `--no-cache` neither reads nor writes kept results; delete the folder to remove them.
- Values that look like tokens are masked in the report, and environment variables and arguments of watched calls with names such as `token` or `password` are shown as fingerprints. This keeps reports quiet and is not a guarantee that no secret appears: read a report before posting it in public.
- pentimenti sends nothing over the network. The GitHub Action posts its report as a comment on the pull request, unless `comment: false`.

## Reporting a vulnerability

Please do not open a public issue. Use [Report a vulnerability](https://github.com/Mic52M/pentimenti/security/advisories/new) on GitHub.

Only the latest release gets fixes.
