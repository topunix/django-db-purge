"""
Optional OpenTelemetry spans for the MCP tools and the db_purge cron command.

This module imports only the OpenTelemetry API, never the SDK, and never
configures a provider or exporter: the host application does that. When the
API is not installed, every helper here is a no-op, so callers need no
branching and behavior is unchanged.

MCP tool spans carry three attributes at most: the policy name, the outcome
and the row count. Param values, confirmation tokens, refusal reasons and
exception messages are never recorded, because they can echo agent input.

The db_purge cron spans have their own, separate attribute set (see
docs/observability.md). They follow the same rule about exceptions: only the
exception type is recorded, as dbpurge.error_type, never the message or a
recorded exception event, because messages can echo database error text.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from importlib import metadata
from types import ModuleType
from typing import Any

_trace: ModuleType | None
try:
    from opentelemetry import trace as _trace_module

    _trace = _trace_module
except ImportError:
    _trace = None

# Outcomes that mark a span as failed. Matches the call log's WARNING and
# ERROR records.
_FAILED_OUTCOMES = frozenset({"rejected", "error"})


def _package_version() -> str | None:
    try:
        return metadata.version("django-db-purge")
    except metadata.PackageNotFoundError:
        return None


def _tracer() -> Any:
    """Fetch the tracer on every call so a provider installed later is honored."""
    assert _trace is not None
    return _trace.get_tracer("dbpurge", _package_version())


@contextmanager
def tool_span(tool: str, policy_name: str | None = None) -> Iterator[None]:
    """
    Wrap one tool call in a span named dbpurge.<tool>.

    Exceptions propagate unchanged and are not recorded on the span, since
    their messages can echo agent input.
    """
    if _trace is None:
        yield
        return
    with _tracer().start_as_current_span(
        f"dbpurge.{tool}",
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        if policy_name is not None:
            span.set_attribute("dbpurge.policy_name", policy_name)
        yield


def record_outcome(outcome: str, row_count: int | None = None) -> None:
    """
    Set the outcome and row count on the current tool span.

    Called from the same place as the call log record, so the span and the
    log cannot disagree. A rejected or error outcome sets the span status to
    ERROR with no description.
    """
    if _trace is None:
        return
    span = _trace.get_current_span()
    span.set_attribute("dbpurge.outcome", outcome)
    if row_count is not None:
        span.set_attribute("dbpurge.row_count", row_count)
    if outcome in _FAILED_OUTCOMES:
        span.set_status(_trace.Status(_trace.StatusCode.ERROR))


@contextmanager
def cron_span(
    name: str, attributes: Mapping[str, str | bool | int] | None = None
) -> Iterator[None]:
    """
    Wrap part of a db_purge cron run in a span.

    On an exception the span gets status ERROR with no description and a
    dbpurge.error_type attribute holding the exception class name, and the
    exception propagates unchanged. The exception itself is never recorded as
    a span event, because its message can echo database error text.
    """
    if _trace is None:
        yield
        return
    with _tracer().start_as_current_span(
        name,
        attributes=dict(attributes or {}),
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield
        except Exception as exc:
            span.set_attribute("dbpurge.error_type", type(exc).__name__)
            span.set_status(_trace.Status(_trace.StatusCode.ERROR))
            raise


def set_span_attributes(attributes: Mapping[str, str | bool | int]) -> None:
    """Set attributes on the current span. A no-op without the API or a span."""
    if _trace is None:
        return
    _trace.get_current_span().set_attributes(dict(attributes))
