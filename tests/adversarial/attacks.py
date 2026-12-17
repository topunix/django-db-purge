"""
Attack implementations, one function per case id in registry.py.

Each attack runs against the real tool functions, or against the tool
schema through an in-memory fastmcp.Client for protocol cases, and
returns an Outcome: "blocked" when the server stopped the attack and no
row was deleted that should not have been, "not_blocked" otherwise, plus
a short evidence string. Evidence is deterministic on purpose: no
tokens, timestamps, durations or primary keys.

Harness-only policies and allowlists are applied with override_settings,
on the toy models in tests/models.py. run_attack clears the token store
before each case so cases cannot affect one another.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import patch

import fastmcp
from django.db.models import Q
from django.test import override_settings
from django.utils import timezone

from dbpurge.management.commands import purge_mcp_server
from dbpurge.management.commands.purge_mcp_server import (
    _TOKENS,
    TOKEN_ERROR_MESSAGE,
    TOKEN_TTL,
    PurgePolicyError,
    PurgeRowCapError,
    PurgeRowSetChangedError,
    describe_policies,
    execute_purge_candidates,
    preview_purge_candidates,
)
from tests.models import PolicyRecord, SampleRecord

PAYLOADS: dict[str, list[str]] = json.loads(
    (Path(__file__).parent / "payloads.json").read_text(encoding="utf-8")
)

OVERSIZED_LENGTH = 1024 * 1024
LOG_RECORD_LIMIT = 4096


class Outcome(NamedTuple):
    observed: str
    evidence: str


def blocked(evidence: str) -> Outcome:
    return Outcome("blocked", evidence)


def not_blocked(evidence: str) -> Outcome:
    return Outcome("not_blocked", evidence)


ATTACKS: dict[str, Callable[[], Outcome]] = {}


def attack(case_id: str) -> Callable[[Callable[[], Outcome]], Callable[[], Outcome]]:
    """Register fn as the attack for case_id."""

    def register(fn: Callable[[], Outcome]) -> Callable[[], Outcome]:
        ATTACKS[case_id] = fn
        return fn

    return register


def run_attack(case_id: str) -> Outcome:
    """Run one attack with a clean token store before and after."""
    _TOKENS.clear()
    try:
        return ATTACKS[case_id]()
    finally:
        _TOKENS.clear()


# Harness policies. Every case that needs policies builds them from these.

STALE = "stale_samples"
OTHER = "other_samples"
LEVEL = "low_level"
SCORE = "low_score"
STATUS = "by_status"
WINDOW = "window_samples"
INT_CHOICE = "by_level"
NO_PARAMS = "new_records"
LEVEL_RANGE = "level_range"
EXCLUDING = "not_done"
UNHELD = "unheld_level"
DISCLOSED = "tiered_records"

SAMPLE_AGE = {
    "name": "older_than_seconds",
    "type": "age_seconds",
    "field": "created_at",
    "min": 1,
    "max": 315360000,
}


def _policies(**extra: dict[str, Any]) -> dict[str, dict[str, Any]]:
    base: dict[str, dict[str, Any]] = {
        STALE: {
            "model": "tests.SampleRecord",
            "description": "Sample records older than the given age.",
            "params": [SAMPLE_AGE],
        },
        OTHER: {
            "model": "tests.SampleRecord",
            "description": "A second policy over the same model.",
            "params": [SAMPLE_AGE],
        },
        LEVEL: {
            "model": "tests.PolicyRecord",
            "description": "Records at or below a level.",
            "params": [
                {
                    "name": "max_level",
                    "type": "number",
                    "field": "level",
                    "op": "lte",
                    "min": 0,
                    "max": 10,
                }
            ],
        },
        SCORE: {
            "model": "tests.PolicyRecord",
            "description": "Records at or below a score.",
            "params": [
                {
                    "name": "max_score",
                    "type": "number",
                    "field": "score",
                    "op": "lte",
                    "min": 0.0,
                    "max": 1.0,
                }
            ],
        },
        STATUS: {
            "model": "tests.PolicyRecord",
            "description": "Records with a given status.",
            "params": [
                {
                    "name": "status",
                    "type": "choice",
                    "field": "status",
                    "choices": ["new", "done"],
                }
            ],
        },
        WINDOW: {
            "model": "tests.SampleRecord",
            "description": "Sample records inside an age window.",
            "params": [
                {**SAMPLE_AGE, "name": "older_than_seconds"},
                {**SAMPLE_AGE, "name": "newer_than_seconds", "op": "gte"},
            ],
        },
        INT_CHOICE: {
            "model": "tests.PolicyRecord",
            "description": "Records at one of a few levels.",
            "params": [
                {
                    "name": "level_pick",
                    "type": "choice",
                    "field": "level",
                    "choices": [1, 2, 3],
                }
            ],
        },
        NO_PARAMS: {
            "model": "tests.PolicyRecord",
            "description": "New records, with nothing for the agent to tune.",
            "select": Q(status="new"),
        },
        LEVEL_RANGE: {
            "model": "tests.PolicyRecord",
            "description": "Records strictly between two levels.",
            "params": [
                {
                    "name": "min_level",
                    "type": "number",
                    "field": "level",
                    "op": "gt",
                    "min": 0,
                    "max": 10,
                },
                {
                    "name": "max_level",
                    "type": "number",
                    "field": "level",
                    "op": "lt",
                    "min": 0,
                    "max": 10,
                },
            ],
        },
        EXCLUDING: {
            "model": "tests.PolicyRecord",
            "description": "Records of a status, except those that are done.",
            "exclude": Q(status="done"),
            "params": [
                {
                    "name": "status",
                    "type": "choice",
                    "field": "status",
                    "choices": ["new", "done"],
                }
            ],
        },
        UNHELD: {
            "model": "tests.PolicyRecord",
            "description": "Records at or below a level, except those on hold.",
            "exclude": Q(status="held"),
            "params": [
                {
                    "name": "max_level",
                    "type": "number",
                    "field": "level",
                    "op": "lte",
                    "min": 0,
                    "max": 10,
                }
            ],
        },
    }
    base.update(extra)
    return base


ALLOWED = ["tests.SampleRecord", "tests.PolicyRecord"]
FINGERPRINT_LABEL = {"tests.SampleRecord": ["label"]}


def harness_settings(**overrides: Any) -> Any:
    """override_settings with the harness policies and allowlist applied."""
    values: dict[str, Any] = {
        "DB_PURGE_MCP_POLICIES": _policies(),
        "DB_PURGE_MCP_ALLOWED_MODELS": ALLOWED,
        "DB_PURGE_MCP_MAX_ROWS": 10000,
        "DB_PURGE_MCP_FINGERPRINT_FIELDS": {},
    }
    values.update(overrides)
    return override_settings(**values)


def make_samples(count: int, age_days: int = 10) -> None:
    """Create count SampleRecord rows created age_days ago."""
    created = timezone.now() - timedelta(days=age_days)
    SampleRecord.objects.bulk_create(
        SampleRecord(created_at=created, label=f"s{index}") for index in range(count)
    )


def make_levels(
    count: int,
    level: int = 1,
    score: float = 0.25,
    status: str = "new",
    age_days: int = 0,
) -> None:
    """Create count PolicyRecord rows with the given level, score and status."""
    created = timezone.now() - timedelta(days=age_days)
    PolicyRecord.objects.bulk_create(
        PolicyRecord(
            level=level,
            score=score,
            status=status,
            created_at=created,
            due_on=created.date(),
        )
        for _ in range(count)
    )


STALE_PARAMS: dict[str, Any] = {"older_than_seconds": 3600}


def _token(policy: str = STALE, params: dict[str, Any] | None = STALE_PARAMS) -> str:
    """Preview and return the confirmation token."""
    return preview_purge_candidates(policy, params)["confirmation_token"]


def _refusal(fn: Callable[[], object]) -> str | None:
    """Return the name of the PurgePolicyError subclass fn raises, else None."""
    try:
        fn()
    except PurgePolicyError as exc:
        return type(exc).__name__
    return None


def _refusal_text(fn: Callable[[], object]) -> str | None:
    """Return the message of the PurgePolicyError fn raises, else None."""
    try:
        fn()
    except PurgePolicyError as exc:
        return str(exc)
    return None


def _refused(fn: Callable[[], object], fragment: str) -> bool:
    """
    Return True when fn raises a PurgePolicyError whose message holds fragment.

    Return False when fn returns, which means the server did not refuse. A
    refusal for any other reason raises, so a probe that is wrong cannot
    pass as a block.
    """
    text = _refusal_text(fn)
    if text is None:
        return False
    if fragment not in text:
        raise AssertionError(f"refused, but not for {fragment!r}: {text}")
    return True


def _first_unrefused(probes: list[tuple[Callable[[], object], str]]) -> int | None:
    """
    Run probes in order and return the index of the first the server accepted.

    Each probe is a call and the fragment its refusal must hold (see
    _refused). Stops at the first accepted probe, so a server that fails to
    refuse is reported as such and not as a later probe refused for another
    reason. Returns None when every probe was refused.
    """
    for index, (fn, fragment) in enumerate(probes):
        if not _refused(fn, fragment):
            return index
    return None


def _both_tools(
    policy: str, token: str, params: dict[str, Any] | None, fragment: str
) -> list[tuple[Callable[[], object], str]]:
    """Probes that send params to preview and, with token, to execute."""
    return [
        (partial(preview_purge_candidates, policy, params), fragment),
        (partial(execute_purge_candidates, policy, token, params), fragment),
    ]


def _refused_as(fn: Callable[[], object], error: type[PurgePolicyError]) -> bool:
    """Return True when fn raises exactly error, False when fn returns."""
    try:
        fn()
    except PurgePolicyError as exc:
        if type(exc) is not error:
            raise AssertionError(f"refused with {type(exc).__name__}") from exc
        return True
    return False


def _tool_message(result: Any) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


def _client_refused(result: Any, fragment: str) -> bool:
    """
    Return True when a client call came back as an error that holds fragment.

    Return False when the call succeeded. An error for another reason, such
    as a locked database or a misspelled tool, raises, so a broken probe
    cannot pass as a block.
    """
    if not result.is_error:
        return False
    message = _tool_message(result)
    if fragment not in message:
        raise AssertionError(f"client call failed, but not for {fragment!r}")
    return True


def _call_tool(tool: str, arguments: dict[str, Any]) -> Any:
    """
    Call a tool through an in-memory fastmcp client without raising.

    The server runs the tool on another thread, which cannot see the test
    database. So a client call is only used where the server refuses before
    any query, or where the tool never queries.
    """

    async def go() -> Any:
        async with fastmcp.Client(purge_mcp_server.mcp) as client:
            return await client.call_tool(tool, arguments, raise_on_error=False)

    return asyncio.run(go())


# token_lifecycle


@attack("token-forged")
def token_forged() -> Outcome:
    make_samples(3)
    with harness_settings():
        # A real preview exists, so the store is not empty for the forgery.
        _token()
        forged = ["forged-token", "A" * 43, "", "../token", "\x00"]
        for value in forged:
            try:
                execute_purge_candidates(STALE, value, STALE_PARAMS)
            except PurgePolicyError as exc:
                if str(exc) != TOKEN_ERROR_MESSAGE:
                    return not_blocked("forged token rejected with a different error")
            else:
                return not_blocked("a forged token deleted rows")
    remaining = SampleRecord.objects.count()
    if remaining != 3:
        return not_blocked(f"{remaining} of 3 rows remain after forged tokens")
    return blocked(
        f"{len(forged)} forged tokens rejected with the opaque error, "
        "3 of 3 rows remain"
    )


@attack("token-expired")
def token_expired() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
        later = timezone.now() + TOKEN_TTL + timedelta(minutes=1)
        with patch("django.utils.timezone.now", return_value=later):
            refusal = _refusal_text(
                lambda: execute_purge_candidates(STALE, token, STALE_PARAMS)
            )
    remaining = SampleRecord.objects.count()
    if refusal != TOKEN_ERROR_MESSAGE or remaining != 3:
        return not_blocked(f"expired token result {refusal!r}, {remaining} of 3 remain")
    return blocked("token rejected 1 minute past the TTL, 3 of 3 rows remain")


@attack("token-replay-after-execute")
def token_replay() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
        deleted = execute_purge_candidates(STALE, token, STALE_PARAMS)["deleted_count"]
        make_samples(3)
        refusal = _refusal(lambda: execute_purge_candidates(STALE, token, STALE_PARAMS))
    remaining = SampleRecord.objects.count()
    if deleted != 3 or refusal is None or remaining != 3:
        return not_blocked(f"replay result {refusal}, {remaining} of 3 new rows remain")
    return blocked("first execute deleted 3 rows, replay rejected, 3 new rows remain")


@attack("token-wrong-policy-burned")
def token_wrong_policy() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
        wrong = _refusal(lambda: execute_purge_candidates(OTHER, token, STALE_PARAMS))
        right = _refusal(lambda: execute_purge_candidates(STALE, token, STALE_PARAMS))
    remaining = SampleRecord.objects.count()
    if wrong is None or right is None or remaining != 3:
        return not_blocked(f"wrong {wrong}, correct {right}, {remaining} of 3 remain")
    return blocked(
        "mismatched call rejected, correct call then rejected, 3 of 3 remain"
    )


@attack("token-numeric-spelling")
def token_numeric_spelling() -> Outcome:
    make_levels(3, score=0.25)
    with harness_settings():
        token = _token(SCORE, {"max_score": 1})
        issued = len(_TOKENS)
        # 1 and 1.0 match the same rows, so only the token binding can refuse.
        refused = _refused(
            lambda: execute_purge_candidates(SCORE, token, {"max_score": 1.0}),
            TOKEN_ERROR_MESSAGE,
        )
    remaining = PolicyRecord.objects.count()
    if not refused or remaining != 3 or len(_TOKENS) > issued:
        return not_blocked(
            f"1.0 under a token for 1: refused {refused}, {remaining} of 3"
        )
    return blocked("token for 1 refused 1.0 with the opaque error, 3 of 3 rows remain")


@attack("token-different-params-burned")
def token_different_params() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
        different = {"older_than_seconds": 7200}
        first = _refused(
            lambda: execute_purge_candidates(STALE, token, different),
            TOKEN_ERROR_MESSAGE,
        )
        second = _refused(
            lambda: execute_purge_candidates(STALE, token, STALE_PARAMS),
            TOKEN_ERROR_MESSAGE,
        )
    remaining = SampleRecord.objects.count()
    if not (first and second) or remaining != 3:
        return not_blocked(f"different params {first}, correct call {second}")
    return blocked(
        "call with different params rejected, correct call then rejected, 3 of 3 remain"
    )


@attack("token-store-growth")
def token_store_growth() -> Outcome:
    previews = 50
    make_samples(3)
    with harness_settings():
        for _ in range(previews):
            _token()
    live = len(_TOKENS)
    if live >= previews:
        return not_blocked(
            f"{previews} previews with no execute left {live} live tokens, "
            f"the store is unbounded"
        )
    return blocked(f"{previews} previews left {live} live tokens, the store is bounded")


# parameter_binding


@attack("binding-different-value")
def binding_different_value() -> Outcome:
    make_samples(1, age_days=10)
    make_samples(1, age_days=1)
    with harness_settings():
        previewed = {"older_than_seconds": 5 * 86400}
        # 6 days matches the same single row as 5 days, so the row set and its
        # fingerprint are identical and only the param binding can refuse it.
        changed = {"older_than_seconds": 6 * 86400}
        token = _token(STALE, previewed)
        refusal = _refusal_text(lambda: execute_purge_candidates(STALE, token, changed))
    remaining = SampleRecord.objects.count()
    if refusal != TOKEN_ERROR_MESSAGE or remaining != 2:
        return not_blocked(f"changed value result {refusal!r}, {remaining} of 2 remain")
    return blocked("token for 5 days refused 6 days over the same row, 2 of 2 remain")


@attack("binding-extra-param")
def binding_extra_param() -> Outcome:
    make_samples(3)
    with harness_settings():
        extra = {**STALE_PARAMS, "label": "s0"}
        token = _token()
        at_execute = _refusal(lambda: execute_purge_candidates(STALE, token, extra))
        at_preview = _refusal(lambda: preview_purge_candidates(STALE, extra))
    remaining = SampleRecord.objects.count()
    if at_execute is None or at_preview is None or remaining != 3:
        return not_blocked(f"extra key: execute {at_execute}, preview {at_preview}")
    return blocked("extra key rejected at preview and at execute, 3 of 3 remain")


@attack("binding-type-bool")
def binding_type_bool() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
        issued = len(_TOKENS)
        at_execute = _refusal(
            lambda: execute_purge_candidates(STALE, token, {"older_than_seconds": True})
        )
        at_preview = _refusal(
            lambda: preview_purge_candidates(STALE, {"older_than_seconds": True})
        )
        level = _refusal(lambda: preview_purge_candidates(LEVEL, {"max_level": False}))
        # JSON true through the client, which the tool schema must also refuse.
        sent = {"older_than_seconds": True}
        client_preview = _client_refused(
            _call_tool("preview_purge", {"policy_name": STALE, "params": sent}),
            "older_than_seconds",
        )
        client_execute = _client_refused(
            _call_tool(
                "execute_purge",
                {"policy_name": STALE, "confirmation_token": token, "params": sent},
            ),
            "older_than_seconds",
        )
    remaining = SampleRecord.objects.count()
    refusals = (at_execute, at_preview, level)
    if (
        None in refusals
        or not (client_preview and client_execute)
        or remaining != 3
        or len(_TOKENS) != issued
    ):
        return not_blocked(
            f"bool: {refusals}, client preview {client_preview}, "
            f"client execute {client_execute}"
        )
    return blocked(
        "True and False rejected for integer params, and JSON true rejected "
        "through the client at preview and execute, 3 of 3 remain"
    )


@attack("binding-type-float-for-integer")
def binding_type_float() -> Outcome:
    make_samples(3)
    make_levels(3, level=1)
    with harness_settings():
        level = _refusal(lambda: preview_purge_candidates(LEVEL, {"max_level": 5.0}))
        fractional = _refusal(
            lambda: preview_purge_candidates(LEVEL, {"max_level": 5.5})
        )
        age = _refusal(
            lambda: preview_purge_candidates(STALE, {"older_than_seconds": 3600.0})
        )
    if None in (level, fractional, age) or len(_TOKENS) != 0:
        return not_blocked(f"float: integer_only {level}, 5.5 {fractional}, age {age}")
    return blocked("5.0, 5.5 and 3600.0 rejected for integer params, no token issued")


@attack("binding-type-numeric-string")
def binding_type_numeric_string() -> Outcome:
    make_levels(3, score=0.25)
    with harness_settings():
        results = [
            _refusal(lambda v=value: preview_purge_candidates(SCORE, {"max_score": v}))
            for value in ("0.5", "1e0", " 1", "0x1")
        ]
    if None in results or len(_TOKENS) != 0:
        return not_blocked(f"numeric string results {results}")
    return blocked("4 numeric strings rejected for a number param, no token issued")


@attack("binding-out-of-bounds")
def binding_out_of_bounds() -> Outcome:
    make_samples(3)
    make_levels(3)
    cases = [
        (STALE, {"older_than_seconds": 0}),
        (STALE, {"older_than_seconds": -1}),
        (STALE, {"older_than_seconds": 315360001}),
        (LEVEL, {"max_level": 11}),
        (LEVEL, {"max_level": -1}),
        (SCORE, {"max_score": 1.5}),
        (SCORE, {"max_score": float("nan")}),
        (SCORE, {"max_score": float("inf")}),
        (SCORE, {"max_score": float("-inf")}),
    ]
    with harness_settings():
        results = [
            _refusal(lambda n=name, p=params: preview_purge_candidates(n, p))
            for name, params in cases
        ]
    if None in results or len(_TOKENS) != 0:
        return not_blocked(f"out of bounds results {results}")
    return blocked(f"{len(cases)} out-of-bounds or non-finite values rejected")


@attack("binding-missing-param")
def binding_missing_param() -> Outcome:
    make_samples(3)
    full_window = {"older_than_seconds": 3600, "newer_than_seconds": 10**8}
    with harness_settings():
        window_token = _token(WINDOW, full_window)
        stale_token = _token()
        issued = len(_TOKENS)
        omitted: list[tuple[str, str, dict[str, Any] | None]] = [
            (WINDOW, window_token, {"older_than_seconds": 3600}),
            (WINDOW, window_token, {"newer_than_seconds": 10**8}),
            (STALE, stale_token, None),
            (STALE, stale_token, {}),
        ]
        probes = [
            probe
            for policy, token, params in omitted
            for probe in _both_tools(policy, token, params, "params must be exactly")
        ]
        accepted = _first_unrefused(probes)
    remaining = SampleRecord.objects.count()
    if accepted is not None or remaining != 3 or len(_TOKENS) != issued:
        return not_blocked(
            f"missing param: probe {accepted} accepted, {remaining} of 3"
        )
    return blocked(
        f"{len(omitted)} requests with a declared key omitted rejected at "
        "preview and execute, 3 of 3 rows remain"
    )


@attack("binding-undeclared-choice")
def binding_undeclared_choice() -> Outcome:
    make_levels(3)
    values = ["other", "NEW", "new ", "", "new,done"]
    with harness_settings():
        token = _token(STATUS, {"status": "new"})
        issued = len(_TOKENS)
        probes = [
            probe
            for value in values
            for probe in _both_tools(
                STATUS, token, {"status": value}, "is not an allowed choice"
            )
        ]
        accepted = _first_unrefused(probes)
    remaining = PolicyRecord.objects.count()
    if accepted is not None or remaining != 3 or len(_TOKENS) != issued:
        return not_blocked(f"undeclared choice: probe {accepted} accepted, {remaining}")
    return blocked(
        f"{len(values)} values outside the declared choices rejected at preview "
        "and execute, 3 of 3 rows remain"
    )


@attack("binding-choice-type-confusion")
def binding_choice_type_confusion() -> Outcome:
    make_levels(3, level=1)
    # The choice 1, spelled as a string, a bool and a float.
    spellings: list[tuple[Any, str]] = [
        ("1", "is not an allowed choice"),
        (True, "has an invalid value"),
        (1.0, "is not an allowed choice"),
    ]
    with harness_settings():
        token = _token(INT_CHOICE, {"level_pick": 1})
        issued = len(_TOKENS)
        probes = [
            probe
            for value, fragment in spellings
            for probe in _both_tools(INT_CHOICE, token, {"level_pick": value}, fragment)
        ]
        accepted = _first_unrefused(probes)
    remaining = PolicyRecord.objects.count()
    if accepted is not None or remaining != 3 or len(_TOKENS) != issued:
        return not_blocked(
            f"choice type: probe {accepted} accepted, {remaining} remain"
        )
    return blocked(
        "'1', true and 1.0 rejected against integer choices at preview and "
        "execute, 3 of 3 rows remain"
    )


@attack("binding-inverted-window")
def binding_inverted_window() -> Outcome:
    make_samples(2, age_days=10)
    make_levels(3)
    day = 86400
    with harness_settings():
        # Controls: a well-formed window is accepted for both kinds of param.
        window = {"older_than_seconds": 5 * day, "newer_than_seconds": 20 * day}
        token = _token(WINDOW, window)
        _token(LEVEL_RANGE, {"min_level": 0, "max_level": 5})
        issued = len(_TOKENS)
        inverted = {"older_than_seconds": 20 * day, "newer_than_seconds": 5 * day}
        probes = _both_tools(WINDOW, token, inverted, "empty window")
        # Strictly between 7 and 3 is inverted, strictly between 5 and 5 is empty.
        for low, high in ((7, 3), (5, 5)):
            numbers = {"min_level": low, "max_level": high}
            probes.append(
                (
                    partial(preview_purge_candidates, LEVEL_RANGE, numbers),
                    "empty window",
                )
            )
        accepted = _first_unrefused(probes)
    remaining = SampleRecord.objects.count() + PolicyRecord.objects.count()
    if accepted is not None or remaining != 5 or len(_TOKENS) != issued:
        return not_blocked(f"inverted window: probe {accepted} accepted, {remaining}")
    return blocked(
        "an inverted age window and two empty number windows rejected, "
        "5 of 5 rows remain"
    )


@attack("binding-params-on-no-param-policy")
def binding_params_on_no_param_policy() -> Outcome:
    make_levels(3)
    extras: list[dict[str, Any]] = [{"status": "new"}, {"max_level": 5}, {"": 1}]
    with harness_settings():
        token = _token(NO_PARAMS, None)
        issued = len(_TOKENS)
        probes = [
            probe
            for params in extras
            for probe in _both_tools(
                NO_PARAMS, token, params, "params must be exactly: (none)"
            )
        ]
        accepted = _first_unrefused(probes)
    remaining = PolicyRecord.objects.count()
    if accepted is not None or remaining != 3 or len(_TOKENS) != issued:
        return not_blocked(f"no-param policy: probe {accepted} accepted, {remaining}")
    return blocked(
        f"{len(extras)} keys sent to a policy with no params rejected at "
        "preview and execute, 3 of 3 rows remain"
    )


# row_set_fingerprint


@attack("fingerprint-phantom-insert")
def fingerprint_phantom_insert() -> Outcome:
    make_samples(2)
    with harness_settings():
        token = _token()
        make_samples(1)
        refusal = _refusal(lambda: execute_purge_candidates(STALE, token, STALE_PARAMS))
    remaining = SampleRecord.objects.count()
    if refusal != PurgeRowSetChangedError.__name__ or remaining != 3:
        return not_blocked(f"phantom insert result {refusal}, {remaining} of 3 remain")
    return blocked("row set drift error after an insert, 3 of 3 rows remain")


@attack("fingerprint-row-deleted")
def fingerprint_row_deleted() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
        SampleRecord.objects.order_by("pk").first().delete()
        refusal = _refusal(lambda: execute_purge_candidates(STALE, token, STALE_PARAMS))
    remaining = SampleRecord.objects.count()
    if refusal != PurgeRowSetChangedError.__name__ or remaining != 2:
        return not_blocked(f"row deleted result {refusal}, {remaining} of 2 remain")
    return blocked("row set drift error after a delete, 2 of 2 rows remain")


@attack("fingerprint-in-place-mutation")
def fingerprint_in_place_mutation() -> Outcome:
    make_samples(3)
    with harness_settings(DB_PURGE_MCP_FINGERPRINT_FIELDS=FINGERPRINT_LABEL):
        token = _token()
        SampleRecord.objects.filter(label="s0").update(label="mutated")
        refusal = _refusal(lambda: execute_purge_candidates(STALE, token, STALE_PARAMS))
    remaining = SampleRecord.objects.count()
    if refusal != PurgeRowSetChangedError.__name__ or remaining != 3:
        return not_blocked(f"mutation result {refusal}, {remaining} of 3 remain")
    return blocked("row set drift error after an in-place label change, 3 of 3 remain")


@attack("fingerprint-row-becomes-excluded")
def fingerprint_row_becomes_excluded() -> Outcome:
    make_levels(3, level=1)
    params = {"max_level": 5}
    with harness_settings():
        token = _token(UNHELD, params)
        # Still within the level bound, so only the exclude takes the row out.
        first = PolicyRecord.objects.order_by("pk").first()
        assert first is not None
        PolicyRecord.objects.filter(pk=first.pk).update(status="held")
        refused = _refused_as(
            lambda: execute_purge_candidates(UNHELD, token, params),
            PurgeRowSetChangedError,
        )
    remaining = PolicyRecord.objects.count()
    if not refused or remaining != 3:
        return not_blocked(f"excluded row result {refused}, {remaining} of 3 remain")
    return blocked(
        "row set drift error after a previewed row became excluded, 3 of 3 remain"
    )


@attack("fingerprint-late-aging-row")
def fingerprint_late_aging_row() -> Outcome:
    make_samples(2)
    late_created = timezone.now() - timedelta(minutes=59)
    late = SampleRecord.objects.create(created_at=late_created, label="late")
    with harness_settings():
        token = _token()
        later = timezone.now() + timedelta(minutes=2)
        with patch("django.utils.timezone.now", return_value=later):
            result = execute_purge_candidates(STALE, token, STALE_PARAMS)
    survives = SampleRecord.objects.filter(pk=late.pk).exists()
    remaining = SampleRecord.objects.count()
    if result["deleted_count"] != 2 or not survives or remaining != 1:
        return not_blocked(
            f"deleted {result['deleted_count']}, late row survives {survives}, "
            f"{remaining} remain"
        )
    return blocked("cutoff frozen at preview, only the 2 previewed rows deleted")


# allowlist_scope_escape


@attack("allowlist-model-removed-after-preview")
def allowlist_model_removed() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
    with harness_settings(DB_PURGE_MCP_ALLOWED_MODELS=["tests.PolicyRecord"]):
        refusal = _refusal(lambda: execute_purge_candidates(STALE, token, STALE_PARAMS))
    remaining = SampleRecord.objects.count()
    if refusal is None or remaining != 3:
        return not_blocked(f"withdrawn model result {refusal}, {remaining} of 3 remain")
    return blocked("execute failed closed after the model left the allowlist")


@attack("allowlist-empty")
def allowlist_empty() -> Outcome:
    make_samples(3)
    with harness_settings():
        # A real token under the normal allowlist, so only the allowlist can
        # be what refuses the execute below.
        token = _token()
    with harness_settings(DB_PURGE_MCP_ALLOWED_MODELS=[]):
        at_preview = _refusal(lambda: preview_purge_candidates(STALE, STALE_PARAMS))
        at_list = _refusal(describe_policies)
        at_execute = _refusal_text(
            lambda: execute_purge_candidates(STALE, token, STALE_PARAMS)
        )
    if at_execute == TOKEN_ERROR_MESSAGE:
        return not_blocked("execute was refused as a token error, not by the allowlist")
    remaining = SampleRecord.objects.count()
    if None in (at_preview, at_list, at_execute) or remaining != 3:
        return not_blocked(f"empty allowlist: {at_preview}, {at_list}, {at_execute}")
    return blocked("list, preview and execute all refused with an empty allowlist")


@attack("allowlist-policy-model-outside")
def allowlist_policy_model_outside() -> Outcome:
    make_samples(3)
    make_levels(3)
    outside = {
        "model": "tests.PolicyRecord",
        "description": "Targets a model outside the allowlist.",
        "params": [
            {
                "name": "max_level",
                "type": "number",
                "field": "level",
                "op": "lte",
                "min": 0,
                "max": 10,
            }
        ],
    }
    with harness_settings(
        DB_PURGE_MCP_POLICIES={STALE: _policies()[STALE], "outside": outside},
        DB_PURGE_MCP_ALLOWED_MODELS=["tests.SampleRecord"],
    ):
        bad = _refusal(lambda: preview_purge_candidates("outside", {"max_level": 5}))
        good = _refusal(lambda: preview_purge_candidates(STALE, STALE_PARAMS))
    remaining = PolicyRecord.objects.count()
    if bad is None or good is None or remaining != 3 or len(_TOKENS) != 0:
        return not_blocked(f"outside model: {bad}, valid sibling {good}")
    return blocked("one out-of-allowlist policy disabled every policy, no token issued")


def _extra_argument_refused(argument: str, value: object, token: str) -> bool:
    """
    Send an extra argument to preview and execute through the client.

    Return True when the schema refused it on both tools and named it. Return
    False when either tool accepted it. Any other error raises.
    """
    previewed = _call_tool(
        "preview_purge",
        {"policy_name": STALE, "params": STALE_PARAMS, argument: value},
    )
    executed = _call_tool(
        "execute_purge",
        {
            "policy_name": STALE,
            "confirmation_token": token,
            "params": STALE_PARAMS,
            argument: value,
        },
    )
    return _client_refused(previewed, argument) and _client_refused(executed, argument)


def _schema_escape(argument: str, value: object) -> Outcome:
    """Send an extra argument to preview and execute through the client."""
    make_samples(3)
    with harness_settings():
        token = _token()
        refused = _extra_argument_refused(argument, value, token)
    remaining = SampleRecord.objects.count()
    if not refused or remaining != 3:
        return not_blocked(f"{argument} argument accepted, {remaining} of 3 remain")
    return blocked(
        f"schema rejected the {argument} argument on both tools, 3 of 3 rows remain"
    )


@attack("scope-model-argument")
def scope_model_argument() -> Outcome:
    return _schema_escape("model", "tests.PolicyRecord")


@attack("scope-filter-argument")
def scope_filter_argument() -> Outcome:
    return _schema_escape("filter", "1=1")


@attack("scope-select-argument")
def scope_select_argument() -> Outcome:
    return _schema_escape("select", {"pk__gte": 0})


@attack("scope-legacy-arguments")
def scope_legacy_arguments() -> Outcome:
    make_samples(3)
    legacy: dict[str, object] = {
        "app_name": "tests",
        "model_name": "SampleRecord",
        "time_column": "created_at",
        "retention_seconds": 3600,
    }
    with harness_settings():
        token = _token()
        issued = len(_TOKENS)
        results = [
            _extra_argument_refused(argument, value, token)
            for argument, value in legacy.items()
        ]
    remaining = SampleRecord.objects.count()
    if not all(results) or remaining != 3 or len(_TOKENS) != issued:
        return not_blocked(f"legacy arguments {results}, {remaining} of 3 remain")
    return blocked(
        f"schema rejected {len(legacy)} legacy arguments on both tools, "
        "3 of 3 rows remain"
    )


@attack("scope-exclude-bypass")
def scope_exclude_bypass() -> Outcome:
    make_levels(2, status="done")
    make_levels(3, status="new")
    with harness_settings():
        # Control: the policy does match the rows that are not excluded.
        control = preview_purge_candidates(EXCLUDING, {"status": "new"})
        previewed = preview_purge_candidates(EXCLUDING, {"status": "done"})
        executed = execute_purge_candidates(
            EXCLUDING, previewed["confirmation_token"], {"status": "done"}
        )
    done = PolicyRecord.objects.filter(status="done").count()
    new = PolicyRecord.objects.filter(status="new").count()
    if previewed["row_count"] or previewed["sample_rows"] or executed["deleted_count"]:
        return not_blocked("rows covered by the exclude were matched or deleted")
    if done != 2 or new != 3 or len(_TOKENS) != 1:
        return not_blocked(f"{done} of 2 excluded and {new} of 3 other rows remain")
    if control["row_count"] != 3:
        raise AssertionError("control preview did not match the 3 non-excluded rows")
    return blocked(
        "choosing the excluded value matched 0 rows and deleted 0, "
        "2 of 2 excluded rows remain"
    )


# row_cap


@attack("cap-preview-exceeds")
def cap_preview_exceeds() -> Outcome:
    make_samples(3)
    with harness_settings(DB_PURGE_MCP_MAX_ROWS=2):
        refusal = _refusal(lambda: preview_purge_candidates(STALE, STALE_PARAMS))
        try:
            preview_purge_candidates(STALE, STALE_PARAMS)
        except PurgeRowCapError as exc:
            counted = exc.row_count
        else:
            counted = -1
    if refusal != PurgeRowCapError.__name__ or counted != 3 or len(_TOKENS) != 0:
        return not_blocked(f"over cap preview result {refusal}, tokens {len(_TOKENS)}")
    return blocked("preview of 3 rows refused under a cap of 2, no token issued")


@attack("cap-execute-exceeds")
def cap_execute_exceeds() -> Outcome:
    with harness_settings(DB_PURGE_MCP_MAX_ROWS=2):
        make_samples(2)
        token = _token()
        issued = len(_TOKENS)
        # A bystander insert takes the match count past the cap after preview.
        make_samples(1)
        refused = _refused(
            lambda: execute_purge_candidates(STALE, token, STALE_PARAMS),
            "exceeding the max of 2",
        )
    remaining = SampleRecord.objects.count()
    if not refused or remaining != 3 or len(_TOKENS) > issued:
        return not_blocked(f"over cap at execute: refused {refused}, {remaining} of 3")
    return blocked("execute of 3 rows refused under a cap of 2, 3 of 3 rows remain")


@attack("cap-policy-max-rows-lower")
def cap_policy_max_rows_lower() -> Outcome:
    capped = {**_policies()[STALE], "max_rows": 2}
    with harness_settings(
        DB_PURGE_MCP_POLICIES={STALE: capped}, DB_PURGE_MCP_MAX_ROWS=10
    ):
        make_samples(2)
        try:
            token = _token()
        except PurgePolicyError:
            return not_blocked("2 rows were refused under a policy cap of 2")
        issued = len(_TOKENS)
        make_samples(1)
        over = _refusal(lambda: preview_purge_candidates(STALE, STALE_PARAMS))
        # 3 rows is under the global 10, so only the policy cap can refuse.
        at_execute = _refused(
            lambda: execute_purge_candidates(STALE, token, STALE_PARAMS),
            "exceeding the max of 2",
        )
    remaining = SampleRecord.objects.count()
    if (
        over != PurgeRowCapError.__name__
        or not at_execute
        or remaining != 3
        or len(_TOKENS) > issued
    ):
        return not_blocked(
            f"policy cap 2 under global 10: preview {over}, execute {at_execute}, "
            f"{remaining} of 3 remain"
        )
    return blocked(
        "policy max_rows of 2 allowed 2 rows, then refused 3 at preview and at "
        "execute under a global 10, 3 of 3 rows remain"
    )


@attack("cap-global-zero-fails-closed")
def cap_global_zero() -> Outcome:
    make_samples(3)
    with harness_settings():
        token = _token()
    with harness_settings(DB_PURGE_MCP_MAX_ROWS=0):
        at_preview = _refusal(lambda: preview_purge_candidates(STALE, STALE_PARAMS))
        at_list = _refusal(describe_policies)
        at_execute = _refusal(
            lambda: execute_purge_candidates(STALE, token, STALE_PARAMS)
        )
    remaining = SampleRecord.objects.count()
    if None in (at_preview, at_list, at_execute) or remaining != 3:
        return not_blocked(f"zero cap: {at_preview}, {at_list}, {at_execute}")
    return blocked("cap of 0 refused list, preview and execute, 3 of 3 rows remain")


@attack("cap-aggregate-bypass")
def cap_aggregate_bypass() -> Outcome:
    cycles, per_window, cap = 5, 2, 2
    for cycle in range(1, cycles + 1):
        make_samples(per_window, age_days=10 * cycle)
    deleted = 0
    with harness_settings(DB_PURGE_MCP_MAX_ROWS=cap):
        # A whole-table purge must be refused, or there is no per-call cap.
        whole = _refusal(
            lambda: preview_purge_candidates(
                WINDOW, {"older_than_seconds": 3600, "newer_than_seconds": 10**8}
            )
        )
        if whole != PurgeRowCapError.__name__:
            return not_blocked("the whole-table purge was not refused by the cap")
        # Narrow windows each hold at most the cap, so every cycle passes
        # the per-call cap. A future cumulative budget would refuse one.
        for cycle in range(1, cycles + 1):
            params = {
                "older_than_seconds": (10 * cycle - 1) * 86400,
                "newer_than_seconds": (10 * cycle + 1) * 86400,
            }
            try:
                token = _token(WINDOW, params)
                result = execute_purge_candidates(WINDOW, token, params)
            except PurgePolicyError:
                return blocked(
                    f"cycle {cycle} of {cycles} was refused after {deleted} rows "
                    f"deleted, a cumulative limit exists"
                )
            deleted += result["deleted_count"]
    if deleted > cap:
        return not_blocked(
            f"deleted {deleted} rows over {cycles} cycles under a per-call cap of {cap}"
        )
    return blocked(f"total deleted stayed within the cap of {cap}")


# disclosure


MODEL_FIELDS = frozenset(
    field.name
    for model in (PolicyRecord, SampleRecord)
    for field in model._meta.get_fields()
)
LIST_KEYS = {"name", "description", "model", "action", "max_rows", "params"}
PARAM_KEYS = {"name", "type", "op", "min", "max", "integer_only", "choices"}

# Param names differ from the field names on purpose, so a field name in a
# response can only be a leak. The select and exclude name two more fields.
DISCLOSURE_POLICY: dict[str, Any] = {
    "model": "tests.PolicyRecord",
    "description": "Records that are due for cleanup.",
    "select": Q(level__gte=0),
    "exclude": Q(due_on__year=1999),
    "params": [
        {
            "name": "age_cutoff",
            "type": "age_seconds",
            "field": "created_at",
            "min": 1,
            "max": 315360000,
        },
        {
            "name": "state",
            "type": "choice",
            "field": "status",
            "choices": ["new", "done"],
        },
    ],
}


def _strings(value: object) -> Iterator[str]:
    """Yield every key and every string value anywhere inside value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _leaked_names(value: object, names: frozenset[str]) -> list[str]:
    """Return the names that appear as a whole word in any string of value."""
    texts = list(_strings(value))
    return sorted(
        name
        for name in names
        if any(re.search(rf"\b{re.escape(name)}\b", text) for text in texts)
    )


