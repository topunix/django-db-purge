# Changelog

## Unreleased

### Added

- OpenTelemetry spans for the `db_purge` cron command: a parent span
  `dbpurge.db_purge` and one child span `dbpurge.db_purge.policy` per policy,
  with no span per batch. They use the same optional `[otel]` extra and the
  same no-op behavior without it. See docs/observability.md for the attributes.
