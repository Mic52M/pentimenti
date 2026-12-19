# Records docs/demo.gif with vhs (https://github.com/charmbracelet/vhs). From the repository root:
#   PATH=$PWD/.venv/bin:$PATH vhs docs/demo.tape
# It builds the agent-claims example in a throwaway repository and runs pentimenti on it.
Output docs/demo.gif
Set Shell "bash"
Set FontSize 15
Set Width 1200
Set Height 1060
Set Padding 24
Set TypingSpeed 35ms
Set Theme "GitHub Dark"
Set WindowBar Colorful

Hide
Type `e=$PWD/examples/agent-claims && cd "$(mktemp -d)" && git init -q && git config user.name demo && git config user.email demo@example.com`
Enter
Type `cp $e/base/app.py . && git add app.py && git commit -qm "Shop API" && cp $e/head/app.py . && cp $e/test_claims.py .`
Enter
Type `git commit -qam "Require an API token on /orders and /live" -m "Requests to /orders and the /live WebSocket without the token are now refused with 401. Nothing else changes."`
Enter
Type "export PS1='$ ' && clear"
Enter
Sleep 500ms
Show

Type "# An agent's commit claims:"
Enter
Type "git log -1 --format=%B"
Sleep 300ms
Enter
Sleep 3s
Type "# Each claim becomes a scenario:"
Enter
Type "grep -A1 '@pentimenti' test_claims.py | grep -v -- --"
Sleep 300ms
Enter
Sleep 4s
Type "clear && pentimenti HEAD~1 HEAD -s test_claims.py --no-cache"
Sleep 500ms
Enter
Sleep 14s