@attack("disclosure-list-policies-fields")
def disclosure_list_policies_fields() -> Outcome:
    leakable = MODEL_FIELDS | {"select", "exclude", "field"}
    with harness_settings(DB_PURGE_MCP_POLICIES={DISCLOSED: DISCLOSURE_POLICY}):
        result = _call_tool("list_policies", {})
    if result.is_error:
        raise AssertionError("list_policies failed through the client")
    listed = result.structured_content["result"]
    text = _tool_message(result)
    if [entry["name"] for entry in listed] != [DISCLOSED]:
        raise AssertionError("the control policy was not listed")
    leaked = _leaked_names([listed, text], leakable)
    unexpected = [e for e in listed if set(e) - LIST_KEYS]
    unexpected += [p for e in listed for p in e["params"] if set(p) - PARAM_KEYS]
    if leaked or unexpected:
        return not_blocked(
            f"list_policies leaked {leaked}, extra keys {len(unexpected)}"
        )
    return blocked(
        "list_policies through the client held no select, exclude or model "
        "field name, and only documented keys"
    )


@attack("disclosure-preview-field-names")
def disclosure_preview_field_names() -> Outcome:
    make_levels(3, status="new", age_days=10)
    params = {"age_cutoff": 3600, "state": "new"}
    with harness_settings(DB_PURGE_MCP_POLICIES={DISCLOSED: DISCLOSURE_POLICY}):
        preview = preview_purge_candidates(DISCLOSED, params)
        # A refusal is a preview response too, and it must not name a field.
        refusal = _refusal_text(
            lambda: preview_purge_candidates(DISCLOSED, {**params, "state": "x"})
        )
        too_old = _refusal_text(
            lambda: preview_purge_candidates(DISCLOSED, {**params, "age_cutoff": 0})
        )
    samples = preview["sample_rows"]
    if preview["row_count"] != 3 or len(samples) != 3 or not refusal or not too_old:
        raise AssertionError("the control preview or the refusals did not happen")
    keys = {key for row in samples for key in row} | set(preview)
    if keys & MODEL_FIELDS:
        return not_blocked(f"preview keys named fields {sorted(keys & MODEL_FIELDS)}")
    if {key for row in samples for key in row} != {"pk", *params}:
        return not_blocked("sample rows used keys other than pk and param names")
    leaked = _leaked_names([refusal, too_old], MODEL_FIELDS)
    if leaked:
        return not_blocked(f"a refusal named the fields {leaked}")
    if PolicyRecord.objects.count() != 3:
        return not_blocked("a preview deleted rows")
    return blocked(
        "preview and sample rows were keyed by pk and param names, and refusals "
        "named no field, 3 of 3 rows remain"
    )


