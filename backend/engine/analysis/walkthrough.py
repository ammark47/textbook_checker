"""Self-contained HTML walkthrough of an analysis report.

The page is a local file: no server, no network, and no extra packages. Dynamic text is
escaped, and the interactive finding list is rendered with ``textContent``.
"""

from __future__ import annotations

import json
from collections import Counter
from html import escape
from pathlib import Path
from typing import Any

_TOP_SECTIONS = 12
_RULE_ORDER = (
    "MISSING_EXPLANATION",
    "USE_BEFORE_EXPLANATION",
    "UNRESOLVED_BACK_REFERENCE",
    "HIGH_CONCEPT_DENSITY",
    "BROKEN_SECTION_REFERENCE",
)
_RULE_LABELS = {
    "MISSING_EXPLANATION": "Missing explanation",
    "USE_BEFORE_EXPLANATION": "Used before explanation",
    "UNRESOLVED_BACK_REFERENCE": "Unresolved back-reference",
    "HIGH_CONCEPT_DENSITY": "High concept density",
    "BROKEN_SECTION_REFERENCE": "Broken section reference",
}
_RULE_MEANINGS = {
    "MISSING_EXPLANATION": (
        "A diagnostic concept is used, and no definition, explaining passage, or glossary "
        "entry was found."
    ),
    "USE_BEFORE_EXPLANATION": (
        "A diagnostic concept appears before the first place treated as its explanation."
    ),
    "UNRESOLVED_BACK_REFERENCE": (
        "The text asks the reader to recall a concept that was not explained earlier."
    ),
    "HIGH_CONCEPT_DENSITY": (
        "A section introduces far more new diagnostic concepts per 1,000 words than the "
        "median section."
    ),
    "BROKEN_SECTION_REFERENCE": (
        "The text points at a chapter, section, or appendix that was not found."
    ),
}
_STATUS_ORDER = ("UNEXPLAINED", "GLOSSARY_ONLY", "DEFINED", "EXPLAINED", "ASSUMED")
_STATUS_LABELS = {
    "UNEXPLAINED": "Unexplained",
    "GLOSSARY_ONLY": "Glossary only",
    "DEFINED": "Defined",
    "EXPLAINED": "Explained",
    "ASSUMED": "Assumed knowledge",
}


class WalkthroughError(ValueError):
    """The input is not an analysis report the walkthrough can render."""


