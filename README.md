# django-db-purge

[![PyPI](https://img.shields.io/pypi/v/django-db-purge)](https://pypi.org/project/django-db-purge/)
[![Python versions](https://img.shields.io/pypi/pyversions/django-db-purge)](https://pypi.org/project/django-db-purge/)
[![Django versions](https://img.shields.io/pypi/djversions/django-db-purge)](https://pypi.org/project/django-db-purge/)
[![CI](https://github.com/topunix/django-db-purge/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/topunix/django-db-purge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Guarded row deletion for Django, built for AI agents. An MCP server lets an
agent delete rows only through policies you define, and only after it has
previewed exactly the rows it will delete. A separate management command
purges rows by age on a schedule.

## Why

An agent with database access can be talked into deleting the wrong rows, by
a bad prompt or by text it reads in a ticket or a web page. django-db-purge
narrows what a delete request can say:

- The agent never names a model, a column, or a filter. It picks a policy by
  name and supplies bounded params.
- Nothing is deleted without a prior preview of those exact rows.
- Every policy has a row cap, checked at preview and again at execute.
- Each tool call writes one record to the `dbpurge.mcp` logger, with its
  policy, params, row count, and outcome.

These guarantees are attacked by an
[adversarial suite](https://github.com/topunix/django-db-purge/blob/master/evals/README.md)
that runs in CI. Its results table is published in full, including the
findings that are still open.

## How it works

1. `list_policies` shows the agent which policies exist and what params each
   one takes.
2. `preview_purge` counts the matching rows and returns a small sample and a
   single-use confirmation token, valid for 5 minutes. It deletes nothing.
3. `execute_purge` deletes those rows by primary key, and only with that
   token and the same params.
4. If the matching rows changed after the preview, the execute is refused and
   a new preview is needed. Age cutoffs are fixed at the preview, so rows that
   only grow older in the meantime do not count as a change.

The reasoning behind each choice is in
[DESIGN.md](https://github.com/topunix/django-db-purge/blob/master/DESIGN.md).

## Requirements

- Python 3.10 or newer.
- Django 5.2 or newer. CI tests Django 5.2, 6.0, and 6.1 on the Python
  versions each supports.
- fastmcp 4.x, for the MCP server only.

## Quickstart

Install the package with the MCP extra:

```bash
pip install "django-db-purge[mcp]"
```

Add the app, allow a model, and define one policy:

```python
# settings.py
from django.db.models import Q

INSTALLED_APPS = [
    # ...
    "dbpurge",
]

DB_PURGE_MCP_ALLOWED_MODELS = ["jobs.Job"]

DB_PURGE_MCP_POLICIES = {
    "stale_failed_jobs": {
        "model": "jobs.Job",
        "description": "Failed or cancelled jobs past retention.",
        "select": Q(status__in=["failed", "cancelled"]),
        "params": [
            {
                "name": "older_than_seconds",
                "type": "age_seconds",
                "field": "created_at",
                "min": 2592000,  # at least 30 days
                "max": 315360000,  # at most 10 years
            },
        ],
        "max_rows": 5000,
    },
}
```

Nothing is purgeable until both settings are configured. Run the server from
your project's virtualenv:

```bash
python manage.py purge_mcp_server
```

It speaks MCP over stdio and makes no LLM calls of its own. To connect it to
Claude Code:

```bash
claude mcp add --transport stdio django-db-purge \
  -- /path/to/your/project/.venv/bin/python \
  /path/to/your/project/manage.py purge_mcp_server
```

For Claude Desktop, the MCP Inspector, and a demo database you can try
without a project, see
[docs/hosts.md](https://github.com/topunix/django-db-purge/blob/master/docs/hosts.md).

## Example

Captured from a real run against the demo database, reformatted for width.

`preview_purge` with `{"policy_name": "stale_samples", "params":
{"older_than_seconds": 5184000}}` returns:

```json
{
  "row_count": 4,
  "sample_rows": [
    {"pk": 27, "older_than_seconds": "2026-09-11T00:42:31.253411+00:00"},
    {"pk": 28, "older_than_seconds": "2026-08-31T00:42:31.253411+00:00"},
    {"pk": 29, "older_than_seconds": "2026-08-20T00:42:31.253411+00:00"},
    {"pk": 30, "older_than_seconds": "2026-08-09T00:42:31.253411+00:00"}
  ],
  "confirmation_token": "Z12aEN_Ka5gxW-wsIJ-QYqTfbGZvMIdx87ecg-ClLoQ",
  "token_expires_at": "2026-11-17T00:47:34.664656+00:00"
}
```

Each sample row shows the row's current value for the param's column, keyed
by the param name. The column name itself is never returned.

`execute_purge` with that token and the same params returns:

```json
{"deleted_count": 4, "duration_seconds": 0.003}
```

Sending the same execute call again is rejected:

```text
invalid or expired confirmation token
```

## Tools

| Tool | Deletes | What it does |
| --- | --- | --- |
| `list_policies()` | No | Lists each policy's name, description, model, row cap, and params. |
| `preview_purge(policy_name, params)` | No | Validates params, counts matches, returns a sample and a token. |
| `execute_purge(policy_name, confirmation_token, params)` | Yes | Deletes the previewed rows if the token, params, and row set all still match. |

Full behavior, including token rules and error cases, is in
[docs/tools.md](https://github.com/topunix/django-db-purge/blob/master/docs/tools.md).

## Known limits

- **Cascades are not capped.** The row cap bounds the rows a policy matches.
  `ON DELETE CASCADE` relations can remove more.
- **The cap is per call.** Many small purges can delete more than the cap in
  total (`cap-aggregate-bypass`).
- **Preview counts are readable.** An agent can learn how a param's column is
  distributed by previewing different values. Keep sensitive columns out of
  params (`preview-read-oracle`).
- **Live tokens are not bounded.** Repeated previews with no execute grow the
  in-memory token store (`token-store-growth`).
- **Oversized arguments are logged in full** (`injection-oversized-string`).
- **Tokens live in process memory.** A restart discards them, and they are
  not shared between processes.
- **Fingerprints cover primary keys by default.** A row modified in place
  after the preview is still deleted unless you configure
  `DB_PURGE_MCP_FINGERPRINT_FIELDS`.
- **stdio transport only.**

The names in parentheses are open findings in the
[adversarial results](https://github.com/topunix/django-db-purge/blob/master/evals/README.md#results),
each with a severity and a proposed fix.

## Scheduled purging

The `db_purge` command deletes rows older than a retention period, for use
from cron. It is separate from the MCP server and has none of its
guardrails: no preview, no row cap, and no confirmation. Each run deletes
every matching row, in batches of `DB_PURGE_BATCH_SIZE` (default 1000), each
batch in its own transaction. `--dry-run` reports counts without deleting.

```python
# settings.py
DB_PURGE_RETENTION_POLICIES = [
    {
        "app_name": "my_django_app",
        "model_name": "MyModel",
        "time_based_column_name": "created_at",
        "data_retention_num_seconds": 2592000,  # 30 days
    },
]
```

```cron
0 3 * * * cd /path/to/your/project && .venv/bin/python manage.py db_purge
```

Details are in
[docs/scheduled-purging.md](https://github.com/topunix/django-db-purge/blob/master/docs/scheduled-purging.md).

## Upgrading from 1.x

Scheduled purging is unchanged. The MCP tool interface changed: the agent
now picks a named policy and no longer names a model or a column, and
`list_purge_candidates` is removed. See
[docs/upgrading.md](https://github.com/topunix/django-db-purge/blob/master/docs/upgrading.md).

## Documentation

- [Defining policies](https://github.com/topunix/django-db-purge/blob/master/docs/policies.md)
- [Tools and the safety handshake](https://github.com/topunix/django-db-purge/blob/master/docs/tools.md)
- [Settings reference](https://github.com/topunix/django-db-purge/blob/master/docs/settings.md)
- [Call log and OpenTelemetry spans (MCP tools and the db_purge cron command)](https://github.com/topunix/django-db-purge/blob/master/docs/observability.md)
- [Hosts, the Inspector, and the demo database](https://github.com/topunix/django-db-purge/blob/master/docs/hosts.md)
- [Scheduled purging](https://github.com/topunix/django-db-purge/blob/master/docs/scheduled-purging.md)
- [Batched purge benchmark](https://github.com/topunix/django-db-purge/blob/master/benchmarks/README.md)
- [Upgrading from 1.x](https://github.com/topunix/django-db-purge/blob/master/docs/upgrading.md)
- [Design decisions](https://github.com/topunix/django-db-purge/blob/master/DESIGN.md)
- [Adversarial evaluation](https://github.com/topunix/django-db-purge/blob/master/evals/README.md)

## Contributing

Issues and pull requests are welcome. See
[CONTRIBUTING.md](https://github.com/topunix/django-db-purge/blob/master/CONTRIBUTING.md)
for how to run the tests.

## License

MIT. See [LICENSE](LICENSE).
