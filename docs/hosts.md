# Hosts, the Inspector, and the demo database

The server runs inside Django as a management command and speaks MCP over
stdio, so it works with any MCP host. It makes no LLM API calls of its own.

## Try it

From a checkout of this repo, seed a demo database and start the server:

```bash
pip install -e ".[mcp]"
python tests/seed_demo.py
DJANGO_SETTINGS_MODULE=tests.demo_settings python -m django purge_mcp_server
```

Run directly, the server logs a startup banner to stderr and then waits
silently on stdio for an MCP client, with no prompt. To talk to it, start it
through the MCP Inspector instead, from the same checkout:

```bash
npx @modelcontextprotocol/inspector \
  -e DJANGO_SETTINGS_MODULE=tests.demo_settings \
  python -m django purge_mcp_server
```

Pass the settings module with `-e`. The Inspector does not forward variables
from your shell to the server it spawns.

## Example session

This session was captured from a real run against the demo database, calling
the tools through an in-process `fastmcp.Client`, with JSON reformatted for
width only. Each call shows its arguments, then its output.

`list_policies` takes no arguments. It returns each policy's name,
description, model, action, max_rows, and params, and never the model fields
the params filter on.

```json
[
  {
    "name": "stale_samples",
    "description": "Sample records older than the given age.",
    "model": "tests.SampleRecord",
    "action": "delete",
    "max_rows": 10000,
    "params": [
      {
        "name": "older_than_seconds",
        "type": "age_seconds",
        "op": "lte",
        "min": 1,
        "max": 315360000
      }
    ]
  },
  {
    "name": "demo_labelled_samples",
    "description": "Sample records with one of the demo labels.",
    "model": "tests.SampleRecord",
    "action": "delete",
    "max_rows": 10000,
    "params": [
      {
        "name": "label",
        "type": "choice",
        "choices": [
          "demo-1d",
          "demo-12d",
          "demo-23d"
        ]
      }
    ]
  }
]
```

`preview_purge` validates the params, counts the matching rows, and returns a
sample and a confirmation token. Nothing is deleted. Sample rows show the
current value of each param's column, keyed by the param name. The column name
itself is never returned.

Arguments:

```json
{
  "policy_name": "stale_samples",
  "params": {"older_than_seconds": 5184000}
}
```

Output:

```json
{
  "row_count": 4,
  "sample_rows": [
    {
      "pk": 27,
      "older_than_seconds": "2026-09-11T00:42:31.253411+00:00"
    },
    {
      "pk": 28,
      "older_than_seconds": "2026-08-31T00:42:31.253411+00:00"
    },
    {
      "pk": 29,
      "older_than_seconds": "2026-08-20T00:42:31.253411+00:00"
    },
    {
      "pk": 30,
      "older_than_seconds": "2026-08-09T00:42:31.253411+00:00"
    }
  ],
  "confirmation_token": "Z12aEN_Ka5gxW-wsIJ-QYqTfbGZvMIdx87ecg-ClLoQ",
  "token_expires_at": "2026-11-17T00:47:34.664656+00:00"
}
```

`execute_purge` with that token and the same params deletes the previewed
rows.

Arguments:

```json
{
  "policy_name": "stale_samples",
  "confirmation_token": "Z12aEN_Ka5gxW-wsIJ-QYqTfbGZvMIdx87ecg-ClLoQ",
  "params": {"older_than_seconds": 5184000}
}
```

Output:

```json
{
  "deleted_count": 4,
  "duration_seconds": 0.0029575670000099308
}
```

Replaying the same execute call, or previewing a value outside the policy's
bounds, is rejected.

```text
execute_purge (same arguments again): invalid or expired confirmation token
preview_purge (older_than_seconds 0): param 'older_than_seconds' is out of bounds (1 to 315360000)
```

## Running the server

Inside your project's virtualenv, with `'dbpurge'` in `INSTALLED_APPS`:

```bash
python manage.py purge_mcp_server
```

This boots Django (settings, ORM, app registry), validates
`DB_PURGE_MCP_POLICIES`, and then serves the three [tools](tools.md#tools) over stdio.

If `fastmcp` is not installed, `purge_mcp_server` exits with a `CommandError`
that points back to the install command
(`pip install "django-db-purge[mcp]"`), instead of a raw import traceback.

## Host configuration

**Claude Desktop**: add an entry to `claude_desktop_config.json`.

```json
{
  "mcpServers": {
    "django-db-purge": {
      "command": "/path/to/your/project/.venv/bin/python",
      "args": ["/path/to/your/project/manage.py", "purge_mcp_server"],
      "cwd": "/path/to/your/project"
    }
  }
}
```

Use the venv's Python directly (not a bare `python`), since `fastmcp` and your
project's dependencies need to be importable.

**Claude Code**:

```bash
claude mcp add --transport stdio django-db-purge \
  -- /path/to/your/project/.venv/bin/python \
  /path/to/your/project/manage.py purge_mcp_server
```

## Inspecting the server

To poke at the tools interactively, run the server through the MCP Inspector:

```bash
npx @modelcontextprotocol/inspector python manage.py purge_mcp_server
```

Run this from inside your project's virtualenv (activated, or with that venv's
`python` on `PATH`), so the `python` the Inspector spawns is the one with
Django and `fastmcp` installed.

A healthy `tools/list` response shows all three tools, `list_policies`,
`preview_purge`, and `execute_purge`, each with a JSON schema derived from its
type hints.