def load_report(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise WalkthroughError(f"{path} is not valid JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise WalkthroughError(f"{path} is not an analysis report.")
    return payload


def build_view(report: dict[str, Any]) -> dict[str, Any]:
    document = _mapping(report.get("document"), "document")
    findings = _list(report.get("findings"), "findings")
    sections = _list(report.get("sections"), "sections")
    concepts = _list(report.get("concepts"), "concepts")
    rules = Counter(_text(item.get("rule"), "finding.rule") for item in findings)
    status = Counter(
        _text(item.get("explanation_status"), "concept.explanation_status") for item in concepts
    )
    rule_ids = [rule for rule in _RULE_ORDER if rules[rule]]
    rule_ids.extend(sorted(rule for rule in rules if rule not in _RULE_ORDER))
    grouped: dict[str, list[dict[str, Any]]] = {rule: [] for rule in rule_ids}
    for finding in sorted(findings, key=_finding_sort):
        grouped[_text(finding.get("rule"), "finding.rule")].append(_finding_view(finding))
    return {
        "title": _optional_text(document.get("title")) or "Untitled document",
        "engine_version": _optional_text(report.get("engine_version")) or "unknown",
        "pages": document.get("pages"),
        "words": _number(document.get("words"), "document.words"),
        "section_count": _number(document.get("sections"), "document.sections"),
        "concept_count": len(concepts),
        "finding_count": len(findings),
        "book_burden": _number(report.get("book_burden"), "book_burden"),
        "rules": [
            {
                "id": rule,
                "label": _RULE_LABELS.get(rule, rule.replace("_", " ").title()),
                "meaning": _RULE_MEANINGS.get(rule, "Findings recorded by this rule."),
                "count": rules[rule],
            }
            for rule in rule_ids
        ],
        "status": [
            {
                "id": name,
                "label": _STATUS_LABELS.get(name, name.replace("_", " ").title()),
                "count": status[name],
            }
            for name in (*_STATUS_ORDER, *sorted(set(status) - set(_STATUS_ORDER)))
            if status[name]
        ],
        "top_sections": _top_sections(sections),
        "findings": grouped,
    }


def render_walkthrough(report: dict[str, Any]) -> str:
    view = build_view(report)
    payload = json.dumps(view, ensure_ascii=False).replace("<", "\\u003c")
    title = escape(view["title"])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} walkthrough</title>
  <style>{_CSS}</style>
</head>
<body>
  <main>
    <header>
      <p class="kicker">Diagnosis walkthrough</p>
      <h1>{title}</h1>
      <p class="lede">Engine {escape(view["engine_version"])}. Read the totals, then the
      burden ranking, then step through findings one rule at a time.</p>
    </header>
    {_stats(view)}
    {_rules(view)}
    {_status(view)}
    {_sections(view)}
    <section id="walk" aria-labelledby="walk-heading">
      <h2 id="walk-heading">Walk through the findings</h2>
      <p>Pick a rule, then move one finding at a time. Evidence score runs from 0 to 1 and
      ranks how strongly the rule matched.</p>
      <div id="rule-tabs" class="tabs" role="tablist" aria-label="Finding rules"></div>
      <p id="rule-meaning" class="muted"></p>
      <div class="controls">
        <button type="button" id="previous">Previous</button>
        <button type="button" id="next">Next</button>
        <p id="position" class="muted"></p>
      </div>
      <article id="finding" aria-live="polite"></article>
      <noscript>{_noscript_findings(view)}</noscript>
    </section>
  </main>
  <script type="application/json" id="walkthrough-data">{payload}</script>
  <script>{_JS}</script>
</body>
</html>
"""


def write_walkthrough(report: dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_walkthrough(report), encoding="utf-8")


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WalkthroughError(f"Analysis report is missing {label}.")
    return value


def _list(value: object, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise WalkthroughError(f"Analysis report is missing {label}.")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise WalkthroughError(f"Analysis report has an invalid {label}.")
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WalkthroughError("Analysis report has a non-text field where text was expected.")
    return value


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise WalkthroughError(f"Analysis report has an invalid {label}.")
    return float(value)


def _finding_sort(finding: dict[str, Any]) -> tuple[float, str]:
    score = finding.get("evidence_score")
    title = finding.get("title")
    numeric = (
        float(score) if isinstance(score, int | float) and not isinstance(score, bool) else 0.0
    )
    return (-numeric, title if isinstance(title, str) else "")


def _finding_view(finding: dict[str, Any]) -> dict[str, Any]:
    section = finding.get("section")
    heading = None
    if isinstance(section, dict):
        heading = _optional_text(section.get("heading"))
    evidence = []
    raw_evidence = finding.get("evidence")
    if isinstance(raw_evidence, list):
        for item in raw_evidence:
            if not isinstance(item, dict):
                continue
            evidence.append(
                {
                    "description": _optional_text(item.get("description")) or "Evidence",
                    "snippet": _optional_text(item.get("snippet")),
                }
            )
    score = finding.get("evidence_score")
    return {
        "severity": _optional_text(finding.get("severity")) or "INFO",
        "score": (
            float(score) if isinstance(score, int | float) and not isinstance(score, bool) else 0.0
        ),
        "title": _optional_text(finding.get("title")) or "Untitled finding",
        "description": _optional_text(finding.get("description")) or "",
        "concept": _optional_text(finding.get("concept")),
        "section": heading,
        "evidence": evidence,
    }


def _top_sections(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for entry in sections:
        score = entry.get("score")
        if not isinstance(score, int | float) or isinstance(score, bool) or score <= 0:
            continue
        section_value = entry.get("section")
        section = section_value if isinstance(section_value, dict) else {}
        share = entry.get("share")
        rank = entry.get("rank")
        ranked.append(
            {
                "rank": rank if isinstance(rank, int) else len(ranked) + 1,
                "heading": _optional_text(section.get("heading")) or "Untitled section",
                "score": float(score),
                "share": (
                    float(share)
                    if isinstance(share, int | float) and not isinstance(share, bool)
                    else 0.0
                ),
            }
        )
    ranked.sort(key=lambda item: (int(item["rank"]), -float(item["score"])))
    return ranked[:_TOP_SECTIONS]


def _stats(view: dict[str, Any]) -> str:
    pages = view["pages"]
    page_text = "—" if pages is None else f"{int(pages):,}"
    cells = (
        (page_text, "Pages"),
        (f"{int(view['words']):,}", "Words"),
        (f"{int(view['section_count']):,}", "Sections"),
        (f"{int(view['concept_count']):,}", "Concepts"),
        (f"{int(view['finding_count']):,}", "Findings"),
    )
    items = "".join(
        f"<div><strong>{escape(value)}</strong><span>{escape(label)}</span></div>"
        for value, label in cells
    )
    burden = f"{view['book_burden']:,.0f}"
    return (
        f'<section aria-labelledby="totals-heading"><h2 id="totals-heading">Book totals</h2>'
        f'<div class="stats">{items}</div>'
        f"<p>Book burden is the Agrawal 2012 sum of section burdens, {escape(burden)}. "
        f"Compare sections by share of that total.</p></section>"
    )


def _rules(view: dict[str, Any]) -> str:
    if not view["rules"]:
        return (
            '<section aria-labelledby="rules-heading"><h2 id="rules-heading">Findings by rule</h2>'
            "<p>This analysis recorded no findings.</p></section>"
        )
    peak = max(rule["count"] for rule in view["rules"])
    rows = []
    for rule in view["rules"]:
        width = 0 if peak == 0 else round(100 * rule["count"] / peak)
        rows.append(
            '<div class="bar-row">'
            f"<span>{escape(rule['label'])}</span>"
            f'<span class="track"><span class="fill" style="width:{width}%"></span></span>'
            f"<span>{rule['count']:,}</span></div>"
        )
    return (
        '<section aria-labelledby="rules-heading"><h2 id="rules-heading">Findings by rule</h2>'
        '<p class="muted">Horizontal axis: findings. '
        "Bar length is relative to the largest rule.</p>"
        f'<div class="bars">{"".join(rows)}</div></section>'
    )


def _status(view: dict[str, Any]) -> str:
    if not view["status"]:
        return ""
    total = sum(item["count"] for item in view["status"]) or 1
    rows = "".join(
        "<tr>"
        f"<td>{escape(item['label'])}</td>"
        f"<td>{item['count']:,}</td>"
        f"<td>{item['count'] / total:.1%}</td>"
        "</tr>"
        for item in view["status"]
    )
    return (
        '<section aria-labelledby="status-heading">'
        '<h2 id="status-heading">Concept explanation status</h2>'
        "<table><thead><tr><th>Status</th><th>Concepts</th><th>Share</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></section>"
    )


def _sections(view: dict[str, Any]) -> str:
    if not view["top_sections"]:
        return ""
    rows = "".join(
        "<tr>"
        f"<td>{item['rank']}</td>"
        f"<td>{escape(item['heading'])}</td>"
        f"<td>{item['share']:.3%}</td>"
        f"<td>{item['score']:,.0f}</td>"
        "</tr>"
        for item in view["top_sections"]
    )
    held = sum(item["share"] for item in view["top_sections"])
    return (
        '<section aria-labelledby="sections-heading"><h2 id="sections-heading">'
        "Highest-burden sections</h2>"
        f"<p>These {len(view['top_sections'])} sections hold {held:.1%} of book burden.</p>"
        "<table><thead><tr><th>Rank</th><th>Section</th><th>Share of book burden</th>"
        f"<th>Section burden</th></tr></thead><tbody>{rows}</tbody></table></section>"
    )


def _noscript_findings(view: dict[str, Any]) -> str:
    if not view["rules"]:
        return "<p>This analysis recorded no findings.</p>"
    blocks = []
    for rule in view["rules"]:
        items = "".join(
            f"<li>{escape(finding['title'])}</li>" for finding in view["findings"][rule["id"]]
        )
        blocks.append(f"<h3>{escape(rule['label'])}</h3><ol>{items}</ol>")
    return "".join(blocks)


_CSS = """
:root { color-scheme: light dark; --bg: #f6f4ef; --fg: #1c1b19; --muted: #5c584f;
  --line: #d9d3c7; --fill: #1f4e79; --card: #fff; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #161513; --fg: #f3f0e8; --muted: #b7b1a6; --line: #3a3833;
    --fill: #8eb4d8; --card: #211f1c; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.5 "Segoe UI", sans-serif; }
main { max-width: 920px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 2rem; line-height: 1.2; margin: 0 0 8px; }
h2 { font-size: 1.25rem; margin: 0 0 8px; }
h3 { font-size: 1.05rem; margin: 16px 0 8px; }
.kicker, .muted, .lede { color: var(--muted); }
.kicker { margin: 0 0 4px; text-transform: uppercase; letter-spacing: .04em; font-size: .75rem; }
section { margin-top: 32px; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 12px; }
.stats div, article, table { background: var(--card); border: 1px solid var(--line); }
.stats div { padding: 12px; }
.stats strong { display: block; font-size: 1.4rem; }
.stats span { color: var(--muted); font-size: .85rem; }
.bars { display: grid; gap: 8px; }
.bar-row { display: grid; grid-template-columns: minmax(140px, 220px) 1fr 3.5rem; gap: 8px;
  align-items: center; }
.track { display: block; height: 10px; background: var(--line); }
.fill { display: block; height: 10px; background: var(--fill); }
table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line);
  vertical-align: top; }