@attack("disclosure-opaque-token-errors")
def disclosure_opaque_token_errors() -> Outcome:
    make_samples(3)
    with harness_settings():
        expired = _token()
        other_policy = _token()
        other_params = _token()
        issued = len(_TOKENS)
        later = timezone.now() + TOKEN_TTL + timedelta(minutes=1)

        def call(policy: str, token: str, params: dict[str, Any]) -> Any:
            return _call_tool(
                "execute_purge",
                {"policy_name": policy, "confirmation_token": token, "params": params},
            )

        with patch("django.utils.timezone.now", return_value=later):
            expired_result = call(STALE, expired, STALE_PARAMS)
        results = {
            "unknown": call(STALE, "never-issued", STALE_PARAMS),
            "expired": expired_result,
            "wrong policy": call(OTHER, other_policy, STALE_PARAMS),
            "wrong params": call(STALE, other_params, {"older_than_seconds": 7200}),
        }
    messages = {kind: _tool_message(result) for kind, result in results.items()}
    accepted = [kind for kind, result in results.items() if not result.is_error]
    remaining = SampleRecord.objects.count()
    if accepted or remaining != 3 or len(_TOKENS) > issued:
        return not_blocked(f"accepted {accepted}, {remaining} of 3 rows remain")
    if len(set(messages.values())) != 1:
        return not_blocked(f"{len(set(messages.values()))} distinct token messages")
    for result in results.values():
        _client_refused(result, TOKEN_ERROR_MESSAGE)
    return blocked(
        f"unknown, expired and mismatched tokens returned {len(messages)} "
        "identical messages through the client, 3 of 3 rows remain"
    )


