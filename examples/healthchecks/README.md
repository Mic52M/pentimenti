# Checking a security claim in Healthchecks

[c51c7125](https://github.com/healthchecks/healthchecks/commit/c51c7125) says: a used TOTP code could be replayed by writing it with Unicode digits that normalize to ASCII; the fix tracks the last accepted time step instead. The tests of the commit mock `pyotp.TOTP`, so none of them sends a real code. [test_s_c51c712.py](test_s_c51c712.py) does, in two scenarios: a used code written in fullwidth digits (`９７８７２５`) must now be refused, and a fresh code must still log in.

```bash
git clone https://github.com/healthchecks/healthchecks && cd healthchecks     # then install it as its docs say, plus pentimenti
cp /path/to/pentimenti/examples/healthchecks/test_s_c51c712.py hc/api/tests/
pentimenti c51c7125~1 c51c7125 -s hc/api/tests/test_s_c51c712.py -- python manage.py test
```

```console
9 changes in behaviour, seen in 2 of 2 scenarios; 5 more in database reads.
Verdict: all 2 claims met, no risk found, 1 changed line never executed.
Scenario names below start with hc.api.tests.test_s_c51c712.TotpClaimsTestCase.

EXPECTATIONS
2 of 2 expectations met.
 * ok test_a_fresh_code_still_logs_in (expected same in '/accounts/login/two_factor/totp/')
     no change observed
 * ok test_a_used_code_in_other_digits_is_rejected (expected change in '/accounts/login/two_factor/totp/')
     1 change observed

RESPONSES
 * POST /accounts/login/two_factor/totp/: status  [1 scenario, e.g. test_a_used_code_in_other_digits_is_rejected]
     was: 302 -> /projects/<uuid>/checks/
     now: 200 Running with an insecure SECRET_KEY value, do not use in production. Too Many Requests Please try again later.

DATABASE WRITES
 * INSERT api_tokenbucket no longer runs  [2 scenarios, e.g. test_a_fresh_code_still_logs_in]
     was, e.g.: value='totpc-1-630473', tokens=1.0
 * UPDATE accounts_profile now also runs  [2 scenarios, e.g. test_a_fresh_code_still_logs_in]
     now, e.g.: totp_last_timecode=59922480 where id=1, totp_last_timecode<59922480
 ...
```

The old version logged in with the replayed code; the new one refuses it. `totp_last_timecode` is the current 30-second time step, so that number is different on every run. A first version of the scenario used Arabic-Indic digits (`٩٧٨٧٢٥`), which NFKC does not turn into ASCII: both versions refused that code, and pentimenti said `1 of 2 claims not met`. The claim was right and the scenario wrong, which is why a claim that is not met is worth a look before it is believed.

## The same commit with the old tests

Without a scenario, the old tests run on both versions. Four of them now fail, and the report says why:

```console
Verdict: 4 scenarios now fail (all where the test's mock is no longer called), no risk found, 7 changed lines never executed.
Every test ran: hc/accounts/forms.py:10 (base) changes code that runs on import.
...

SCENARIOS THAT NOW FAIL
 ...
 * hc.accounts.tests.test_login_totp.LoginTotpTestCase.test_it_logs_in: [mocked TOTP().verify no longer called: the test may mock what the code no longer uses] AssertionError: 200 != 302 : Response didn't redirect as expected: Response code was 200 (expected 302)
 ...
```

They mock `TOTP().verify`, which the new code replaced with `verify_and_get_timecode`: the failures come from the tests, not from a regression. `--tests head` runs the commit's own tests instead.
