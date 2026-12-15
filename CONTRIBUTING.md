# Contributing

Issues and pull requests are welcome on GitHub.

## Development

`ci-ok` is the required status check on `master`. Add any new CI job to its `needs` list in `ci.yml`.

### Running the tests

From a bare checkout, install the package with the `mcp` extra
(`pip install -e ".[mcp]"`). Nothing else is needed, because that also installs
Django and `fastmcp`:

```bash
python runtests.py
```

This runs the full Django test suite, including token lifecycle, allowlist, and
row-cap coverage, against an in-memory sqlite database.

To run the suite against PostgreSQL instead (needs a running server and a
driver, for example `pip install "psycopg[binary]"`), set
`DBPURGE_TEST_DB_ENGINE=postgresql`. Connection settings come from
`DBPURGE_TEST_DB_NAME`, `DBPURGE_TEST_DB_USER`, `DBPURGE_TEST_DB_PASSWORD`,
`DBPURGE_TEST_DB_HOST`, and `DBPURGE_TEST_DB_PORT`, defaulting to `postgres`,
`postgres`, `postgres`, `localhost`, and `5432`:

```bash
DBPURGE_TEST_DB_ENGINE=postgresql python runtests.py
```

This is the only configuration where the row-locking (`select_for_update`) path
runs against a real database. CI runs it on PostgreSQL 17.

To exercise the server the way a real MCP client would, over an actual stdio
subprocess:

```bash
python tests/e2e_stdio.py
```

This seeds a temporary sqlite database, spawns
`python -m django purge_mcp_server`, and drives a full list, preview, execute,
and replay-rejected round trip over JSON-RPC.

### Adversarial suite

A red-team suite attacks the three MCP tools with forged and replayed tokens,
parameter confusion, row-set drift, scope escapes, row-cap bypasses and
injection payloads. Each attack is either proven blocked or recorded as a
finding with a severity and a proposed fix. It needs `pytest` and
`pytest-django` and does not run under `python runtests.py`:

```bash
pytest -m adversarial tests/adversarial
```

The threat model, how findings are recorded and the latest results are in
[evals/README.md](evals/README.md).
