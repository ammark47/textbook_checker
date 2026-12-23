# Analysis quality hillclimb (coordinator)

Short reference for rerunning the quality loop after engine or sample changes. This validates labelled fixtures, synthetic macro PDFs, and—when present—the full OpenStax book at `var/samples/openstax-principles-of-macroeconomics-3e.pdf` (see repository `README.md` and `scripts/fetch_openstax_macro_pdf.py`).

## Prerequisites

```bash
cd backend
# install deps once: curl -LsSf https://astral.sh/uv/install.sh | sh
```

## One-shot iteration (`engine hillclimb`)

Runs, in order:

1. `uv run pytest engine/tests`
2. `uv run python -m engine evaluate`
3. `uv run python -m engine quality-check --var-dir var --generate-benchmark --analyze-samples`

```bash
uv run python -m engine hillclimb --var-dir var
```

| Exit code | Meaning |
|-----------|---------|
| `0` | Tests, evaluate recall, and quality gates all passed |
| non-zero | Failed step (quality-check uses `4` on gate failure) |

Use `-v` on the parent CLI (`python -m engine -v hillclimb …`) to print step labels on stderr.

## Quality-check only

Regenerates macro sample PDFs every run (benchmark PDF is generated only when missing).

```bash
uv run python -m engine quality-check --var-dir var --generate-benchmark --analyze-samples
```

Artifacts:

| Path | Contents |
|------|-----------|
| `var/evaluate.json` | Fixture precision/recall |
| `var/analysis/*.analysis.json` | Full analysis reports |
| `var/diagnosis/*.diagnosis.json` | Top missing / use-before diagnose rows |
| `var/quality-check.json` | Gate pass/fail summary |

### Bundled full OpenStax macro book

Fetch once from the repo root: `python scripts/fetch_openstax_macro_pdf.py` (CC BY 4.0, Git LFS).

```bash
uv run python -m engine analyze var/samples/openstax-principles-of-macroeconomics-3e.pdf \
  --output var/analysis/openstax-principles-of-macroeconomics-3e.pdf.analysis.json
```

Included in `quality-check --analyze-samples` and `hillclimb` when the PDF exists under `var/samples/`.

Expectations: `openstax-principles-of-macroeconomics-3e.pdf.analysis` in `quality_sample_expectations.json`.

### Custom PDF or DOCX

```bash
uv run python -m engine analyze /path/to/openstax-macro-chapter.pdf \
  --output var/analysis/openstax-macro.analysis.json

uv run python -m engine diagnose var/analysis/openstax-macro.analysis.json \
  --label openstax-macro.analysis \
  --output var/diagnosis/openstax-macro.analysis.diagnosis.json
```

Human bar: review **top 30** `MISSING_EXPLANATION` and **top 15** `USE_BEFORE_EXPLANATION` in the JSON (or diagnosis top rows). Obvious non-terms (places, chart boilerplate, common words) should not dominate.

Optional gate pass with existing reports:

```bash
uv run python -m engine quality-check --var-dir var --skip-evaluate \
  --samples var/analysis/openstax-macro.analysis.json
```

(Only enforced expectations apply to labels present in `engine/resources/quality_sample_expectations.json`.)

## Expectations and gates

- **Fixture gates:** micro recall `1.0`, no tolerated `MISSING_EXPLANATION` false positives on synthetic TOML fixtures.
- **Sample gates:** per-PDF rows in `quality_sample_expectations.json` (required concepts, forbidden substrings, rank pairs, min row counts).
- **Diagnose suspects:** denylist / proper-name / heading-echo / familiar-English patterns in top-N lists.

Bundled samples analyzed by default:

- `benchmark-book.pdf` — throughput; top missing usually empty by design
- `macro-borrower-excerpt.pdf`, `macro-chart-phrases.pdf`, `macro-openstax-walkthrough.pdf`
- `samples/openstax-principles-of-macroeconomics-3e.pdf` when present (full textbook, Git LFS)

## When to change expectations

After editing sample generators under `engine/tests/fixtures/samples/`, update `engine/resources/quality_sample_expectations.json` and add or adjust a synthetic fixture under `engine/tests/fixtures/synthetic/` when behaviour is rule-level regression.

## Hillclimb outcome (Dec 2025)

Synthetic proxy walkthrough rated **10/10** for in-repo material; the **full OpenStax PDF** is gated when bundled. See Project store `internal/hillclimb-scorecard.md` for iteration history.