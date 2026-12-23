import json
import uuid
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command

from apps.analyses.models import AnalysisRun
from apps.core.models import ProcessingStatus
from apps.documents.models import Document

pytestmark = pytest.mark.django_db


def test_analyze_document_now_then_reuses_cache(
    ingested_document: Document, capsys: pytest.CaptureFixture[str]
) -> None:
    call_command(
        "analyze_document",
        str(ingested_document.pk),
        "--config",
        '{"assumed_knowledge": ["atom"]}',
        "--now",
    )

    run = AnalysisRun.objects.get()
    assert run.status == ProcessingStatus.SUCCEEDED
    assert run.configuration["assumed_knowledge"] == ["atom"]
    assert "Analysis succeeded" in capsys.readouterr().out

    call_command(
        "analyze_document", str(ingested_document.pk), "--config", '{"assumed_knowledge": ["atom"]}'
    )
    assert f"Reusing analysis run {run.pk}" in capsys.readouterr().out
    assert AnalysisRun.objects.count() == 1


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ("{not json", "not valid JSON"),
        ("[1, 2]", "JSON object"),
        ('{"enabled_rules": ["NOPE"]}', "invalid_configuration"),
    ],
)
def test_analyze_document_rejects_bad_configuration(
    ingested_document: Document, config: str, message: str
) -> None:
    with pytest.raises(CommandError, match=message):
        call_command("analyze_document", str(ingested_document.pk), "--config", config)


def test_analyze_document_rejects_unknown_documents() -> None:
    with pytest.raises(CommandError, match="not found"):
        call_command("analyze_document", str(uuid.uuid7()))


def test_benchmark_reports_measurements_and_cleans_up(
    user: User, chemistry_docx: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "chemistry.docx"
    source.write_bytes(chemistry_docx)
    output = tmp_path / "report.json"

    call_command(
        "benchmark", str(source), "--user", user.username, "--repeat", "1", "--output", str(output)
    )

    report = json.loads(output.read_text(encoding="utf-8"))
    assert json.loads(capsys.readouterr().out) == report
    assert report["repeat"] == 1
    assert report["document"]["concepts"] > 0
    assert {"upload", "ingestion", "analysis", "read_findings", "read_graph"} <= set(
        report["seconds"]
    )
    assert all(count <= 5 for count in report["queries_per_read"].values())
    assert not Document.objects.exists()
