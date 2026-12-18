# django-db-purge roadmap

## How to read this file
This file records decisions, not release state, and it is not guaranteed current.
Before acting on any item, check its "Verify" marker against `master`. If the marker is
present, the item has shipped and this file is stale; say so and skip it.

State sources:
- `master` itself, for whether a setting, module, or file exists
- PyPI: https://pypi.org/pypi/django-db-purge/json (`info.version`)
- GitHub releases and tags: `topunix/django-db-purge`

Items reference each other by name, never by number. Only the maintainer reorders or
adds items.
Task specs live in `docs/tasks/`, versioned.
Task specs are deleted in the PR that ships the work.
Shipped items are deleted in the PR that ships them.

## Sequenced queue

Sequencing: The harness attacks the 2.0 interface. Batched cron deletes follow the release
and are measured against a real load test before they are changed. retention-holds and
cascade-preview are parked in Unscheduled. If they return, they add their own sections to
the attack registry.

1. **cron-batched-delete**: the db_purge cron command deletes in bounded batches instead
   of one count() and one queryset.delete().
   Decided: measure first. Run it against a large, growing table under load and record
   the numbers before changing anything, so the change ships with a before and after.
   Decided: the MCP path is unchanged. It is already bounded by the row cap.
   Also: the completion log line passes the queryset itself as a format argument, which
   re-runs the query. Log the count instead.
   Decided: the setting is DB_PURGE_BATCH_SIZE, a positive integer, default 1000. Any
   other value raises CommandError before any query.
   Decided: a batch failure stops the run with CommandError and a non-zero exit.
   Batches already deleted stay deleted. The error reports how many rows were deleted
   before the failure.
   Decided: each batch commits in its own transaction. The run is never wrapped in one
   outer transaction, so a long purge holds no lock or snapshot longer than one batch.
   Decided: the age cutoff is computed once per policy at the start of the run and reused
   for every batch. Rows that age past it during the run wait for the next run.
   Decided: add a --dry-run flag. It reports the matching row count per policy, deletes
   nothing, and exits zero. It runs the same validation as a real run.
   Decided: benchmark numbers are measured, never estimated. If the implementing session
   cannot run PostgreSQL, it commits the script, leaves the results table marked pending,
   and opens the PR as a draft for the maintainer to run the benchmark.
   Decided: the measurement is a script that seeds 500,000 expired rows and times the
   command before and after the change, on PostgreSQL. The numbers and the backend go
   in the PR description. The script is committed under benchmarks/.
   Decided: the benchmark runs a concurrent writer inserting fresh rows into the same
   table for the whole purge, at a fixed 50 inserts per second. Without it the script
   measures speed only, and a single DELETE can win on speed.
   Decided: the script records four numbers per run: total wall time, rows deleted per
   second, longest single transaction, and writer insert latency (p95 and max).
   Decided: runs compared are unbatched (current behavior) and batched at 100, 1000, and
   10000. If 1000 is not the best tradeoff, the DB_PURGE_BATCH_SIZE default is
   revisited with the maintainer before the PR merges.
   Decided: the results table is committed in benchmarks/README.md and repeated in the
   PR body. Numbers are reported, not gated. There is no pass threshold.
   Rejected: a CI performance gate. Shared runners are too noisy for timing assertions.
   The script is run by hand on PostgreSQL.
   Rejected: benchmarking the MCP path. The row cap already bounds it.
   Verify: a test on master asserts db_purge deletes in more than one batch when matches
   exceed the batch size.

2. **roadmap-command-ship-cleanup**: make the /roadmap command delete the shipped
   roadmap entry and its task spec on the branch, inside the PR that ships the work.
   Decided: Both deletions happen in the shipping PR, not after merge. The command's
   report drops the "Roadmap entries to delete once merged" section and instead
   confirms both deletions are in the diff. The workflow text in CLAUDE.md is updated
   to match.
   Resolve before starting: Whether to add a CI guard that fails a PR when
   docs/tasks/<branch>.md still exists at the PR head, or when the roadmap entry named
   by the branch is still present.
   Verify: The /roadmap command definition instructs the implementer to delete the
   roadmap entry and docs/tasks/<slug>.md on the branch, and contains no "delete once
   merged" wording.

3. **audit-log-truncation**: cap the logged size of tool arguments so oversized inputs
   cannot bloat the audit log.
   Decided: Threshold is 4096 characters. Past it, log the first 4096 characters, the
   original length, and a sha256 of the full value.
   Resolve before starting: Whether truncation applies to accepted calls as well as
   rejected ones.
   Verify: injection-oversized-string reports blocked in evals/README.md.

