# Changelog

## Unreleased

### Changed

- `DB_PURGE_MCP_FINGERPRINT_FIELDS` is now validated wherever policies are
  loaded, at server startup and on every tool call. An unknown model label, an
  unknown or non-concrete field name, a bare string in place of a list, or a
  setting that is not a dict now disables every policy. Previously an unknown
  label was silently ignored and an unknown field raised a `FieldError` at
  preview.
- The `purge_mcp_server` startup `CommandError` now begins "Invalid MCP purge
  configuration: " instead of "Invalid DB_PURGE_MCP_POLICIES: ", because the
  wrapped error can name any MCP setting, not only the policies.

## 2.4.0 (2026-12-20)

### Changed

- `db_purge` now validates every retention policy before it counts or deletes
  anything, so one invalid policy stops the whole run. Previously, policies
  listed before an invalid one were purged before the run failed.
- `db_purge` now refuses a retention policy that is not a dict or whose keys
  are not exactly `app_name`, `model_name`, `time_based_column_name` and
  `data_retention_num_seconds`, with a `CommandError`. Previously a missing or
  extra key could raise a `TypeError` after validation had passed.
- `db_purge` now refuses a retention policy whose time column is not a
  `DateField` or `DateTimeField`, with a `CommandError`. Previously any column
  type was accepted and compared with the cutoff, so a text column could match
  rows that were not expired.

## 2.3.1 (2026-12-20)

### Fixed

- `db_purge` now rejects a boolean `data_retention_num_seconds` with a
  `CommandError`. Previously `True` was accepted as a one second retention
  period and would delete nearly every row.
- `db_purge` now reports a time column that is not on the model as a
  `CommandError`. Previously the unreachable check let a raw
  `FieldDoesNotExist` escape.

## 2.3.0 (2026-12-19)

### Added

- OpenTelemetry spans for the `db_purge` cron command: a parent span
  `dbpurge.db_purge` and one child span `dbpurge.db_purge.policy` per policy,
  with no span per batch. They use the same optional `[otel]` extra and the
  same no-op behavior without it. See docs/observability.md for the attributes.
