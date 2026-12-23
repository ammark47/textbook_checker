import json
from pathlib import Path

import pytest

from engine.analysis.walkthrough import WalkthroughError, build_view, render_walkthrough
from engine.cli import EXIT_OK, EXIT_USAGE, main

REPORT = {
    "engine_version": "1.1.0",
    "document": {
        "title": "Vectors <draft>",
        "pages": 2,
        "words": 40,
        "sections": 1,
    },
    "book_burden": 12.5,
    "sections": [
        {
            "section": {"heading": "Chapter 1 Vectors"},
            "score": 12.5,
            "share": 1.0,
            "rank": 1,
        }
    ],
    "concepts": [
        {"explanation_status": "DEFINED"},
        {"explanation_status": "UNEXPLAINED"},
    ],
    "findings": [
        {
            "rule": "MISSING_EXPLANATION",
            "severity": "HIGH",
            "evidence_score": 0.8,
            "title": "“scalar” is never explained",
            "description": "“scalar” is used and no explanation was found.",
            "section": {"heading": "Chapter 1 Vectors"},
            "concept": "scalar",
            "evidence": [
                {
                    "description": "First use of “scalar”.",
                    "snippet": "A scalar has magnitude </script><script>alert(1)</script>",
                }
            ],
        },
        {
            "rule": "MISSING_EXPLANATION",
            "severity": "MEDIUM",
            "evidence_score": 0.6,
            "title": "“origin” is never explained",
            "description": "“origin” is used and no explanation was found.",
            "section": {"heading": "Chapter 1 Vectors"},
            "concept": "origin",
            "evidence": [],
        },
    ],
}


def test_view_counts_rules_and_keeps_finding_order() -> None:
    view = build_view(REPORT)

    assert view["title"] == "Vectors <draft>"
    assert view["finding_count"] == 2
    assert view["rules"] == [
        {
            "id": "MISSING_EXPLANATION",
            "label": "Missing explanation",
            "meaning": view["rules"][0]["meaning"],
            "count": 2,
        }
    ]
    assert [item["title"] for item in view["findings"]["MISSING_EXPLANATION"]] == [
        "“scalar” is never explained",
        "“origin” is never explained",
    ]
    assert view["status"][0]["label"] == "Unexplained"


def test_html_escapes_report_text_and_embeds_safe_json() -> None:
    html = render_walkthrough(REPORT)

    assert "Vectors &lt;draft&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert "\\u003c/script>" in html
    assert "Chapter 1 Vectors" in html
    assert "walkthrough-data" in html


def test_invalid_report_is_rejected() -> None:
    with pytest.raises(WalkthroughError, match="missing findings"):
        build_view({"document": {}, "sections": [], "concepts": [], "book_burden": 0})


def test_walkthrough_command_writes_html_from_json(tmp_path: Path) -> None:
    source = tmp_path / "report.json"
    output = tmp_path / "out" / "report.html"
    source.write_text(json.dumps(REPORT), encoding="utf-8")

    assert main(["walkthrough", str(source), "--output", str(output)]) == EXIT_OK

    html = output.read_text(encoding="utf-8")
    assert "Missing explanation" in html
    assert "scalar" in html


def test_walkthrough_command_rejects_unrelated_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "notes.json"
    source.write_text('{"hello": "world"}', encoding="utf-8")

    assert main(["walkthrough", str(source)]) == EXIT_USAGE
    assert "missing document" in capsys.readouterr().err


def test_walkthrough_rejects_scoring_flags_for_json(tmp_path: Path) -> None:
    source = tmp_path / "report.json"
    source.write_text(json.dumps(REPORT), encoding="utf-8")

    assert main(["walkthrough", str(source), "--scoring", "baseline"]) == EXIT_USAGE
