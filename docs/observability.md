# Observability

## Call log

Each tool call that reaches the tool writes exactly one record to the
`dbpurge.mcp` logger (a call FastMCP rejects during argument validation writes
none), so an operator can route it to an audit sink. Fields are attributes on
the `LogRecord`, not parsed from the message: `policy_name`, `params`,
`row_count`, `outcome`, `client_name`, `client_version`, and, on `consumed`,
`duration_seconds`. `outcome` is `listed`, `issued` (preview issued a token),
`consumed` (execute deleted), `rejected` (a policy, params, token or row cap
refusal, logged at WARNING), or `error` (an unexpected exception, logged at
ERROR). `client_name` and `client_version` are what the client self-reports at
connection time; they do not identify the model.

## OpenTelemetry spans

Install the optional extra to get one span per MCP tool call, and spans for the
`db_purge` cron command, in your traces:

```bash
pip install "django-db-purge[mcp,otel]"
```

The extra installs `opentelemetry-api` only. The spans are named
`dbpurge.list_policies`, `dbpurge.preview_purge` and `dbpurge.execute_purge`,
and carry at most three attributes: `dbpurge.policy_name` (absent for
`list_policies`), `dbpurge.outcome` (the same value the call log records) and
`dbpurge.row_count` (only when the call log has one). A `rejected` or `error`
outcome sets the span status to ERROR with no description. Param values,
confirmation tokens, refusal reasons and exception messages are never recorded
on spans or span events, because they can echo agent input.

django-db-purge never configures a tracer provider, SDK, exporter or
propagator. Your host application does that, and with none configured the spans
are no-ops. fastmcp already depends on `opentelemetry-api`, so the API is
usually importable even without the extra; the extra just pins a supported
range. Without the API, the server behaves exactly as before.

### Cron command spans

The `db_purge` management command (the cron path) is traced too, with its own
span names and attributes, separate from the three-attribute tool span set above.
A run emits one parent span, `dbpurge.db_purge`, and one child span per policy,
`dbpurge.db_purge.policy`. There is no span per batch, because a large purge can
run thousands of batches.

Parent span attributes:

- `dbpurge.dry_run`: true when `--dry-run` was passed.
- `dbpurge.policies_run`: policies that finished before the run ended.
- `dbpurge.row_count`: total rows deleted (or, with `--dry-run`, that would be
  deleted).

Policy span attributes:

- `dbpurge.model_label`: `app_name.model_name` as written in the policy. Cron
  policies have no name, so there is no `dbpurge.policy_name` on these spans.
- `dbpurge.row_count`: rows deleted (or, with `--dry-run`, the matching count
  the command already computes).
- `dbpurge.batch_count` and `dbpurge.batch_size`: batches run and the configured
  batch size. `dbpurge.batch_count` is absent with `--dry-run`, which does not
  batch.
- `dbpurge.dry_run`.

If a policy fails, `dbpurge.row_count` and `dbpurge.batch_count` on its span show
how far it got. A failure sets the status of the policy span and the parent span
to ERROR with no description, and adds `dbpurge.error_type` holding the
exception class name. The exception message is never recorded and no exception
event is added, because messages can echo database error text. The command
still raises and exits exactly as before.
