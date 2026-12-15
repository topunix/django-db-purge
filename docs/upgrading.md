# Upgrading from 1.x to 2.0

## Scheduled purging

Nothing changes. `db_purge` and `DB_PURGE_RETENTION_POLICIES` work as they
did in 1.x.

## MCP server

The tool interface changed. In 1.x the agent named the model, the column,
and the retention period. In 2.0 you define a policy and the agent picks it
by name.

A 1.x call:

```json
{
  "app_name": "jobs",
  "model_name": "Job",
  "time_column": "created_at",
  "retention_seconds": 2592000
}
```

In 2.0, define the policy once in settings:

```python
DB_PURGE_MCP_ALLOWED_MODELS = ["jobs.Job"]

DB_PURGE_MCP_POLICIES = {
    "old_jobs": {
        "model": "jobs.Job",
        "description": "Jobs past retention.",
        "params": [
            {
                "name": "older_than_seconds",
                "type": "age_seconds",
                "field": "created_at",
                "min": 2592000,  # the agent cannot go below 30 days
                "max": 315360000,
            },
        ],
    },
}
```

The agent then calls `preview_purge` and `execute_purge` with:

```json
{
  "policy_name": "old_jobs",
  "params": {"older_than_seconds": 2592000}
}
```

## What to change

- **Add `DB_PURGE_MCP_POLICIES`.** Without it nothing is purgeable.
  `DB_PURGE_MCP_ALLOWED_MODELS` is still required, and every policy's model
  must be listed in it.
- **Update agent prompts and clients.** `list_purge_candidates` is removed.
  Use `list_policies`. The `app_name`, `model_name`, `time_column`, and
  `retention_seconds` arguments are rejected.
- **Require fastmcp 4.x.** The `mcp` extra now installs `fastmcp>=4,<5`.

## Behavior changes

- **A preview over the row cap is refused.** It issues no token. In 1.x a
  preview reported any count and only the execute enforced the cap.
- **`DB_PURGE_MCP_MAX_ROWS` must be a positive integer.** A value of 0 is
  invalid and the server will not start. In 1.x a value of 0 blocked every
  purge. To block every purge in 2.0, leave `DB_PURGE_MCP_POLICIES` unset.

# Upgrading from 2.0 to 2.1

## Supported Django versions

Django 4.2, 5.0, and 5.1 are no longer supported. The floor is now Django
5.2, and `install_requires` says `Django>=5.2`. Upgrade Django before
upgrading django-db-purge. CI tests Django 5.2, 6.0, and 6.1.