th { font-size: .8rem; color: var(--muted); font-weight: 600; }
.tabs, .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
button { font: inherit; color: inherit; background: var(--card); border: 1px solid var(--line);
  padding: 6px 10px; cursor: pointer; }
button[aria-selected="true"], button:disabled { opacity: .55; }
button[aria-selected="true"] { opacity: 1; border-color: var(--fill); }
article { padding: 16px; margin-top: 12px; }
.snippet { margin: 6px 0 12px; padding: 8px 10px; background: var(--bg); }
dl { display: grid; grid-template-columns: 8rem 1fr; gap: 4px 12px; }
dt { color: var(--muted); }
"""

_JS = """
const data = JSON.parse(document.getElementById("walkthrough-data").textContent);
const tabs = document.getElementById("rule-tabs");
const meaning = document.getElementById("rule-meaning");
const position = document.getElementById("position");
const findingNode = document.getElementById("finding");
const previous = document.getElementById("previous");
const next = document.getElementById("next");
let ruleIndex = 0;
let findingIndex = 0;

function currentRule() { return data.rules[ruleIndex]; }
function currentFindings() {
  const rule = currentRule();
  return rule ? data.findings[rule.id] : [];
}

function renderTabs() {
  tabs.replaceChildren();
  data.rules.forEach((rule, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("role", "tab");
    button.setAttribute("aria-selected", index === ruleIndex ? "true" : "false");
    button.textContent = rule.label + " · " + rule.count;
    button.addEventListener("click", () => {
      ruleIndex = index;
      findingIndex = 0;
      render();
    });
    tabs.append(button);
  });
}

