"""Tests for the report's handling of malformed result files."""

import json
from pathlib import Path

import pytest

from tests.adversarial import report

pytestmark = pytest.mark.adversarial


def test_report_rejects_duplicate_result_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = {
        "id": "a-blocked",
        "category": "token_lifecycle",
        "title": "A blocked attack",
        "expected": "blocked",
        "observed": "blocked",
        "passed": True,
    }
    results = tmp_path / "results.json"
    results.write_text(json.dumps([record, record]), encoding="utf-8")
    readme = tmp_path / "README.md"
    readme.write_text(f"{report.START}\n{report.END}\n", encoding="utf-8")
    before = readme.read_text(encoding="utf-8")

    code = report.main([str(results), "--readme", str(readme)], {"a-blocked"})

    assert code == 2
    assert "a-blocked" in capsys.readouterr().err
    assert readme.read_text(encoding="utf-8") == before


def test_report_renders_an_open_finding_as_known() -> None:
    open_finding = {
        "id": "b-open",
        "category": "row_cap",
        "title": "An open gap",
        "expected": "finding",
        "observed": "not_blocked",
        "passed": True,
        "severity": "medium",
        "proposed_fix": "Add a budget.",
    }
    assert "| finding | not_blocked | KNOWN |" in report.render([open_finding])


def test_report_renders_a_crashed_case_as_fail() -> None:
    crashed = {
        "id": "c-crashed",
        "category": "row_cap",
        "title": "A crashed attack",
        "expected": "finding",
        "observed": "error",
        "passed": False,
    }
    assert "| finding | error | FAIL |" in report.render([crashed])
