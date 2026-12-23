"""Composite foreign keys guaranteeing that sections and blocks stay within one ingestion run.

Django has no composite ForeignKey, so these are added with RunSQL. Each references a
UNIQUE (id, ingestion_run_id) constraint declared on the model. They are deferred so bulk
inserts may arrive in any order within a transaction.
"""

from django.db import migrations

CONSTRAINTS = [
    # (table, constraint, local columns, referenced table, referenced columns)
    (
        "documents_section",
        "section_parent_same_run_fk",
        "parent_id, ingestion_run_id",
        "documents_section",
        "id, ingestion_run_id",
    ),
    (
        "documents_textblock",
        "textblock_section_same_run_fk",
        "section_id, ingestion_run_id",
        "documents_section",
        "id, ingestion_run_id",
    ),
]


def _add(table: str, name: str, columns: str, ref_table: str, ref_columns: str) -> str:
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({columns}) "
        f"REFERENCES {ref_table} ({ref_columns}) DEFERRABLE INITIALLY DEFERRED;"
    )


class Migration(migrations.Migration):
    dependencies = [("documents", "0001_initial")]

    operations = [
        migrations.RunSQL(
            sql=_add(*constraint),
            reverse_sql=f"ALTER TABLE {constraint[0]} DROP CONSTRAINT {constraint[1]};",
        )
        for constraint in CONSTRAINTS
    ]
