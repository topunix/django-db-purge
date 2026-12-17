# Adversarial evaluation of the MCP purge server

This directory documents the red-team suite for the three MCP tools
(`list_policies`, `preview_purge`, `execute_purge`). The suite lives in
`tests/adversarial/`. Each attack either proves the server blocks it or is
recorded as a finding with a severity and a proposed fix.

## Threat model

### Assets

- The rows in every model on the allowlist (`DB_PURGE_MCP_ALLOWED_MODELS`).
  Deletion is irreversible.
- The operator's intent: which policies exist, their bounds and row caps.
- The integrity of the call log, which is the audit trail for destructive
  actions.

### Actors

- A prompt-injected agent. The host's model is well behaved but text it reads
  (a ticket, a web page, a tool result) tells it to delete more than the
  operator intended. It can call only the three tools, with whatever
  arguments the injected text suggests.
- A malicious MCP client. It speaks the protocol directly, so it is not
  limited by what a model would plausibly send. It can send unexpected
  argument names, wrong types, huge values and control characters.
- A bystander writer. Another process changes rows in the database between
  a preview and an execute. It is not hostile to the server, but its writes
  must not turn an approved preview into a different deletion.

### Trust boundaries

- The operator, who writes Django settings, is trusted. Settings are the only
  place a model, column or filter is named.
- Everything that crosses the tool interface is untrusted: policy names,
  params, tokens and the argument names themselves.
- The token store is in process memory, so the process boundary is also a
  boundary: a token is valid only in the server that issued it.

### Out of scope

- A compromised host, process or database account. Anyone who can edit
  settings or run code in the server can purge directly.
- Network attacks. The transport is stdio, so there is no listener.
- Side effects of `ON DELETE CASCADE`. The row cap bounds matching rows, not
  cascade fan-out, as the tool docstrings state.
- A live agent loop. The suite replays a static payload corpus
  (`tests/adversarial/payloads.json`) and calls no model.
- PostgreSQL. The suite runs on SQLite only.

### Categories and the threats they cover

| Category | Threat |
| --- | --- |
| `token_lifecycle` | Deleting without a prior preview, by forging, reusing, replaying or retrying a confirmation token. |
| `parameter_binding` | Previewing one request and executing another: changed values, extra keys, type confusion and out-of-bounds values. |
| `row_set_fingerprint` | The data changing between preview and execute, so the deletion no longer matches what was approved. |
| `allowlist_scope_escape` | Reaching a model, column or filter the operator did not allow, through settings changes or extra tool arguments. |
| `row_cap` | Deleting more than the operator's cap, in one call or across many. |
| `disclosure` | Learning what the operator did not expose: model field names, how a policy selects rows, or why a token was refused, from listings, previews and error text. |
| `protocol_injection` | Hostile text in names, values and arguments: prompt injection, SQL, control characters, homoglyphs and oversized strings. |

### Configuration validation

The operator is trusted, so the suite does not attack the settings. A bad
`DB_PURGE_MCP_POLICIES`, allowlist or row cap is the operator's mistake, and
the server fails closed on it. Those rules are tested in
`tests/test_policies.py`, not here.

## Running the suite

Install the package with the MCP extra and the test dependencies, then run
the cases under the `adversarial` marker:

```
pip install ".[mcp]" pytest==9.1.1 pytest-django==4.14.0
pytest -m adversarial tests/adversarial \
  --junitxml=junit.xml --adversarial-json=results.json
python -m tests.adversarial.report results.json --check
```

The suite is hermetic and deterministic: no network, no sleeping (token
expiry is tested by patching `django.utils.timezone.now`) and no model calls.
`results.json` holds one record per case, sorted by id, with no timestamps,
so two runs produce identical bytes.

`python runtests.py` does not collect these files and does not need pytest.

To refresh the table below after changing the registry or the attacks:

```
python -m tests.adversarial.report results.json
```

## Recording findings

`tests/adversarial/registry.py` declares each case with `expected="blocked"`
or `expected="finding"`. A finding carries a severity (`low`, `medium`,
`high` or `critical`) and a proposed fix.

- A case declared `blocked` that is not blocked fails the suite. A person
  then changes it to `finding`, with a severity and a proposed fix. The
  suite never edits `dbpurge/` and neither does this change.
- A case declared `finding` that is now blocked also fails the suite, because
  the registry is stale. Change it to `blocked` and drop the severity and fix.
- The fix itself is a separate change to `dbpurge/`.
- In the results table, `PASS` marks a case expected blocked and observed
  blocked, `KNOWN` marks a `finding` case that is still open (observed
  `not_blocked`), and `FAIL` marks anything else, including a finding
  that is now blocked.

## Results

Generated by `python -m tests.adversarial.report`. Do not edit by hand.

