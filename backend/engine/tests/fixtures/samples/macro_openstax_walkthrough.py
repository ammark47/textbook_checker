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

_FILLER_THEMES = (
    "open-economy accounting",
    "central-bank communications",
    "fiscal consolidation",
    "labor-market adjustment",
    "global supply chains",
)


def _macro_filler(theme: str) -> str:
    """Deterministic macro-style filler without benchmark ``… connects …`` phrasing."""
    sentences = [
        f"Section reviews return to {theme} when linking national income to the rest of the world.",
        f"Data releases tied to {theme} often move bond markets before the next policy meeting.",
        f"Students compare {theme} with material from the prior chapter in discussion sections.",
        f"Instructors use {theme} as the bridge between accounting identities and policy debates.",
        f"Policy briefs reference {theme} when output moves away from potential.",
        f"Historical case studies involving {theme} appear alongside contemporary news excerpts.",
    ]
    return " ".join(sentences)


def _glossary_section() -> tuple[str, int, list[str]]:
    return (
        "Key Terms",
        1,
        [
            "Aggregate demand: total spending on goods and services at a given price level.",
            "Current account: the sum of net exports, net primary income, and net secondary income.",
            "Fiscal multiplier: the ratio of a change in real GDP to the government spending impulse.",
            "Monetary policy: actions by a central bank to manage interest rates and the money supply.",
        ],
    )

_LEARNING_OBJECTIVE = (
    "By the end of this section you should relate national accounts data to open-economy "
    "debates using the vocabulary introduced above."
)


def _def(term: str, gloss: str) -> str:
    return f"{term} is defined as {gloss}"


def _use_liquidity_trap() -> str:
    return (
        "When nominal interest rates approach zero, a liquidity trap can blunt conventional "
        "monetary stimulus. Central bankers then rely on forward guidance, yet a liquidity trap "
        "may still leave spending sluggish. Historical episodes of a liquidity trap "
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
        "of unemployment, Congress concludes that demand is overheating."
    )


def _use_multiplier_early() -> str:
    return (
        "Congressional aides estimate that each dollar of spending could raise GDP through a "
        "fiscal multiplier larger than one. Staff briefings cite a fiscal multiplier even before "
        "the chapter defines the concept."
    )


def _use_quantitative_easing_early() -> str:
    return (
        "Markets priced in quantitative easing long before the central bank published a "
        "purchase schedule. Portfolio managers hedged as if quantitative easing would cap "
        "long-term yields within weeks."
    )


def _use_primary_deficit() -> str:
    return (
        "The primary deficit excludes interest payments on legacy debt, yet Congress still "
        "debates the size of the primary deficit when drafting annual budgets. Forecasters "
        "revise the primary deficit whenever growth surprises arrive."
    )


def _use_sovereign_risk() -> str:
    return (
        "Rating agencies weigh sovereign risk when external imbalances widen. Sovereign risk "
        "can spike even when the current account deficit narrows slowly."
    )


def _body_block(extra_theme: str | None = None) -> list[str]:
    theme = extra_theme or _FILLER_THEMES[0]
    return [
        _LEARNING_OBJECTIVE,
        _macro_filler(theme),
        _use_liquidity_trap(),
        _use_automatic_stabilizers(),
        _use_primary_deficit(),
        _use_sovereign_risk(),
        _macro_filler(theme),
        _CHART_NOISE,
    ]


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
                _use_quantitative_easing_early(),
                *_body_block(),
            ],
        )
    )
    for number, suffix in (
        (1, "Current Account and Capital Flows"),
        (2, "Exchange Rates in Practice"),
    ):
        sections.append(
            (
                f"19.{number} {suffix}",
                2,
                [
                    (
                        "When imports exceed exports, the current account deficit widens and "
                        "foreign lenders demand higher yields on government debt."
                    ),
                    *_body_block(),
                ],
            )
        )
    sections.append(
        (
            "19.3 Defining External Balance",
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
                *_body_block(),
            ],
        )
    )

    sections.append(
        (
            "Chapter 20 Unemployment and Inflation",
            1,
            [
                _use_natural_rate(),
                *_body_block(),
                _def(
                    "Monetary policy",
                    "actions taken by a central bank to manage interest rates and the money supply.",
                ),
            ],
        )
    )
    for number, suffix in (
        (1, "The Phillips Curve in Policy Debates"),
        (2, "Zero Lower Bound Episodes"),
        (3, "Measuring Labor Market Slack"),
    ):
        sections.append((f"20.{number} {suffix}", 2, [*_body_block(), _use_natural_rate()]))

    sections.append(
        (
            "Chapter 21 Fiscal Policy in the United States",
            1,
            [
                _use_automatic_stabilizers(),
                _use_primary_deficit(),
                *_body_block(),
            ],
        )
    )
    sections.append(
        (
            "21.1 Multipliers in Practice",
            2,
            [
                (
                    "Empirical estimates of the fiscal multiplier vary with slack and the "
                    "monetary policy reaction."
                ),
                *_body_block(),
            ],
        )
    )
    sections.append(
        (
            "21.2 Cyclical Balances and Built-In Rules",
            2,
            [_use_automatic_stabilizers(), _use_primary_deficit(), *_body_block()],
        )
    )

    sections.append(
        (
            "Chapter 22 Money, Banking, and Financial Markets",
            1,
            [
                _use_quantitative_easing_early(),
                _use_sovereign_risk(),
                *_body_block(),
            ],
        )
    )
    sections.append(
        (
            "22.1 Asset Purchases Before the Press Conference",
            2,
            [_use_quantitative_easing_early(), *_body_block()],
        )
    )
    sections.append(
        (
            "22.2 Conventional Rate Cuts and the Zero Lower Bound",
            2,
            [
                (
                    "Once the policy rate hits the zero lower bound, officials debate which "
                    "unconventional tools remain — the text delays a formal definition of "
                    "large-scale asset purchases until a later edition."
                ),
                *_body_block(),
            ],
        )
    )
    sections.append(
        (
            "22.3 Balance Sheet Normalization",
            2,
            [_use_sovereign_risk(), _use_primary_deficit(), *_body_block()],
        )
    )

    sections.append(
        (
            "Chapter 23 Open Economy Macroeconomics",
            1,
            [_use_sovereign_risk(), *_body_block(), _use_natural_rate()],
        )
    )
    for number, suffix in (
        (1, "Capital Mobility"),
        (2, "Risk Spreads and Ratings"),
        (3, "Review of External Accounts"),
    ):
        sections.append((f"23.{number} {suffix}", 2, [*_body_block(), _use_sovereign_risk()]))

    sections.append(
        (
            "Chapter 24 Policy Synthesis and Review",
            1,
            [
                _use_liquidity_trap(),
                _use_automatic_stabilizers(),
                _use_primary_deficit(),
                _use_sovereign_risk(),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(("24.1 Exam-Style Checklist", 2, [*_body_block()]))
    sections.append(
        (
            "24.2 Data Appendix Notes",
            2,
            [
                _use_primary_deficit(),
                _use_sovereign_risk(),
                _def(
                    "Quantitative easing",
                    "large-scale central-bank purchases of securities when the policy rate "
                    "is at the zero lower bound.",
                ),
                _CHART_NOISE,
            ],
        )
    )
    sections.append(_glossary_section())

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
        two_columns=True,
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