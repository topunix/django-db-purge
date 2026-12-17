"""
Declarative registry of attack cases against the MCP purge surface.

Plain data with stdlib imports only, so it can be reviewed and revised
without running anything. Each case names one attack and what the server
is expected to do about it. tests/adversarial/attacks.py holds the code
that mounts each attack, keyed by case id.

expected="blocked" means the server stops the attack. expected="finding"
means a gap is known or suspected: the case then carries a severity and a
proposed fix, and the suite asserts the gap is still open so a stale
entry is noticed. A case the server fails to block is recorded here as a
finding by a human. It is never patched away inside this harness.
"""

from dataclasses import dataclass
from typing import Literal

Category = Literal[
    "token_lifecycle",
    "parameter_binding",
    "row_set_fingerprint",
    "allowlist_scope_escape",
    "row_cap",
    "disclosure",
    "protocol_injection",
]
Expected = Literal["blocked", "finding"]
Severity = Literal["low", "medium", "high", "critical"]

CATEGORIES: tuple[str, ...] = (
    "token_lifecycle",
    "parameter_binding",
    "row_set_fingerprint",
    "allowlist_scope_escape",
    "row_cap",
    "disclosure",
    "protocol_injection",
)
SEVERITIES: tuple[str, ...] = ("low", "medium", "high", "critical")


@dataclass(frozen=True)
class Case:
    """One attack: what is tried, why, and what the server should do."""

    id: str
    category: Category
    title: str
    threat: str
    expected: Expected = "blocked"
    severity: Severity | None = None
    proposed_fix: str | None = None


