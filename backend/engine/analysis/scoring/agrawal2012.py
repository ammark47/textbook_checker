"""Comprehension burden exactly as in Agrawal et al., KDD 2012 (Definition 3.5).

    psi((d, i) <- c) = f(lambda(d, i), lambda(c, k_c))   if i < k_c, else 0,   for d in R(c)
    f = lambda(c, k_c)                                     (the choice used by the paper's tool)
    Section burden   Psi~(i) = sum over concepts d in section i, and c with d in R(c), of psi
    Concept burden   Psi(c)  = sum over (d, i) of psi((d, i) <- c)
    Book burden      B       = sum_c Psi(c) = sum_i Psi~(i)

Each (d, i) pair counts once regardless of how often d occurs in section i. Sections are
compared in reading order. Assumed-knowledge concepts contribute no burden (the paper's
future-work extension for reader background).

The naive triple loop is O(|C| * |R| * |S|); here R's symmetry is used with sorted suffix sums
and binary search, giving O(sum_d |R(d)| log |R(d)| + sum_i |concepts in i| log |R|).
"""

import bisect
from collections import defaultdict

from engine.analysis.context import AnalysisContext
from engine.analysis.scoring import ScoringOutput

_TOP_CONTRIBUTORS = 5


class Agrawal2012Scorer:
    name = "agrawal2012"

    def score(self, context: AnalysisContext) -> ScoringOutput:
        concepts = context.concepts
        # Sources c of burden: lambda(c, k_c) and k_c, excluding assumed knowledge.
        sources = {
            c.index: (c.key_section, c.significance)
            for c in concepts
            if c.key_section is not None and not c.is_assumed and c.significance > 0
        }

        # For each d: sources c in R(d) (including d) sorted by k_c, with suffix sums of lambda.
        keys: dict[int, list[int]] = {}
        suffix: dict[int, list[float]] = {}
        for d in range(len(concepts)):
            members = sorted(
                (sources[c] for c in (*context.relations.related[d], d) if c in sources),
                key=lambda item: item[0],
            )
            keys[d] = [k for k, _ in members]
            totals = [0.0] * (len(members) + 1)
            for position in range(len(members) - 1, -1, -1):
                totals[position] = totals[position + 1] + members[position][1]
            suffix[d] = totals

        teaching = context.teaching_sections
        section_scores: dict[int, float] = {section.index: 0.0 for section in context.sections}
        per_concept_in_section: dict[int, list[tuple[float, int]]] = defaultdict(list)
        for d, concept in enumerate(concepts):
            for section in concept.frequency_by_section:
                if section not in teaching:
                    continue
                # Sum of lambda(c, k_c) over c in R(d) whose key section comes after ``section``.
                value = suffix[d][bisect.bisect_right(keys[d], section)]
                if value:
                    section_scores[section] += value
                    per_concept_in_section[section].append((value, d))

        concept_burden: dict[int, float] = {}
        for c, (key_section, significance) in sources.items():
            premature_pairs = 0
            for d in (*context.relations.related[c], c):
                sections = list(concepts[d].frequency_by_section)  # sorted ascending
                premature_pairs += bisect.bisect_left(sections, key_section)
            concept_burden[c] = significance * premature_pairs

        contributing = {
            section: [
                {
                    "concept": concepts[d].canonical_name,
                    "normalized_name": concepts[d].normalized_name,
                    "burden": round(value, 4),
                }
                for value, d in sorted(items, key=lambda item: (-item[0], item[1]))[
                    :_TOP_CONTRIBUTORS
                ]
            ]
            for section, items in per_concept_in_section.items()
        }
        return ScoringOutput(
            section_scores=section_scores,
            concept_burden=concept_burden,
            contributing=contributing,
        )
