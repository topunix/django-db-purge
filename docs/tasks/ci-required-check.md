# ci-required-check

## Goal

Add one summary job to `ci.yml` that passes only when every other CI job passed, so
branch protection can require a single stable check name instead of matrix row names.

## Background

Branch protection on `master` required six checks by name. The `ci-matrix` work renamed
the matrix rows, the old names stopped reporting, and PR #31 could not merge until the
rule was edited by hand. Any future matrix change (for example adding Python 3.15)
would repeat this. A summary job gives the rule one name that never changes.

## Scope

In:
- Add a job with the id and name `ci-ok` to `ci.yml`.
- A comment in `ci.yml` telling contributors to add new jobs to its `needs` list.
- One line in `CONTRIBUTING.md` naming `ci-ok` as the required check.

Out:
- Any change to the existing jobs, the matrix, or `publish.yml`.
- Editing branch protection. Only the maintainer can, after merge (see below).
- A script that checks the `needs` list is complete.

## Design

- `ci-ok` has `needs: [test, test-postgres, lint, adversarial, wheel-smoke-test]`.
- It has `if: always()`. Without it, a failed dependency makes `ci-ok` skipped, and
  GitHub treats a skipped required check as passing.
- Its single step fails unless every needed job's result is `success`. A result of
  `failure`, `cancelled`, or `skipped` fails the job.
- It runs on `ubuntu-latest`, checks out nothing, and installs nothing.

## Files touched

- `.github/workflows/ci.yml`
- `CONTRIBUTING.md`

## Acceptance criteria

1. `ci.yml` has a job `ci-ok` whose `needs` lists every other job in the file.
2. `ci-ok` has `if: always()`.
3. The `ci-ok` step exits non-zero when any needed job's result is not `success`, and
   prints each needed job's result.
4. A comment above `ci-ok` says it is the only required check and that every new job
   must be added to its `needs`.
5. `publish.yml` is unchanged, and its `publish` job still has `needs: ci`.
6. `actionlint` reports no errors.
7. On the PR, a check named `ci-ok` appears and succeeds after all other jobs succeed.
8. The PR description includes evidence that `ci-ok` fails when a dependency fails.
   Acceptable evidence: a throwaway commit on the branch that breaks one job, the
   resulting red `ci-ok`, and a follow-up commit that reverts it. Do not rebase or
   force-push to hide those commits.
9. No em dashes in any changed file.

## Tests to add

None in the Python suite. Criterion 8 is the test.

## Docs to update

- `CONTRIBUTING.md`: one line saying `ci-ok` is the required check on `master`.

## Maintainer steps after merge

These are manual and are not part of the PR:

1. In the `master` branch rule, add `ci-ok` as a required status check.
2. Remove every other required status check.

## Roadmap item addressed

None. This stays off the roadmap. Do not edit `docs/roadmap.md`.
