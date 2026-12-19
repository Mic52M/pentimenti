# Scenarios for five Mealie commits

Written from the source change alone, without reading the tests of the commit. Each file name ends with the commit it is for.

```bash
git clone https://github.com/mealie-recipes/mealie && cd mealie     # then install it as its docs say, plus pentimenti
mkdir -p tests/scenarios && cp /path/to/pentimenti/examples/mealie/test_s_9e5af2b.py tests/scenarios/
pentimenti 9e5af2b~1 9e5af2b -s tests/scenarios/test_s_9e5af2b.py
```

## A commit written with a coding agent, checked with the old tests

[d6f31f4b3](https://github.com/mealie-recipes/mealie/commit/d6f31f4b3) ("use On Hand foods in the Recipe Finder when you select no food or tool") was co-authored by a coding agent. Its diff also edits an existing test, adding `includeFoodsOnHand=False` to the case with no filters. pentimenti's default runs the old tests on both versions, so no scenario file is needed. The output below is shortened where it says `...`:

```bash
pentimenti d6f31f4b3~1 d6f31f4b3 -- python -m pytest -q tests/integration_tests/user_recipe_tests/test_recipe_suggestions.py
```

```console
1 change in behaviour, seen in 1 of 30 scenarios; 5 more in database reads.
Verdict: 1 scenario now fails, no risk found, every changed line executed.
Every test ran: 30 of 30 tests reach the change.
Scenario names below start with tests/integration_tests/user_recipe_tests/test_recipe_suggestions.py::

RESPONSES
 * GET /api/recipes/suggestions: items lost 10 items  [1 scenario, e.g. test_suggestion_filter[False-False]]
     was: hf8ibhctgn / 5hp4mvamys / u16p9n3sqm / 7pu4bnadox

DATABASE READS
 * SELECT recipes: query changed: recipes.user_id WHERE (EXISTS (SELECT 1 FROM users WHERE users.id = r… -> recipes.user_id WHERE 0 = 1 ORDER  [1 scenario]
 ...

SCENARIOS THAT NOW FAIL
 * test_suggestion_filter[False-False]: assert 0 == 10 (tests/integration_tests/user_recipe_tests/test_recipe_suggestions.py:116)
...

Note: tests/integration_tests/user_recipe_tests/test_recipe_suggestions.py was changed, but the tests of base ran on both versions, so an edited test cannot hide a change. Add --tests head to run the new tests on both.
```

A client that asks for suggestions without filters, and does not send `includeFoodsOnHand`, used to get every recipe and now gets only those that use a food marked as on hand: none, for a user who has marked none. The change may well be intended for the app's own page; the point is that the edited test no longer shows it, and the old one does.
