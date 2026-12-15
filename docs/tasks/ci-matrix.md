# ci-matrix

## Goal

Test every supported Python and Django pairing in CI, raise the Django floor to the
oldest supported series, and make the classifiers and README badges state exactly what
CI tests.

## Background

`install_requires` says `Django>=4.2`, but no job pins Django, so every run uses the
newest release. The classifiers list Python 3.10 to 3.13, but CI runs only 3.10 and
3.12. There are no `Framework :: Django :: X.Y` classifiers, so a Django versions badge
would be empty.

Checked on 2026-12-14 against djangoproject.com:
- Supported series: 5.2 LTS, 6.0, 6.1. 5.1 and older receive no security fixes.
- Python support: 5.2 runs on 3.10 to 3.14 (3.14 from 5.2.8). 6.0 runs on 3.12 to 3.14.
  6.1 runs on 3.12 to 3.14, plus 3.15 from 6.1.3.

## Depends on

`publish-reuses-ci` merged to `master`, so the matrix exists in one place only.

## Scope

In:
- Replace the `test` matrix in `ci.yml` with explicit Python and Django pairs.
- Pin Django per row and assert the installed series matches the row.
- Add `fail-fast: false` to the `test` job.
- Run `test-postgres` on Django 5.2 and Django 6.1.
- Raise `install_requires` to `Django>=5.2`.
- Update classifiers in `setup.py`.
- Add Python versions and Django versions badges to the README.
- Update the requirements text in the README and add an entry to `docs/upgrading.md`.

Out:
- Changing `python_requires`. It stays `>=3.10`.
- Python 3.15. See "Resolve before starting".
- Bumping `version` in `setup.py` or cutting a release. The maintainer does that.
- A `commit-email` check (separate spec).
- Any change to the `lint`, `adversarial`, or `wheel-smoke-test` jobs.
- Any change to `dbpurge/` source. If a row fails because of a real incompatibility,
  stop and report it. Do not fix source in this branch.

## Resolve before starting

- Python 3.15: Django 6.1.3 and later support it, but `fastmcp` support is unverified.
  Recommended: leave it out and add it in a later spec. The maintainer confirms.
- If `ubuntu-latest` has no prebuilt Python 3.10, pin `runs-on` for the `test` job to
  the newest runner image that has it, with a comment saying why.

## Matrix

Use `include` with explicit rows, not a cross product. Name each job so the Python
version, Django series, and extras are visible in the checks list.

Pair rows, all installed with `[mcp]`:

| Django | Python |
|---|---|
| 5.2 | 3.10, 3.11, 3.12, 3.13, 3.14 |
| 6.0 | 3.12, 3.14 |
| 6.1 | 3.12, 3.14 |

Extras rows:

| Django | Python | Extras | Test deps |
|---|---|---|---|
| 5.2 | 3.10 | none | none |
| 6.1 | 3.12 | none | none |
| 6.1 | 3.12 | `[mcp,otel]` | `opentelemetry-sdk` |

That is 12 jobs. Pin Django after installing the package, for example
`pip install "Django~=6.1.0"`.

## Files touched

- `.github/workflows/ci.yml`
- `setup.py`
- `README.md`
- `docs/upgrading.md`
- `CONTRIBUTING.md`, only if it states a Django or Python range

## Acceptance criteria

1. The `test` job in `ci.yml` has exactly the 12 rows above and `fail-fast: false`.
2. Each `test` row has a step that fails if the installed Django series differs from
   the row's series.
3. `test-postgres` runs once on Django 5.2 and once on Django 6.1, both on Python 3.12
   with `[mcp]`, and each pins and asserts its Django series the same way.
4. `setup.py` has `install_requires=["Django>=5.2"]`.
5. `setup.py` classifiers include `Framework :: Django :: 5.2`, `:: 6.0`, and `:: 6.1`,
   and `Programming Language :: Python :: 3.10` through `3.14`. No other Python or
   Django minor version is listed.
6. Every Python minor version in the classifiers appears in at least one `test` row,
   and every Django series in the classifiers appears in at least one `test` row.
7. The README has four badges on one line, in this order: PyPI version, Python
   versions (`img.shields.io/pypi/pyversions/django-db-purge`), Django versions
   (`img.shields.io/pypi/djversions/django-db-purge`), CI. The License badge follows.
   The CI badge URL carries `?branch=master`.
8. The README requirements section says Django 5.2 or newer and no longer says CI runs
   against the latest release only.
9. `docs/upgrading.md` has an entry stating that Django 4.2, 5.0, and 5.1 are no longer
   supported and that the floor is 5.2.
10. All jobs are green on the PR. `publish.yml` is unchanged in this branch.
11. No em dashes in any changed file.

## Tests to add

None in the Python suite. The matrix is the test. The series assertion step
(criteria 2 and 3) is what proves each row runs the Django it claims.

## Docs to update

- `README.md`: badges and requirements text.
- `docs/upgrading.md`: the floor change.
- PR description: note that the Django versions badge stays empty until the next PyPI
  release carries the new classifiers.

## Roadmap item addressed

None. This is not on the roadmap. If the maintainer adds it, a suitable Verify marker is:
`setup.py` contains `Framework :: Django :: 5.2` and `ci.yml` contains
`fail-fast: false`.
