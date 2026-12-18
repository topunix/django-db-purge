# cron-batched-delete

## Goal

Make the `db_purge` cron command delete expired rows in bounded batches
instead of one `count()` and one `queryset.delete()`, so a long purge on a
large, growing table holds no lock or snapshot longer than one batch. Ship the
change with a measured before and after.

## Scope

In:

- `dbpurge/management/commands/db_purge.py`:
  - New setting `DB_PURGE_BATCH_SIZE`: a positive integer, default 1000.
    Any other value (zero, negative, non-int, `bool`, float, string) raises
    `CommandError` before any query, including with `--dry-run`.
  - Delete in batches of at most that size. Each batch runs in its own
    transaction (`transaction.atomic()` per batch). The run is never wrapped
    in one outer transaction.
  - Compute the age cutoff once per policy at the start of the run and reuse it
    for every batch. Rows that age past it during the run wait for the next
    run.
  - A batch failure stops the whole run with `CommandError` and a non-zero
    exit. Earlier batches stay deleted. The error message reports how many rows
    were deleted before the failure.
  - New `--dry-run` flag: runs the same validation as a real run, reports the
    matching row count per policy, deletes nothing, exits zero.
  - The completion log line logs the deleted count, not the queryset (passing
    the queryset as a format argument re-runs the query).
- `benchmarks/` (new): a script that seeds 500,000 expired rows on PostgreSQL
  and times the command before and after the change, with a concurrent writer
  inserting fresh rows into the same table at a fixed 50 inserts per second for
  the whole purge. Per run it records four numbers: total wall time, rows
  deleted per second, longest single transaction, and writer insert latency
  (p95 and max). Runs compared: unbatched (current behavior, kept in the script
  as the baseline) and batched at 100, 1000, and 10000. `benchmarks/README.md`
  holds how to run it and the results table.
- Tests in `tests/test_db_purge.py` (see below).
- Docs (see below).

Out:

- The MCP path (`purge_mcp_server.py`, `policies.py`, the preview, token,
  execute handshake, row caps, allowlist). It is already bounded by the row
  cap and must not change.
- A CI performance gate or any timing assertion in CI. The benchmark is run by
  hand on PostgreSQL and is not added to CI. Numbers are reported, not gated.
- Benchmarking the MCP path.
- Changing the `DB_PURGE_BATCH_SIZE` default from 1000 on this branch. If the
  measured numbers show 1000 is not the best tradeoff, record that in the PR
  and leave the default for the maintainer to decide.
- `docs/roadmap.md`.

## Files touched

- dbpurge/management/commands/db_purge.py
- tests/test_db_purge.py
- benchmarks/ (new: script, README.md with results table)
- docs/settings.md
- docs/scheduled-purging.md
- README.md (only if its db_purge section describes the old single-delete behavior)
- pyproject.toml / MANIFEST.in (only if strictly needed so lint, mypy, or the
  sdist handle `benchmarks/`; any ignore names a specific code and a one-line
  reason)
- docs/tasks/cron-batched-delete.md (this file)

## Acceptance criteria

- `grep -n "DB_PURGE_BATCH_SIZE" dbpurge/management/commands/db_purge.py`
  shows the setting is read with default 1000.
- Tests show invalid `DB_PURGE_BATCH_SIZE` values (0, -1, `"10"`, `1.5`,
  `True`, `None`) raise `CommandError` before any query, with and without
  `--dry-run`.
- A test on a toy model with matches greater than the batch size asserts the
  command deletes in more than one batch (for example by counting delete
  queries with `CaptureQueriesContext`, or by wrapping the batch delete) and
  that all expired rows are gone and unexpired rows remain. This is the roadmap
  Verify marker.
- A test shows each batch commits separately: with a failure injected on batch
  N, batches before N stay deleted, `CommandError` is raised, its message
  contains the number of rows deleted before the failure, and the run stops
  (no later batch runs). Use `TransactionTestCase` where real commits matter.
- A test shows the cutoff is computed once per policy: rows that become
  expired mid-run (after the first batch) are not deleted by that run.
- A test shows `--dry-run` reports the matching count per policy, deletes
  nothing, exits zero, and rejects an invalid policy or batch size exactly as a
  real run does.
- A test shows the completion log line contains the deleted count and runs no
  extra query for it (`assertNumQueries` or equivalent around the log call).
- `grep -n "expired_records$\|, expired_records" dbpurge/management/commands/db_purge.py`
  shows no queryset passed as a log argument.
- `git diff origin/master...HEAD -- dbpurge/policies.py dbpurge/management/commands/purge_mcp_server.py`
  is empty.
- `benchmarks/` contains the script. `benchmarks/README.md` has the results
  table. Numbers in it are measured on PostgreSQL by running the script. If
  PostgreSQL could not be run in the implementing session, the table is marked
  `pending`, no number is estimated, and the PR is opened as a draft.
- The benchmark baseline (unbatched) is measured against the code before the
  change, and batched runs after it, on the same machine and database.
- No timing assertions or benchmark steps added to `.github/workflows/`.
- `python runtests.py`, `ruff check .`, `ruff format --check .`, `mypy` all pass.
- No em dashes in any docs or docstrings added or changed:
  `git diff origin/master...HEAD -- '*.md' '*.py' | grep '^+' | grep -c '—'` prints 0.

## Tests to add

In `tests/test_db_purge.py`, using the existing toy model:

- Multi-batch deletion (Verify marker), single-batch edge cases (matches equal
  to and below the batch size, zero matches).
- Invalid `DB_PURGE_BATCH_SIZE` values, with and without `--dry-run`.
- Default batch size is 1000 when the setting is unset.
- Failure mid-run: earlier batches stay deleted, error reports the count, run
  stops, exit is non-zero (`CommandError`).
- Cutoff computed once per policy and reused across batches.
- `--dry-run`: counts per policy, no deletion, zero exit, same validation.
- Completion log carries the count and does not re-run the query.

## Docs to update

- docs/settings.md: document `DB_PURGE_BATCH_SIZE` (type, default, error
  behavior) in the `db_purge` section.
- docs/scheduled-purging.md: batch behavior, per-batch transactions, partial
  progress on failure, cutoff fixed per run, and `--dry-run`.
- benchmarks/README.md: how to run, what is measured, results table.
- README.md only if it describes the old behavior.
- No em dashes.

## Roadmap item addressed

`cron-batched-delete` (roadmap item 1). Per the command, docs/roadmap.md is not
edited here; the maintainer removes the entry after merge.

## Deviations

- Two existing mock-based tests (`test_expired_records_deletion` and
  `test_expired_records_deletion_no_expired`) asserted the old `count()` return
  through a mocked queryset. They were replaced by the database-backed tests in
  `tests/test_db_purge.py`, since the deletion no longer goes through `count()`.
- The spec's own em dash grep prints 1, not 0, because the spec file quotes the
  `'—'` character inside that command. No other added line contains one.
- Each benchmark run is repeated 3 times and the table reports medians (worst
  value for writer max), to damp noise. The spec did not ask for repeats.
- The benchmark creates an index on the time column, as a real table would.
  `psycopg` is needed to run it but is not added as a project dependency.
