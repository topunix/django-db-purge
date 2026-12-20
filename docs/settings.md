# Settings reference

The package has two entry points with separate settings:

| Entry point | Command | Setting | Selects rows by |
| --- | --- | --- | --- |
| MCP server | `purge_mcp_server` | `DB_PURGE_MCP_POLICIES` | Named policies |
| Scheduled purging | `db_purge` | `DB_PURGE_RETENTION_POLICIES` | Age only |

Four settings configure the MCP server. For the shape of a policy, see
[Defining policies](policies.md).

- **`DB_PURGE_MCP_ALLOWED_MODELS`**
  List of models that may be purged via MCP, in `"app_label.ModelName"` format
  (e.g. `["tests.SampleRecord"]`). Matched case-insensitively. Defaults to an
  empty list, meaning nothing is purgeable until you configure it. Every
  policy's `model` must be listed, which is checked when policies load and
  again on every tool call.

- **`DB_PURGE_MCP_POLICIES`**
  The purge policies an agent may select, as a dict of policy name to
  definition. Unset or empty means nothing is purgeable.

- **`DB_PURGE_MCP_MAX_ROWS`**
  Maximum number of matching rows an `execute_purge` call may delete,
  re-checked at execute time even if the preview was under the cap. Must be a
  positive integer. Defaults to `10000`. A policy may set a lower `max_rows` of
  its own, and a preview whose match count exceeds the effective cap is
  refused. Cascades are not counted (see [Safety handshake](tools.md#safety-handshake)).
  It also bounds the size of the row-set fingerprint a preview stores.

- **`DB_PURGE_MCP_FINGERPRINT_FIELDS`**
  Optional and opt-in. Maps a model label to the extra columns to include in
  that model's row-set fingerprint, e.g. `{"tests.SampleRecord": ["label"]}`.
  Model labels are matched case-insensitively. Defaults to an empty dict, so
  fingerprints cover primary keys only (see
  [Safety handshake](tools.md#safety-handshake)). No model is assumed to have an
  `updated_at` or version column: configure whichever columns matter to you.
  The setting is validated at startup and on every tool call. A key that is not
  the label of an installed model, a value that is not a list or tuple (a bare
  string is refused), or an entry that is not a concrete column of the model
  raises `ImproperlyConfigured`. That disables every policy: `purge_mcp_server`
  refuses to start, and each tool call returns the opaque "Purge policies are
  not available" error, with the detail only in the `dbpurge.policies` log. A
  label for an installed model outside `DB_PURGE_MCP_ALLOWED_MODELS` is
  accepted and has no effect. Two keys that name the same model, however they
  are cased, are refused as a duplicate.

## Scheduled purging (`db_purge`)

- **`DB_PURGE_RETENTION_POLICIES`**
  The age-based policies the `db_purge` command applies. See
  [Scheduled purging](scheduled-purging.md).

- **`DB_PURGE_BATCH_SIZE`**
  Maximum rows `db_purge` deletes per transaction. A positive integer,
  defaulting to `1000`. Any other value (zero, a negative number, a string, a
  float, a bool, or `None`) raises `CommandError` before any query, including
  with `--dry-run`. Does not affect the MCP server, which is bounded by
  `DB_PURGE_MCP_MAX_ROWS`.
