#!/usr/bin/env python3
"""Download OpenStax Principles of Macroeconomics 3e (WEB PDF) into backend samples.

The book is CC BY 4.0 (see the PDF preface and https://openstax.org/details/books/
principles-macroeconomics-3e). Redistribution in a git repo is allowed with proper
attribution; this script does not modify the PDF.

Usage (from repository root):

    python scripts/fetch_openstax_macro_pdf.py
    python scripts/fetch_openstax_macro_pdf.py --output backend/var/samples/custom-name.pdf

Requires network access to openstax.org and assets.openstax.org.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

OPENSTAX_BOOK_CMS_URL = (
    "https://openstax.org/apps/cms/api/v2/pages/details/?books/principles-macroeconomics-3e"
)
OPENSTAX_BOOK_PAGE = "https://openstax.org/details/books/principles-macroeconomics-3e"
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[1]
    / "backend"
    / "var"
    / "samples"
    / "openstax-principles-of-macroeconomics-3e.pdf"
)
MIN_BYTES = 5_000_000
USER_AGENT = "textbook-checker/1.0 (OpenStax sample fetch; +https://github.com/ammark47/textbook_checker)"


def _fetch_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8"))


def _resolve_pdf_url() -> str:
    payload = _fetch_json(OPENSTAX_BOOK_CMS_URL)
    pdf_url = payload.get("pdf_url") or payload.get("high_resolution_pdf_url")
    if not pdf_url:
        raise RuntimeError("OpenStax CMS response did not include pdf_url.")
    return str(pdf_url)


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/pdf,*/*",
            "Referer": OPENSTAX_BOOK_PAGE,
        },
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        data = response.read()
    if len(data) < MIN_BYTES:
        raise RuntimeError(f"Downloaded file is only {len(data)} bytes; expected a full textbook PDF.")
    if not data.startswith(b"%PDF"):
        raise RuntimeError("Downloaded content is not a PDF (missing %PDF header).")
    destination.write_bytes(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Destination path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--skip-if-present",
        action="store_true",
        help="Exit 0 without downloading when the output file already exists.",
    )
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()

    if args.skip_if_present and output.is_file() and output.stat().st_size >= MIN_BYTES:
        print(f"Already present: {output} ({output.stat().st_size} bytes)")
        return 0

    try:
        pdf_url = _resolve_pdf_url()
        print(f"Fetching {pdf_url}")
        _download(pdf_url, output)
    except (urllib.error.URLError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {output} ({output.stat().st_size} bytes)")
    print("License: Creative Commons Attribution 4.0 (CC BY 4.0) — OpenStax / Rice University.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())