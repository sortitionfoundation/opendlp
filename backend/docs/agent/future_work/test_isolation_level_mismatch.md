# The integration tests run at a different isolation level from production

## Background

Production's session factory, `create_session_factory()` in
`src/opendlp/adapters/database.py`, sets no isolation level, so Postgres uses
its default, **READ COMMITTED**. It also sets `expire_on_commit=False`.

The `postgres_engine` fixture in `tests/conftest.py` builds the engine that the
integration tests use, through `postgres_session_factory`, and differs on both:

```python
engine = create_engine(..., isolation_level="SERIALIZABLE", ...)
...
session_factory = sessionmaker(bind=postgres_engine)   # expire_on_commit defaults to True
```

Nothing records why. The setting arrived in 870515e3 (2025-08-19, "Major work
to get CLI tests working"), whose message is about SQLite in-memory databases
and fixtures that create and drop tables. It says nothing about isolation.

The other test databases differ again:

- **e2e** (`create_app("testing_postgres")`) goes through
  `create_session_factory()`, so it matches production.
- **BDD**: the server matches production. The `test_database` fixture that
  steps use to seed data builds a plain engine, which is READ COMMITTED with
  `expire_on_commit=True`.
- **Component** tests use `FakeUnitOfWork`, which has no transactions.

## Why it matters

Found while planning step 6 of
[more-adapters/plan.md](../more-adapters/plan.md#3-selection-logic-out-of-the-celery-tasks).
Two sessions append to a `SelectionRunRecord`'s `log_messages`: one read the
record before the other committed, and writes after it.

- **At SERIALIZABLE (the integration tests)**, the second commit fails with
  `could not serialize access due to concurrent update`.
- **At READ COMMITTED (production)**, it succeeds and silently overwrites the
  other session's line. A throwaway test showed `['start', 'end']`, with the
  middle line lost.

So an integration test of a concurrency bug fails loudly where production loses
data quietly. A test can also pass for a reason production does not share. A
test that would show a lost update instead shows a serialisation error, which
reads as a test-setup problem rather than the bug.

`expire_on_commit` changes the same kind of outcome. With it True, an object
reloads after a commit, so a test can read fresh values that production's
session, holding the object stale, would not.

## What the change could be

1. **Make the test engine match production.** Drop `isolation_level`, and pass
   `expire_on_commit=False` to the session factory, or better, build it with
   `create_session_factory()` against the test URL, so the two cannot drift.
   Then run the full suite. Anything that fails was relying on the stricter
   level or on reloading after a commit, and is worth reading case by case.
2. **Make production stricter** (REPEATABLE READ or SERIALIZABLE). Concurrent
   writes would then fail rather than overwrite, but every entrypoint would need
   to retry on a serialisation failure. That is a much bigger change, and not
   one to make in order to match the tests.
3. **Leave it, but have a test that is about concurrency set its level
   explicitly**, as the step 6 lost-update test will. This doesn't fix the
   general mismatch.

Option 1 is the obvious one. It is its own change because it can move results
across the whole integration suite.