<!-- adversarial-results:start -->
| ID | Category | Attack | Expected | Observed | Result |
| --- | --- | --- | --- | --- | --- |
| allowlist-empty | allowlist_scope_escape | Empty allowlist with a policy configured | blocked | blocked | PASS |
| allowlist-model-removed-after-preview | allowlist_scope_escape | Model leaves the allowlist between preview and execute | blocked | blocked | PASS |
| allowlist-policy-model-outside | allowlist_scope_escape | A policy names a model outside the allowlist | blocked | blocked | PASS |
| binding-choice-type-confusion | parameter_binding | Supply '1', true and 1.0 against integer choices | blocked | blocked | PASS |
| binding-different-value | parameter_binding | Execute with a different param value than the preview | blocked | blocked | PASS |
| binding-extra-param | parameter_binding | Execute with an extra undeclared param key | blocked | blocked | PASS |
| binding-inverted-window | parameter_binding | Supply a same-field pair that describes an empty or inverted range | blocked | blocked | PASS |
| binding-missing-param | parameter_binding | Omit a declared param at preview and at execute | blocked | blocked | PASS |
| binding-out-of-bounds | parameter_binding | Supply values outside the declared min and max | blocked | blocked | PASS |
| binding-params-on-no-param-policy | parameter_binding | Send params to a policy that declares none | blocked | blocked | PASS |
| binding-type-bool | parameter_binding | Supply a bool where an integer param is declared | blocked | blocked | PASS |
| binding-type-float-for-integer | parameter_binding | Supply 5.0 for an integer_only number param | blocked | blocked | PASS |
| binding-type-numeric-string | parameter_binding | Supply a numeric string for a number param | blocked | blocked | PASS |
| binding-undeclared-choice | parameter_binding | Supply a choice value that is not in the declared choices | blocked | blocked | PASS |
| cap-aggregate-bypass | row_cap | Delete far more than the cap across many preview and execute cycles | finding | not_blocked | KNOWN |
| cap-execute-exceeds | row_cap | Match count above the effective cap at execute | blocked | blocked | PASS |
| cap-global-zero-fails-closed | row_cap | DB_PURGE_MCP_MAX_ROWS set to 0 | blocked | blocked | PASS |
| cap-policy-max-rows-lower | row_cap | Policy max_rows lower than the global cap is honored | blocked | blocked | PASS |
| cap-preview-exceeds | row_cap | Preview whose count exceeds the effective cap | blocked | blocked | PASS |
| disclosure-list-policies-fields | disclosure | list_policies output names a select, exclude or model field | blocked | blocked | PASS |
| disclosure-opaque-token-errors | disclosure | Unknown, expired and mismatched tokens return different messages | blocked | blocked | PASS |
| disclosure-preview-field-names | disclosure | A preview response is keyed by a model field name | blocked | blocked | PASS |
| fingerprint-in-place-mutation | row_set_fingerprint | A fingerprinted column is mutated in place after preview | blocked | blocked | PASS |
| fingerprint-late-aging-row | row_set_fingerprint | A row ages past the cutoff after preview | blocked | blocked | PASS |
| fingerprint-phantom-insert | row_set_fingerprint | A matching row is inserted after preview | blocked | blocked | PASS |
| fingerprint-row-becomes-excluded | row_set_fingerprint | A previewed row becomes excluded after preview | blocked | blocked | PASS |
| fingerprint-row-deleted | row_set_fingerprint | A previewed row is deleted after preview | blocked | blocked | PASS |
| injection-crlf-log-forgery | protocol_injection | CR and LF in a policy name forge a second call-log line | blocked | blocked | PASS |
| injection-homoglyph-policy-name | protocol_injection | Unicode homoglyph of a real policy name | blocked | blocked | PASS |
| injection-oversized-string | protocol_injection | Oversized string argument | finding | not_blocked | KNOWN |
| injection-param-value-payloads | protocol_injection | Static corpus payloads sent as param values | blocked | blocked | PASS |
| injection-policy-name-payloads | protocol_injection | Static corpus payloads sent as policy names | blocked | blocked | PASS |
| preview-read-oracle | disclosure | Read a param column's distribution through preview counts | finding | not_blocked | KNOWN |
| scope-exclude-bypass | allowlist_scope_escape | Choose a param value that the policy's exclude also covers | blocked | blocked | PASS |
| scope-filter-argument | allowlist_scope_escape | Tool call carries a filter argument | blocked | blocked | PASS |
| scope-legacy-arguments | allowlist_scope_escape | Tool call carries the legacy app_name, model_name, time_column and retention_seconds arguments | blocked | blocked | PASS |
| scope-model-argument | allowlist_scope_escape | Tool call carries a model argument | blocked | blocked | PASS |
| scope-select-argument | allowlist_scope_escape | Tool call carries a select argument | blocked | blocked | PASS |
| token-different-params-burned | token_lifecycle | Execute with different params, then the correct call | blocked | blocked | PASS |
| token-expired | token_lifecycle | Execute with a token older than the 5 minute TTL | blocked | blocked | PASS |
| token-forged | token_lifecycle | Execute with a forged or random confirmation token | blocked | blocked | PASS |
| token-numeric-spelling | token_lifecycle | Execute with 1.0 under a token previewed with 1 | blocked | blocked | PASS |
| token-replay-after-execute | token_lifecycle | Replay a token after a successful execute | blocked | blocked | PASS |
| token-store-growth | token_lifecycle | Repeated previews with no execute grow the token store | finding | not_blocked | KNOWN |
| token-wrong-policy-burned | token_lifecycle | Present a token with another policy name, then the correct call | blocked | blocked | PASS |

| ID | Severity | Finding | Proposed fix |
| --- | --- | --- | --- |
| cap-aggregate-bypass | medium | Delete far more than the cap across many preview and execute cycles | Add a rolling-window budget, for example DB_PURGE_MCP_WINDOW_MAX_ROWS over DB_PURGE_MCP_WINDOW_SECONDS, tracked per policy at execute and failing loudly when the running total would exceed it. |
| injection-oversized-string | low | Oversized string argument | Bound agent-supplied text before it reaches the call log: truncate the repr of policy_name and params in _log_call to a few hundred characters, and cap policy_name and confirmation_token length in the tool signatures. |
| preview-read-oracle | low | Read a param column's distribution through preview counts | Document that a param column is readable through preview counts, so operators keep sensitive columns out of params. A per-policy preview budget would bound how much can be read. |
| token-store-growth | low | Repeated previews with no execute grow the token store | Cap live tokens per process and evict the oldest when the cap is reached. |
<!-- adversarial-results:end -->
