## What changes

## How it was checked

- [ ] A test fails without this change and passes with it
- [ ] `python -m pytest -q`
- [ ] If it touches the recorder, normalization or comparison: `pentimenti HEAD HEAD --all-tests` on a real app says "No change observed" (name the app)