function addText(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}

function renderFinding() {
  findingNode.replaceChildren();
  const findings = currentFindings();
  if (!findings.length) {
    addText(findingNode, "p", "This analysis recorded no findings.");
    position.textContent = "";
    previous.disabled = true;
    next.disabled = true;
    return;
  }
  const finding = findings[findingIndex];
  addText(findingNode, "h3", finding.title);
  const facts = document.createElement("dl");
  const rows = [
    ["Severity", finding.severity],
    ["Evidence score", finding.score.toFixed(3)],
  ];
  if (finding.concept) rows.push(["Concept", finding.concept]);
  if (finding.section) rows.push(["Section", finding.section]);
  rows.forEach(([label, value]) => {
    addText(facts, "dt", label);
    addText(facts, "dd", value);
  });
  findingNode.append(facts);
  addText(findingNode, "p", finding.description);
  addText(findingNode, "h3", "Evidence");
  finding.evidence.forEach((item) => {
    addText(findingNode, "p", item.description);
    if (item.snippet) {
      const snippet = addText(findingNode, "p", item.snippet);
      snippet.className = "snippet";
    }
  });
  position.textContent = "Finding " + (findingIndex + 1) + " of " + findings.length;
  previous.disabled = findingIndex === 0;
  next.disabled = findingIndex === findings.length - 1;
}

function render() {
  const rule = currentRule();
  meaning.textContent = rule ? rule.meaning : "";
  renderTabs();
  renderFinding();
}

previous.addEventListener("click", () => {
  if (findingIndex > 0) { findingIndex -= 1; renderFinding(); }
});
next.addEventListener("click", () => {
  if (findingIndex < currentFindings().length - 1) { findingIndex += 1; renderFinding(); }
});
render();
"""
