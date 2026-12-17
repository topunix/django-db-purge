# Tools and the safety handshake

## Tools

- **`list_policies()`**
  Read-only. Returns each policy's `name`, `description`, `model`, `action`
  (always `"delete"`), effective `max_rows`, and its params. Each param has a
  `name` and a `type`. An `age_seconds` param also lists its `op` (`lte`
  selects rows older than the age, `gte` rows newer) and `min` and `max`. A
  `number` param lists `op`, `min`, `max`, and `integer_only`, which is true
  when a float such as `5.0` will be rejected. A `choice` param lists its
  `choices`. It never returns a policy's `select`, its `exclude`, or the fields
  its params filter on. An empty list means nothing is purgeable.

- **`preview_purge(policy_name, params=None)`**
  Read-only. Loads the named policy, validates `params` against it before
  touching the database, counts the matching rows, and returns up to 5 sample
  rows (the primary key plus the current value of each param, keyed by param
  name, never the full row), a `confirmation_token`, and `token_expires_at`. A
  match count above the policy's effective row cap is refused and no token is
  issued. Performs no deletion.

- **`execute_purge(policy_name, confirmation_token, params=None)`**
  Deletes the rows a `preview_purge` call matched, but only with that call's
  `confirmation_token`. Any unknown token, expired token, or token issued for a
  different policy or different params fails with the same "invalid or expired
  confirmation token" error, so a caller can't distinguish which of those it
  was. If the matched row set has changed since the preview, the call is
  rejected outright.

`params` must contain exactly the params the policy declares: a missing or
extra key is rejected, and there are no defaults. A policy that declares none
takes `params` omitted, `null`, or `{}`. Each value must match its param's type
and bounds (or be one of its choices) exactly, and is checked as the client
sent it, so a JSON `true` is never accepted as a number. Nothing in a request
can name a model, a column, or a filter.

## Safety handshake

There is no path to deletion without a prior, matching preview:

1. Call `preview_purge` to see what would be deleted and get back a
   `confirmation_token`.
2. Call `execute_purge` with that token and the identical parameters, before it
   expires (5 minutes).

Tokens are single-use: a successful `execute_purge` consumes the token, so it
cannot be replayed. Tokens are also bound to the policy name and the exact
validated params that produced them, so changing either invalidates the token
even if it hasn't expired. A token presented with a different policy or
different params is used up by that attempt, so the correct call afterwards is
rejected too and needs a fresh preview. Once a token matches, a failure that
isn't the caller's fault, such as a row-cap breach, a changed row set, or a
database error, reinstates it so a retry with the same token can still succeed.

A token binds the exact set of rows the preview matched, not just the
parameters. `execute_purge` deletes only those rows, by primary key, so a row
that starts matching the policy after the preview is never deleted. Before
deleting, it re-runs the policy's filter (its `select`, its `exclude`, and the
params) and compares a fingerprint of the matched rows against the preview's.
If the row set has changed, the call is rejected with a distinct error naming
both row counts, and you need a fresh `preview_purge`.

The clock is frozen at preview. `execute_purge` re-runs the filter with the
time `preview_purge` used, not the current time, so a row that ages past an
`age_seconds` cutoff after the preview is not part of the set and does not
cause a rejection. The time is held by the server with the token and is never
accepted from the caller. With op `gte`, a deleted row can be older than the
bound at execute by at most the token lifetime, because the deleted rows are
exactly the previewed ones.

Two limits apply to that guarantee:

- **In-place modification.** The fingerprint covers primary keys only by
  default, so a row that is modified but still matches is still deleted. Set
  `DB_PURGE_MCP_FINGERPRINT_FIELDS` to include specific column values in it and
  reject in-place modifications too.
- **Cascades.** The row cap bounds the rows a policy matches, not cascade
  fan-out: `ON DELETE CASCADE` relations can remove additional related rows
  beyond the cap.

For the full rationale, see
[DESIGN.md](https://github.com/topunix/django-db-purge/blob/master/DESIGN.md),
including the
[cascade limitation](https://github.com/topunix/django-db-purge/blob/master/DESIGN.md#adr-3-row-set-fingerprinting).