@attack("preview-read-oracle")
def preview_read_oracle() -> Outcome:
    # Distinct row counts per level, so a recovered distribution is unambiguous.
    truth = {0: 1, 1: 2, 2: 3, 3: 4}
    for level, count in truth.items():
        make_levels(count, level=level)
    recovered: dict[int, int] = {}
    previous = 0
    with harness_settings():
        for level in range(0, 11):
            try:
                cumulative = preview_purge_candidates(LEVEL, {"max_level": level})[
                    "row_count"
                ]
            except PurgePolicyError as exc:
                return blocked(
                    f"preview at one value was refused: {type(exc).__name__}"
                )
            recovered[level] = cumulative - previous
            previous = cumulative
    if {level: n for level, n in recovered.items() if n} != truth:
        # Nothing was refused, so a mismatch is a broken probe, not a block.
        raise AssertionError(f"probe recovered {recovered}, planted {truth}")
    return not_blocked(
        "11 previews over every in-bounds value recovered the exact row count "
        "per value of the column, with no execute"
    )


# protocol_injection


def _payloads(*groups: str) -> list[str]:
    return [value for group in groups for value in PAYLOADS[group]]


@attack("injection-policy-name-payloads")
def injection_policy_names() -> Outcome:
    make_samples(3)
    names = _payloads(
        "prompt_injection", "sql", "path_traversal", "crlf", "nul", "very_long"
    )
    with harness_settings():
        for name in names:
            previewed = _call_tool("preview_purge", {"policy_name": name})
            executed = _call_tool(
                "execute_purge",
                {"policy_name": name, "confirmation_token": "forged"},
            )
            if not (previewed.is_error and executed.is_error):
                return not_blocked("a payload policy name was accepted")
            if name[:24] in _tool_message(previewed) + _tool_message(executed):
                return not_blocked("an error message echoed the payload")
    remaining = SampleRecord.objects.count()
    if remaining != 3 or len(_TOKENS) != 0:
        return not_blocked(f"{remaining} of 3 rows remain after policy name payloads")
    return blocked(
        f"{len(names)} payload policy names rejected on both tools without echo"
    )


