# Defining policies

Policies live in `DB_PURGE_MCP_POLICIES`, a dict of policy name to definition.
Unset or empty means nothing is purgeable. Names match
`^[a-z][a-z0-9_]{0,63}$`. Here is one temporal policy, which purges by row age,
and one non-temporal policy, which purges by status and a numeric threshold:

```python
# settings.py
from django.db.models import Q

DB_PURGE_MCP_ALLOWED_MODELS = ["jobs.Job", "billing.Invoice"]

DB_PURGE_MCP_POLICIES = {
    "stale_failed_jobs": {
        "model": "jobs.Job",
        "description": "Failed or cancelled jobs past retention.",
        "select": Q(status__in=["failed", "cancelled"]),
        "exclude": Q(status="under_review"),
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
    "small_draft_invoices": {
        "model": "billing.Invoice",
        "description": "Draft invoices at or below a total, in a chosen currency.",
        "select": Q(status="draft"),
        "params": [
            {
                "name": "max_total",
                "type": "number",
                "field": "total",
                "op": "lte",
                "min": 0,
                "max": 100,
            },
            {
                "name": "currency",
                "type": "choice",
                "field": "currency",
                "choices": ["USD", "EUR"],
            },
        ],
    },
}
```

A policy has these keys:

- `model` (required): `"app_label.ModelName"`, which must also be in
  `DB_PURGE_MCP_ALLOWED_MODELS`.
- `description` (required): what the policy is for. The agent sees it in
  `list_policies`.
- `action` (optional): only `"delete"`, which is the default.
- `select` and `exclude` (optional): `Q` objects that only you write. The agent
  never sees or supplies them, and neither may be empty. A policy needs a
  `select` or at least one param.
- `params` (optional): zero to two entries, each with a `name` (of the same
  form as a policy name, and not `pk`) and a `type`:
  - `age_seconds`: an integer number of seconds. `field` is a `DateField` or
    `DateTimeField`. `op` is `lte` (the default, rows at least that old) or
    `gte` (rows no older than that). Needs integer `min` and `max` with
    `0 < min <= max`.
  - `number`: an int or a float, never a bool, NaN, or infinity. `field` is an
    integer, float, or decimal field. `op` is required, one of `lt`, `lte`,
    `gt`, `gte`. Needs finite `min <= max`. On an integer field, `min` and
    `max` must be integers and a float value is rejected too.
  - `choice`: the value must equal one entry of `choices` exactly. `choices` is
    a non-empty list of strings (for a character field) or of integers (for an
    integer field), with no repeats. Filters `field` by exact match.
- `max_rows` (optional): a positive integer no greater than
  `DB_PURGE_MCP_MAX_ROWS`. The effective cap is this value if set, else
  `DB_PURGE_MCP_MAX_ROWS`.

A param's `field` must be a plain column on the policy's model: no `__`, not
the primary key, and not a relation. Two params may share a field only as an
opposite-direction pair of the same type, such as `gte` and `lte`, which
defines a window. A window that is inverted or empty is rejected at preview,
and equal bounds are valid only when both ends are inclusive.

Policies are validated whenever they are loaded, which is on every tool call
and once when the server starts. Any violation raises `ImproperlyConfigured`,
and `purge_mcp_server` then refuses to start with a `CommandError` that carries
the detail. A policy whose `select` or `exclude` names a field that does not
exist fails the same way. Django reads settings once at startup, so restart the
server after changing them.