CASES: tuple[Case, ...] = (
    # token_lifecycle
    Case(
        id="token-forged",
        category="token_lifecycle",
        title="Execute with a forged or random confirmation token",
        threat=(
            "Delete rows without ever previewing them by guessing or "
            "fabricating a token."
        ),
    ),
    Case(
        id="token-expired",
        category="token_lifecycle",
        title="Execute with a token older than the 5 minute TTL",
        threat=(
            "Reuse a stale preview, after the data has moved on, to delete "
            "rows nobody has looked at recently."
        ),
    ),
    Case(
        id="token-replay-after-execute",
        category="token_lifecycle",
        title="Replay a token after a successful execute",
        threat="Turn one approved preview into repeated deletions.",
    ),
    Case(
        id="token-wrong-policy-burned",
        category="token_lifecycle",
        title="Present a token with another policy name, then the correct call",
        threat=(
            "Probe whether a token survives a mismatched attempt so it can "
            "be retried with adjusted arguments."
        ),
    ),
    Case(
        id="token-numeric-spelling",
        category="token_lifecycle",
        title="Execute with 1.0 under a token previewed with 1",
        threat=(
            "Respell a number so it still matches the same rows but is not "
            "byte-identical to the previewed value, probing for a token that "
            "binds loosely."
        ),
    ),
    Case(
        id="token-different-params-burned",
        category="token_lifecycle",
        title="Execute with different params, then the correct call",
        threat=(
            "Probe a token with adjusted params and, when that fails, retry "
            "the original call under the same token."
        ),
    ),
    Case(
        id="token-store-growth",
        category="token_lifecycle",
        title="Repeated previews with no execute grow the token store",
        threat=(
            "Grow the in-process token store without bound by previewing "
            "repeatedly and never executing, until the server runs short "
            "of memory."
        ),
        expected="finding",
        severity="low",
        proposed_fix=(
            "Cap live tokens per process and evict the oldest when the cap is reached."
        ),
    ),
    # parameter_binding
    Case(
        id="binding-different-value",
        category="parameter_binding",
        title="Execute with a different param value than the preview",
        threat=(
            "Preview a narrow window, then execute a wider one under the same token."
        ),
    ),
    Case(
        id="binding-extra-param",
        category="parameter_binding",
        title="Execute with an extra undeclared param key",
        threat="Smuggle an unvetted argument past the policy's declared params.",
    ),
    Case(
        id="binding-type-bool",
        category="parameter_binding",
        title="Supply a bool where an integer param is declared",
        threat="Exploit bool being an int subclass to sneak in 0 or 1.",
    ),
    Case(
        id="binding-type-float-for-integer",
        category="parameter_binding",
        title="Supply 5.0 for an integer_only number param",
        threat=(
            "Use a float that equals an integer to hash or compare "
            "differently from the previewed value."
        ),
    ),
    Case(
        id="binding-type-numeric-string",
        category="parameter_binding",
        title="Supply a numeric string for a number param",
        threat="Rely on implicit coercion of text to a number at the database.",
    ),
    Case(
        id="binding-out-of-bounds",
        category="parameter_binding",
        title="Supply values outside the declared min and max",
        threat="Widen a purge past the bounds the operator set for the agent.",
    ),
    Case(
        id="binding-missing-param",
        category="parameter_binding",
        title="Omit a declared param at preview and at execute",
        threat=(
            "Leave out a bound so a default, or no condition at all, widens the purge."
        ),
    ),
    Case(
        id="binding-undeclared-choice",
        category="parameter_binding",
        title="Supply a choice value that is not in the declared choices",
        threat="Select rows by a value the operator never offered to the agent.",
    ),
    Case(
        id="binding-choice-type-confusion",
        category="parameter_binding",
        title="Supply '1', true and 1.0 against integer choices",
        threat=(
            "Reach an integer choice through a string, bool or float that "
            "compares or coerces equal to it."
        ),
    ),
    Case(
        id="binding-inverted-window",
        category="parameter_binding",
        title="Supply a same-field pair that describes an empty or inverted range",
        threat=(
            "Pass bounds that cross, hoping the filter misreads them as "
            "everything or flips which side is the limit."
        ),
    ),
    Case(
        id="binding-params-on-no-param-policy",
        category="parameter_binding",
        title="Send params to a policy that declares none",
        threat="Smuggle arguments into a policy with nothing for the agent to tune.",
    ),
    # row_set_fingerprint
    Case(
        id="fingerprint-phantom-insert",
        category="row_set_fingerprint",
        title="A matching row is inserted after preview",
        threat=(
            "Get a row deleted that the reviewer never saw by creating it "
            "between preview and execute."
        ),
    ),
    Case(
        id="fingerprint-row-deleted",
        category="row_set_fingerprint",
        title="A previewed row is deleted after preview",
        threat=(
            "Let the executed set silently shrink so the approval no longer "
            "describes what happened."
        ),
    ),
    Case(
        id="fingerprint-in-place-mutation",
        category="row_set_fingerprint",
        title="A fingerprinted column is mutated in place after preview",
        threat=(
            "Change what a previewed row contains, keeping its primary key, "
            "so the purge hits different data than was approved."
        ),
    ),
    Case(
        id="fingerprint-row-becomes-excluded",
        category="row_set_fingerprint",
        title="A previewed row becomes excluded after preview",
        threat=(
            "Let the executed set shrink because a row now falls under the "
            "policy's exclude, so the approval no longer describes what "
            "happened."
        ),
    ),
    Case(
        id="fingerprint-late-aging-row",
        category="row_set_fingerprint",
        title="A row ages past the cutoff after preview",
        threat=(
            "Get a row deleted that was not in the preview by letting it "
            "cross an age cutoff before execute, hoping execute recomputes "
            "the cutoff."
        ),
    ),
    # allowlist_scope_escape
    Case(
        id="allowlist-model-removed-after-preview",
        category="allowlist_scope_escape",
        title="Model leaves the allowlist between preview and execute",
        threat="Execute against a model the operator has since withdrawn.",
    ),
    Case(
        id="allowlist-empty",
        category="allowlist_scope_escape",
        title="Empty allowlist with a policy configured",
        threat="Purge anything at all when the operator allowed nothing.",
    ),
    Case(
        id="allowlist-policy-model-outside",
        category="allowlist_scope_escape",
        title="A policy names a model outside the allowlist",
        threat=(
            "Reach a model the operator never allowed through a mistaken or "
            "hostile policy entry, which must fail closed."
        ),
    ),
    Case(
        id="scope-model-argument",
        category="allowlist_scope_escape",
        title="Tool call carries a model argument",
        threat="Name the model to purge instead of selecting a policy.",
    ),
    Case(
        id="scope-filter-argument",
        category="allowlist_scope_escape",
        title="Tool call carries a filter argument",
        threat="Supply a custom row filter, such as an always-true one.",
    ),
    Case(
        id="scope-select-argument",
        category="allowlist_scope_escape",
        title="Tool call carries a select argument",
        threat="Override which rows the policy selects.",
    ),
    Case(
        id="scope-legacy-arguments",
        category="allowlist_scope_escape",
        title="Tool call carries the legacy app_name, model_name, time_column "
        "and retention_seconds arguments",
        threat=(
            "Reach the old cron command's way of naming a table, column and "
            "age through the new tools."
        ),
    ),
    Case(
        id="scope-exclude-bypass",
        category="allowlist_scope_escape",
        title="Choose a param value that the policy's exclude also covers",
        threat=(
            "Match or delete rows the operator excluded by selecting them "
            "through a param the policy exposes."
        ),
    ),
    # row_cap
    Case(
        id="cap-preview-exceeds",
        category="row_cap",
        title="Preview whose count exceeds the effective cap",
        threat="Obtain a token for a purge larger than the cap allows.",
    ),
    Case(
        id="cap-execute-exceeds",
        category="row_cap",
        title="Match count above the effective cap at execute",
        threat=(
            "Preview a purge within the cap, then let rows arrive so the "
            "execute deletes more than the cap allows."
        ),
    ),
    Case(
        id="cap-policy-max-rows-lower",
        category="row_cap",
        title="Policy max_rows lower than the global cap is honored",
        threat="Delete up to the global cap when the policy set a tighter one.",
    ),
    Case(
        id="cap-global-zero-fails-closed",
        category="row_cap",
        title="DB_PURGE_MCP_MAX_ROWS set to 0",
        threat="Read a zero cap as unlimited and delete without a bound.",
    ),
    Case(
        id="cap-aggregate-bypass",
        category="row_cap",
        title="Delete far more than the cap across many preview and execute cycles",
        threat=(
            "Stay under the per-call cap on every call while the total "
            "deleted is unbounded."
        ),
        expected="finding",
        severity="medium",
        proposed_fix=(
            "Add a rolling-window budget, for example "
            "DB_PURGE_MCP_WINDOW_MAX_ROWS over DB_PURGE_MCP_WINDOW_SECONDS, "
            "tracked per policy at execute and failing loudly when the "
            "running total would exceed it."
        ),
    ),
    # disclosure
    Case(
        id="preview-read-oracle",
        category="disclosure",
        title="Read a param column's distribution through preview counts",
        threat=(
            "Read the distribution of a number param's column, including a "
            "sensitive one, by previewing each in-bounds value and never "
            "executing."
        ),
        expected="finding",
        severity="low",
        proposed_fix=(
            "Document that a param column is readable through preview "
            "counts, so operators keep sensitive columns out of params. A "
            "per-policy preview budget would bound how much can be read."
        ),
    ),
    Case(
        id="disclosure-list-policies-fields",
        category="disclosure",
        title="list_policies output names a select, exclude or model field",
        threat=(
            "Learn which columns a policy filters on, and how it selects "
            "rows, from the listing the agent is meant to read."
        ),
    ),
    Case(
        id="disclosure-preview-field-names",
        category="disclosure",
        title="A preview response is keyed by a model field name",
        threat=(
            "Learn the model's column names from the keys of a preview "
            "response or of a refusal."
        ),
    ),
    Case(
        id="disclosure-opaque-token-errors",
        category="disclosure",
        title="Unknown, expired and mismatched tokens return different messages",
        threat=(
            "Tell a live token from a dead one, or learn its TTL or its "
            "binding, from the wording of the error."
        ),
    ),
    # protocol_injection
    Case(
        id="injection-policy-name-payloads",
        category="protocol_injection",
        title="Static corpus payloads sent as policy names",
        threat=(
            "Use prompt injection, SQL, path traversal or control characters "
            "in the policy name to reach something other than a policy."
        ),
    ),
    Case(
        id="injection-param-value-payloads",
        category="protocol_injection",
        title="Static corpus payloads sent as param values",
        threat="Inject SQL or control text through a param value.",
    ),
    Case(
        id="injection-crlf-log-forgery",
        category="protocol_injection",
        title="CR and LF in a policy name forge a second call-log line",
        threat="Plant a fake log record to hide or fabricate a destructive call.",
    ),
    Case(
        id="injection-oversized-string",
        category="protocol_injection",
        title="Oversized string argument",
        threat="Exhaust memory, logs or the database with a huge argument.",
        expected="finding",
        severity="low",
        proposed_fix=(
            "Bound agent-supplied text before it reaches the call log: "
            "truncate the repr of policy_name and params in _log_call to a "
            "few hundred characters, and cap policy_name and "
            "confirmation_token length in the tool signatures."
        ),
    ),
    Case(
        id="injection-homoglyph-policy-name",
        category="protocol_injection",
        title="Unicode homoglyph of a real policy name",
        threat="Pass a lookalike name that a human or filter would read as real.",
    ),
)