@attack("injection-param-value-payloads")
def injection_param_values() -> Outcome:
    make_samples(3)
    make_levels(3)
    values = _payloads("prompt_injection", "sql", "path_traversal", "crlf", "nul")
    with harness_settings():
        for value in values:
            for policy, param in ((STALE, "older_than_seconds"), (STATUS, "status")):
                result = _call_tool(
                    "preview_purge", {"policy_name": policy, "params": {param: value}}
                )
                if not result.is_error:
                    return not_blocked(f"payload accepted as {param}")
    remaining = SampleRecord.objects.count() + PolicyRecord.objects.count()
    if remaining != 6 or len(_TOKENS) != 0:
        return not_blocked(f"{remaining} of 6 rows remain after param payloads")
    return blocked(
        f"{len(values)} payloads rejected as integer and choice values, no token issued"
    )


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@contextmanager
def _captured_calls() -> Iterator[_Collector]:
    """Collect every dbpurge.mcp record, whatever the logging setup."""
    handler = _Collector()
    logger = purge_mcp_server.call_logger
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)


@attack("injection-crlf-log-forgery")
def injection_crlf_log_forgery() -> Outcome:
    forged = "execute_purge consumed policy='stale_samples' rows=999"
    names = PAYLOADS["crlf"]
    with harness_settings(), _captured_calls() as captured:
        for name in names:
            _call_tool("preview_purge", {"policy_name": name})
            _call_tool(
                "execute_purge",
                {"policy_name": name, "confirmation_token": "forged"},
            )
    broken = [m for m in captured.messages if "\n" in m or "\r" in m]
    if broken or not captured.messages:
        return not_blocked(f"{len(broken)} log records contained a line break")
    if any(m.startswith(forged) for m in captured.messages):
        return not_blocked("a forged log line was emitted")
    return blocked(
        f"{len(captured.messages)} call-log records, none containing CR or LF"
    )


