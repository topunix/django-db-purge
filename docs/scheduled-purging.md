# Scheduled purging (cron)

The `db_purge` command deletes rows older than a retention period. It selects
by age only and does not read `DB_PURGE_MCP_POLICIES`. It has no row cap
and no confirmation step: each run deletes every matching row. Use `--dry-run`
to see what a run would do first.

Add `DB_PURGE_RETENTION_POLICIES` to `settings.py`:

```python
# settings.py
DB_PURGE_RETENTION_POLICIES = [
    {
        'app_name': 'my_django_app',
        'model_name': 'MyModel',
        'time_based_column_name': 'created_at',
        'data_retention_num_seconds': 2592000,  # 30 days in seconds
    },
]
```

| Key | Meaning | Example |
| --- | --- | --- |
| `app_name` | Django app containing the model | `my_django_app` |
| `model_name` | Model to delete from | `MyModel` |
| `time_based_column_name` | Date or datetime field that gives a row's age | `created_at` |
| `data_retention_num_seconds` | Seconds a row is kept before deletion | `2592000` |

A policy takes exactly these four keys. A policy that is not a dict, or that
has a missing or extra key, is refused and the run stops before anything is
counted or deleted.

The time column must be a date or datetime field (`DateField` or
`DateTimeField`). A policy that names any other column type, such as a
`CharField`, is refused the same way.

If the setting is absent, the command falls back to a placeholder policy that
fails validation, so it cannot silently delete the wrong table.

Run it on a schedule, for example nightly at 03:00:

```cron
0 3 * * * cd /path/to/your/project && .venv/bin/python manage.py db_purge
```

## Batches, failures, and dry runs

The command deletes in batches instead of one large delete, so no lock or
snapshot is held longer than one batch.

- **Batch size.** Each batch deletes at most `DB_PURGE_BATCH_SIZE` rows
  (default 1000; see [Settings](settings.md)).
- **One transaction per batch.** Each batch commits on its own. The run is
  never wrapped in one outer transaction.
- **Fixed cutoff.** The age cutoff is computed once per policy at the start of
  the run and reused for every batch. Rows that age past it during the run wait
  for the next run.
- **Rows that stop matching are kept.** Each batch repeats the cutoff condition
  when it deletes, so a row whose time column is updated mid-run is kept.
- **Partial progress on failure.** If a batch fails, the run stops with a
  non-zero exit and a `CommandError` that reports how many rows were deleted
  before the failure. Earlier batches stay deleted, and the failed batch is
  rolled back. Later policies do not run. The next run picks up the remainder.
- **Validation first.** Every policy is validated before any row is counted or
  deleted, so an invalid policy stops the whole run and nothing is purged. This
  applies to `--dry-run` too.
- **Dry run.** `python manage.py db_purge --dry-run` runs the same validation
  as a real run (policies and batch size), reports the matching row count per
  policy, deletes nothing, and exits zero.

For measured effects of different batch sizes, see
[benchmarks/README.md](https://github.com/topunix/django-db-purge/blob/master/benchmarks/README.md).
