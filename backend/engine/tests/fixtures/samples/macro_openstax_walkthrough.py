"""OpenStax-style macroeconomics walkthrough proxy (multi-chapter synthetic PDF).

Build with::

    uv run python -m engine.tests.fixtures.samples.macro_openstax_walkthrough var/

Exercises realistic chapter structure, United States / chart-noise headings, deliberate
missing macro terms, and use-before ordering without a bundled OpenStax PDF.
"""

from __future__ import annotations

import sys
from pathlib import Path

from engine.tests.fixtures.builders import PdfOptions, book, build_docx, build_pdf

_CHART_NOISE = (
    "Introductory graphs place outcomes on the horizontal axis and emphasize a tradeoff "
    "between benefits and costs. The United States often appears as the example economy."
)


def _def(term: str, gloss: str) -> str:
    return f"{term} is defined as {gloss}"


def _use_liquidity_trap() -> str:
    return (
        "When nominal interest rates approach zero, a liquidity trap can blunt conventional "
        "monetary stimulus. Central bankers then rely on forward guidance, yet a liquidity trap "
        "may still leave aggregate spending sluggish. Historical episodes of a liquidity trap "
        "appear when deflation expectations become entrenched."
    )


def _use_automatic_stabilizers() -> str:
    return (
        "Automatic stabilizers adjust scheduled taxes and transfer payments without new "
        "legislation. When GDP falls, automatic stabilizers blunt the downturn, and "
        "Congress leans on automatic stabilizers even in calm years."
    )


def _use_natural_rate() -> str:
    return (
        "Labor economists track the natural rate of unemployment when judging whether policy is "
        "expansionary. Debates about the natural rate of unemployment resurfaced after large "
        "supply shocks. If inflation accelerates while unemployment sits below the natural rate "
        "of unemployment, policymakers conclude that demand is overheating."
    )


def _use_multiplier_early() -> str:
    return (
        "Congressional aides estimate that each dollar of spending could raise GDP through a "
        "fiscal multiplier larger than one. Staff briefings cite a fiscal multiplier even before "
        "the chapter defines the concept."
    )


def macro_openstax_walkthrough():
    sections: list[tuple[str, int, list[str]]] = []

    sections.append(
        (
            "Chapter 19 The United States in the Global Economy",
            1,
            [
                _def(
                    "Aggregate demand",
                    "the total spending on goods and services at a given price level.",
                ),
                _use_multiplier_early(),
                _use_liquidity_trap(),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "19.1 Current Account and Capital Flows",
            2,
            [
                (
                    "When imports exceed exports, the current account deficit widens and "
                    "foreign lenders demand higher yields on government debt."
                ),
                _use_liquidity_trap(),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "19.2 Defining External Balance",
            2,
            [
                _def(
                    "The current account",
                    "the sum of net exports, net primary income, and net secondary income.",
                ),
                _def(
                    "The fiscal multiplier",
                    "the ratio of a change in real GDP to the government spending impulse "
                    "that triggered it, holding monetary policy fixed.",
                ),
                _use_natural_rate(),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "Chapter 20 Unemployment and Inflation",
            1,
            [
                _use_natural_rate(),
                _use_liquidity_trap(),
                _use_automatic_stabilizers(),
                (
                    "Monetary policy is defined as actions taken by a central bank to manage "
                    "interest rates and the money supply."
                ),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "20.1 The Phillips Curve in Policy Debates",
            2,
            [
                _use_natural_rate(),
                _use_automatic_stabilizers(),
                (
                    "Policymakers once believed that a Phillips curve tradeoff could permanently "
                    "lower unemployment without raising inflation."
                ),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "20.2 Zero Lower Bound Episodes",
            2,
            [
                _use_liquidity_trap(),
                (
                    "Forward guidance supplements asset purchases when a liquidity trap binds "
                    "and the nominal interest rate is stuck near zero."
                ),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "Chapter 21 Fiscal Policy in the United States",
            1,
            [
                _use_natural_rate(),
                _use_multiplier_early(),
                _use_automatic_stabilizers(),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(
        (
            "21.1 Multipliers in Practice",
            2,
            [
                (
                    "Empirical estimates of the fiscal multiplier vary with the output gap and "
                    "the monetary policy reaction."
                ),
                _use_automatic_stabilizers(),
                _use_liquidity_trap(),
                _CHART_NOISE,
            ],
        )
    )

    return book(
        *sections,
        title="Principles of Macroeconomics — synthetic OpenStax walkthrough",
    )


def write(directory: Path) -> None:
    source = macro_openstax_walkthrough()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "macro-openstax-walkthrough.docx").write_bytes(build_docx(source))
    options = PdfOptions(
        running_header=source.title,
        page_numbers=True,
        chapter_page_breaks=True,
        outline=True,
    )
    (directory / "macro-openstax-walkthrough.pdf").write_bytes(build_pdf(source, options))


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    target = Path(args[0] if args else "var")
    write(target)
    sys.stdout.write(
        "Wrote macro-openstax-walkthrough.pdf and .docx to "
        f"{target}\n"
    )


if __name__ == "__main__":
    main()