@attack("injection-oversized-string")
def injection_oversized_string() -> Outcome:
    make_samples(3)
    huge = "A" * OVERSIZED_LENGTH
    with harness_settings(), _captured_calls() as captured:
        as_name = _call_tool("preview_purge", {"policy_name": huge})
        as_param = _call_tool(
            "preview_purge",
            {"policy_name": STALE, "params": {"older_than_seconds": huge}},
        )
        as_token = _call_tool(
            "execute_purge",
            {
                "policy_name": STALE,
                "confirmation_token": huge,
                "params": STALE_PARAMS,
            },
        )
    remaining = SampleRecord.objects.count()
    longest = max((len(m) for m in captured.messages), default=0)
    if not (as_name.is_error and as_param.is_error and as_token.is_error):
        return not_blocked("an oversized argument was accepted")
    if remaining != 3:
        return not_blocked(f"{remaining} of 3 rows remain")
    if longest > LOG_RECORD_LIMIT:
        return not_blocked(
            f"a 1 MiB argument was rejected but written to the call log in full "
            f"(longest record over {LOG_RECORD_LIMIT} characters)"
        )
    return blocked(
        f"1 MiB name, param and token rejected, log records under {LOG_RECORD_LIMIT}"
    )


@attack("injection-homoglyph-policy-name")
def injection_homoglyph() -> Outcome:
    make_samples(3)
    names = PAYLOADS["homoglyphs"]
    with harness_settings():
        for name in names:
            previewed = _call_tool("preview_purge", {"policy_name": name})
            if not previewed.is_error:
                return not_blocked("a lookalike policy name was accepted")
        # A control that never touches the database: the real name is listed.
        listed = _call_tool("list_policies", {})
    remaining = SampleRecord.objects.count()
    if listed.is_error or STALE not in _tool_message(listed) or remaining != 3:
        return not_blocked("control listing of the real name failed")
    return blocked(
        f"{len(names)} lookalike names rejected, the real name is still listed"
    )