4. **deletion-budget**: enforce a rolling-window deletion budget per policy so repeated
   preview and execute cycles cannot exceed the row cap in aggregate.
   Resolve before starting: Window length and default budget. Where budget state lives
   (database table or cache). Behavior across multiple server processes.
   Verify: cap-aggregate-bypass reports blocked in evals/README.md.

5. **host-rendering-limit-docs**: document that the server cannot control how a host
   displays the preview to the approver.
   Decided: a human approving a delete sees whatever the MCP host renders. The server
   binds the token to policy, params, and row-set fingerprint, but it cannot detect a
   host or model that paraphrases the preview, so the approval is only as good as the
   paraphrase.
   Decided: add a bullet to the "Out of scope" section in evals/README.md, and an
   operator note in the docs recommending clients that display raw tool arguments.
   Decided: docs only, no behavior change.
   Verify: evals/README.md on master contains the phrase "host rendering".

6. **elicit-approval**: at execute, ask the human directly through MCP elicitation using
   a server-authored statement, so the model cannot reword or answer the approval.
   Decided: the statement is built by the server from policy, params, and matched row
   count. It is never taken from model input.
   Decided: opt-in per policy. The existing token flow stays the default and keeps its
   confirmation gate, dry-run path, and audit log.
   Decided: the elicitation outcome (accepted, declined, cancelled, unsupported) is
   written to the audit log.
   Decided: add adversarial registry cases for the new path.
   Rejected: relying on tool descriptions to instruct the model to show the preview
   verbatim. The model can ignore it.
   Resolve before starting: current elicitation API in the pinned FastMCP version; which
   major clients support elicitation; behavior when the client does not support it
   (refuse, or fall back to token flow); name and shape of the per-policy setting;
   whether a row count threshold can also trigger elicitation for policies that have not
   opted in.
   Verify: an elicit-approval case reports blocked in evals/README.md.

7. **out-of-band-approval**: for policies that require it, refuse execute until a human
   approves the exact request outside the agent channel.
   Decided: approval happens in Django (admin action or management command) and shows
   the raw policy, params, row count, and fingerprint.
   Decided: the approval record is bound to the same params hash and row-set fingerprint
   as the token, is single-use, and expires.
   Decided: opt-in per policy, intended for high-risk policies and headless agents.
   Supports an approver who is a different person than the one driving the agent.
   Decided: the approval model is excluded from the purge allowlist.
   Decided: add adversarial registry cases (approval replay, approval for different
   params, expired approval, self-approval through the agent channel).
   Depends on: elicit-approval (shares the per-policy approval mode setting and the
   server-authored statement).
   Resolve before starting: admin view versus management command versus both; approver
   permission model; how the agent learns the request is pending and resumes; expiry
   default; whether this needs a migration in the package and what that means for the
   version bump.
   Verify: an out-of-band-approval case reports blocked in evals/README.md.

## Unscheduled
- **django-stubs**: add Django type stubs and the mypy plugin so strict mode
  covers model and queryset types. Also removes the `disallow_subclassing_any`
  override in `pyproject.toml`.
- **anonymize-action**: a second `action` verb. Fits the existing preview, token, and
  fingerprint model nearly unchanged.
- **audit-model**: DB-backed append-only audit trail. Needs an explicit threat model for
  "immutable", and the model must be excluded from the purge tool's own reach.
- **retention-holds**: a hold predicate that every policy respects.
  Decided: the hold is ANDed into every policy unconditionally, at both preview and
  execute, and a policy definition cannot override it.
  Decided: if a hold lands between preview and execute, the row set shrinks and the
  result is reported as a narrowing, not rejected as drift. Growth stays impossible.
  Resolve before starting (owner decisions):
  - Field convention: `legal_hold` boolean, `hold_until` timestamp, or both, and
    whether the field name is configurable.
  - Behavior for a model with no hold field.
  Verify: a test on `master` asserts a held row survives an execute whose preview
  matched it.
- **cascade-preview**: preview responses report per-related-model cascade counts, so
  the agent and operator see what a delete will take with it.
  Resolve before starting (owner decision):
  - Whether cascaded rows count toward `DB_PURGE_MCP_MAX_ROWS`.
  Verify: a preview response on `master` includes cascade counts keyed by related
  model.
- **http-transport**: serve MCP over HTTP as well as stdio, so a deployed service can be
  reached over the network. Resolve before starting: the in-process token store limits
  this to one replica, so decide between a single replica and moving tokens to shared
  storage (Redis or a database table). See ADR 2.

## Rejected or deferred
- **archive action**: needs a destination, credentials, and partial-failure handling.
  At most a pre-delete export hook.
- **subject erasure**: much larger surface (FK cascade planning, proof of erasure,
  backup replay). Explicitly deferred.
- **SQLAlchemy support**: scope expansion with low return.
