# textbook_checker

Backend comprehension-burden engine for textbook PDFs and DOCX files, with labelled synthetic fixtures and sample-driven quality gates.

## OpenStax Principles of Macroeconomics 3e (full book sample)

The repo can bundle the official OpenStax **Principles of Macroeconomics 3e** WEB PDF for end-to-end quality checks (not only the synthetic macro walkthrough proxies).

- **License:** [Creative Commons Attribution 4.0 (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/). OpenStax allows redistribution with attribution; see the book preface and [OpenStax book page](https://openstax.org/details/books/principles-macroeconomics-3e).
- **Path:** `backend/var/samples/openstax-principles-of-macroeconomics-3e.pdf`
- **Git LFS:** PDFs under `backend/var/samples/**/*.pdf` are tracked with Git LFS.

### Fetch the PDF

From the repository root (network required):

```bash
python scripts/fetch_openstax_macro_pdf.py
```

The script resolves the current `pdf_url` from the OpenStax CMS API and downloads the WEB PDF from `assets.openstax.org`.

### Analyze and quality-check

```bash
cd backend
uv run python -m engine analyze var/samples/openstax-principles-of-macroeconomics-3e.pdf \
  --output var/analysis/openstax-principles-of-macroeconomics-3e.pdf.analysis.json
uv run python -m engine walkthrough var/analysis/openstax-principles-of-macroeconomics-3e.pdf.analysis.json
uv run python -m engine quality-check --var-dir var --generate-benchmark --analyze-samples
```

When the full OpenStax PDF is present under `var/samples/`, `quality-check --analyze-samples` and `engine hillclimb` include it automatically alongside the synthetic macro samples.

See `backend/docs/quality-hillclimb-loop.md` for the coordinator loop.

## Development

```bash
cd backend
uv sync --locked
uv run pytest engine/tests -q
```