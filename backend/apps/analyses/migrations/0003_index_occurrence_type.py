from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("analyses", "0002_cross_run_integrity"),
    ]

    operations = [
        migrations.AlterField(
            model_name="conceptoccurrence",
            name="occurrence_type",
            field=models.CharField(
                choices=[
                    ("MENTION", "Mention"),
                    ("DEFINITION", "Definition"),
                    ("EXPLANATION", "Substantial explanation"),
                    ("EXAMPLE", "Example"),
                    ("EXERCISE", "Exercise usage"),
                    ("CROSS_REFERENCE", "Cross-reference"),
                    ("PREVIEW", "Introductory preview"),
                    ("GLOSSARY", "Glossary entry"),
                    ("INDEX", "Index locator"),
                ],
                max_length=16,
            ),
        ),
    ]
