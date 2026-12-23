"""Composite foreign keys preventing analysis results from referencing unrelated runs.

Each result row carries ``analysis_run_id`` and/or ``ingestion_run_id``; these constraints tie
every reference (section, text block, concept) to the same runs. See
``documents.0002_cross_run_integrity`` for the rationale.
"""

from django.db import migrations

RUN = ("analyses_analysisrun", "id, ingestion_run_id")
SECTION = ("documents_section", "id, ingestion_run_id")
BLOCK = ("documents_textblock", "id, ingestion_run_id")
CONCEPT = ("analyses_concept", "id, analysis_run_id")

CONSTRAINTS = [
    (
        "analyses_analysisrun",
        "analysisrun_ingestion_same_document_fk",
        "ingestion_run_id, document_id",
        ("documents_ingestionrun", "id, document_id"),
    ),
    ("analyses_concept", "concept_run_fk", "analysis_run_id, ingestion_run_id", RUN),
    ("analyses_concept", "concept_first_block_fk", "first_occurrence_block_id, ingestion_run_id", BLOCK),
    (
        "analyses_concept",
        "concept_explanation_block_fk",
        "first_explanation_block_id, ingestion_run_id",
        BLOCK,
    ),
    ("analyses_concept", "concept_key_section_fk", "key_section_id, ingestion_run_id", SECTION),
    ("analyses_conceptoccurrence", "occurrence_run_fk", "analysis_run_id, ingestion_run_id", RUN),
    ("analyses_conceptoccurrence", "occurrence_concept_fk", "concept_id, analysis_run_id", CONCEPT),
    ("analyses_conceptoccurrence", "occurrence_block_fk", "text_block_id, ingestion_run_id", BLOCK),
    (
        "analyses_conceptdependency",
        "dependency_prerequisite_fk",
        "prerequisite_concept_id, analysis_run_id",
        CONCEPT,
    ),
    (
        "analyses_conceptdependency",
        "dependency_dependent_fk",
        "dependent_concept_id, analysis_run_id",
        CONCEPT,
    ),
    ("analyses_sectionscore", "sectionscore_run_fk", "analysis_run_id, ingestion_run_id", RUN),
    ("analyses_sectionscore", "sectionscore_section_fk", "section_id, ingestion_run_id", SECTION),
    ("analyses_finding", "finding_run_fk", "analysis_run_id, ingestion_run_id", RUN),
    ("analyses_finding", "finding_section_fk", "primary_section_id, ingestion_run_id", SECTION),
    ("analyses_finding", "finding_block_fk", "primary_text_block_id, ingestion_run_id", BLOCK),
    ("analyses_finding", "finding_concept_fk", "concept_id, analysis_run_id", CONCEPT),
]


def _add(table: str, name: str, columns: str, reference: tuple[str, str]) -> str:
    ref_table, ref_columns = reference
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({columns}) "
        f"REFERENCES {ref_table} ({ref_columns}) DEFERRABLE INITIALLY DEFERRED;"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("analyses", "0001_initial"),
        ("documents", "0002_cross_run_integrity"),
    ]

    operations = [
        migrations.RunSQL(
            sql=_add(*constraint),
            reverse_sql=f"ALTER TABLE {constraint[0]} DROP CONSTRAINT {constraint[1]};",
        )
        for constraint in CONSTRAINTS
    ]
