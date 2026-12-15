# Scheduled purging (cron)

The `db_purge` command deletes rows older than a retention period. It selects
by age only and does not read `DB_PURGE_MCP_POLICIES`. It has no dry run, no
row cap, and no confirmation step: each run deletes every matching row.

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

If the setting is absent, the command falls back to a placeholder policy that
fails validation, so it cannot silently delete the wrong table.

Run it on a schedule, for example nightly at 03:00:

```cron
0 3 * * * cd /path/to/your/project && .venv/bin/python manage.py db_purge
```
