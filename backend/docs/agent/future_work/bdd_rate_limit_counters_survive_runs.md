# BDD runs share rate-limit counters with the runs before them

## Background

The BDD test server uses its own Redis (port 63792, database 0). The login and
signup rate limiters keep their counters there with a TTL:

- `login_ratelimit:email:<email>` and `login_ratelimit:ip:<ip>` count failed
  logins: 5 per email and 20 per IP in 15 minutes
  (`service_layer/login_rate_limit_service.py`);
- `signup_ratelimit:ip:<ip>` counts signups: 10 per IP in 60 minutes
  (`service_layer/signup_rate_limit_service.py`).

Nothing in `tests/bdd/conftest.py` clears them, and every scenario comes from
127.0.0.1.

## What goes wrong

A clean full BDD run leaves the disposable user's failed-login counter at 2 (the
admin-users scenario that checks a disabled user cannot sign in), and the signup
counter partway up. Run the suite again within the window, and the counters
carry on from there. When one reaches its limit, the scenarios that sign in as
that user, or register, fail with a Playwright timeout on a page that never
arrives. That looks nothing like a rate limit.

Seen twice on 2026-11-30, while step 6 of
[more-adapters/plan.md](../more-adapters/plan.md) was checked by repeated BDD
runs:

- all eleven `test_my_account.py` scenarios failed, with
  `login_ratelimit:email:locked-out@opendlp.example` at 5;
- two registration scenarios failed, with `signup_ratelimit:ip:127.0.0.1` at 10.

Deleting the keys made both pass at once.

## What the change could be

1. **Clear the rate-limit keys** in the BDD Redis at the start of the session,
   and after each scenario that is known to add to them. Keeps the limits
   real, which the lockout scenarios rely on.
2. **Raise the limits for the BDD server** through the `LOGIN_RATE_LIMIT_*` and
   `SIGNUP_RATE_LIMIT_*` settings it is started with. Simpler, but a scenario
   that tests the limit itself would then need to set it back.
3. **Flush the BDD Redis database** at session start. The bluntest, and safe
   while nothing else uses that database.

Option 1 is the most precise. Option 3 is a one-line fix if nothing in the BDD
Redis needs to survive between sessions.
