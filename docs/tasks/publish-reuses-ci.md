# publish-reuses-ci

## Goal

Make `publish.yml` gate a release on the same jobs as `ci.yml` by calling it as a
reusable workflow, so the release gate cannot drift from CI again.

## Background

`publish.yml` carries its own copy of the test matrix and the wheel smoke test. The copy
has already drifted: it lacks the `[mcp,otel]` row, and it runs no PostgreSQL, lint, or
adversarial job. Any future matrix change (see the `ci-matrix` spec) would have to be
made twice.

## Scope

In:
- Add a `workflow_call:` trigger to `ci.yml`.
- Replace the `test` and `wheel-smoke-test` jobs in `publish.yml` with one job that
  calls `./.github/workflows/ci.yml`.
- Point the `publish` job's `needs` at that job.

Out:
- Any change to the matrix rows, Python versions, or Django versions (`ci-matrix`).
- Any change to the build or upload steps of the `publish` job.
- Any change to `pr-body-scrub.yml`.
- A manual `workflow_dispatch` dry run for publishing.

## Resolve before starting

- A reusable workflow runs all of its jobs. After this change a release is gated on
  `test`, `test-postgres`, `lint`, `adversarial`, and `wheel-smoke-test`. Recommended:
  accept this, since lint and adversarial tool versions are pinned. The maintainer
  confirms before work starts.

## Files touched

- `.github/workflows/ci.yml`
- `.github/workflows/publish.yml`

## Acceptance criteria

1. `ci.yml` lists `workflow_call` under `on:` alongside the existing `pull_request` and
   `push` triggers, which are unchanged.
2. `publish.yml` contains no `strategy:` key and no copy of the wheel smoke test steps.
3. `publish.yml` has a job that is only `uses: ./.github/workflows/ci.yml`.
4. The `publish` job's `needs` names that job and nothing else.
5. The `publish` job keeps `environment: pypi` and `permissions: id-token: write`, and
   the workflow-level `permissions` stays `contents: read`.
6. The `concurrency` block in `ci.yml` still cancels superseded runs on a PR branch. If
   it interferes when called from a release, scope it so a release run is never
   cancelled, and say so in the PR description.
7. `actionlint` reports no errors for either file.
8. The CI run on the PR for this branch is green, with the same job names as on
   `master`.

## Tests to add

None. This is workflow-only. The release path cannot be exercised without publishing, so
the PR description must state that the first real proof is the next release, and list
what was checked instead (criteria 7 and 8).

## Docs to update

None.

## Roadmap item addressed

None. This is not on the roadmap. If the maintainer adds it, a suitable Verify marker is:
`publish.yml` contains `uses: ./.github/workflows/ci.yml`.
