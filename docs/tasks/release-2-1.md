# release-2-1

## Goal
Bump the package version to 2.1.0 so the Django 5.2 floor, the Django and Python 3.14 classifiers, and the README version badges reach PyPI.

## Scope
In:
- Version bump in setup.py from 2.0.0 to 2.1.0.

Out:
- Any code, test, CI, or README change.
- Tagging, the GitHub release, and the PyPI upload. The maintainer does these through the GitHub web UI.
- Roadmap edits.

## Files touched
- setup.py

## Acceptance criteria
- setup.py declares version="2.1.0".
- `grep -rn "2\.0\.0" . --exclude-dir=.git` finds no remaining package version reference.
- The full test suite, ruff, and mypy pass.
- A wheel and sdist built from the branch are named django_db_purge-2.1.0, the wheel metadata shows Requires-Dist: Django>=5.2, and it lists the Framework :: Django :: 5.2, 6.0, 6.1 and Programming Language :: Python :: 3.14 classifiers.
- `twine check dist/*` passes.
- The wheel installs into a scratch venv and `import dbpurge` succeeds.

## Tests to add
None.

## Docs to update
None. docs/upgrading.md already has the 2.0 to 2.1 section.

## Roadmap item addressed
None. Off-roadmap release.
