"""Every threshold and weight that can change analysis output, in one immutable object.

The configuration is persisted with each analysis run and hashed into a fingerprint that is part
of the cache key, so identical inputs reuse results and any change triggers a fresh analysis.
"""

import dataclasses
import hashlib
import json
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

type ScoringMethod = Literal["agrawal2012", "baseline"]
SCORING_METHODS: tuple[str, ...] = get_args(ScoringMethod.__value__)
RULE_IDENTIFIERS: tuple[str, ...] = (
    "USE_BEFORE_EXPLANATION",
    "MISSING_EXPLANATION",
    "BROKEN_SECTION_REFERENCE",
    "UNRESOLVED_BACK_REFERENCE",
    "HIGH_CONCEPT_DENSITY",
)


class ConfigurationError(ValueError):
    def __init__(self, message: str, *, errors: Mapping[str, str] | None = None) -> None:
        super().__init__(message)
        self.errors = dict(errors or {})


@dataclass(frozen=True, slots=True, kw_only=True)
class BaselineWeights:
    """Weights of the normalized components combined by ``BaselineScorer`` (sum to 1)."""

    unexplained: float = 0.30
    uses_before_explanation: float = 0.25
    explanation_distance: float = 0.15
    significance: float = 0.10
    density: float = 0.10
    unmet_prerequisites: float = 0.10


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisConfiguration:
    scoring_method: ScoringMethod = "agrawal2012"

    # Agrawal et al. (2012): concepts are related when they co-occur within a window of
    # ``relatedness_window_words`` words in at least ``relatedness_min_sections`` sections.
    relatedness_window_words: int = 500
    relatedness_min_sections: int = 2

    # Concept extraction.
    max_concept_words: int = 5
    minimum_concept_frequency: int = 2
    # Single words at or above this Zipf frequency (wordfreq) are too common to be concepts
    # unless the book defines them or lists them in a glossary. A heading alone is not enough.
    common_word_zipf: float = 5.5
    # Multi-word phrases are dropped only if every word is at least this common.
    common_phrase_word_zipf: float = 6.0
    # Terms below ``minimum_concept_frequency`` are still kept when their rarest word is this
    # rare in general English ("commensalism"): rare words are technical even if used once.
    rare_term_zipf: float = 3.0
    max_concepts: int = 1500

    # Terms readers are assumed to know (no findings, no attributed burden) and terms to ignore.
    assumed_knowledge: tuple[str, ...] = ()
    excluded_concepts: tuple[str, ...] = ()

    # Diagnostic rules.
    enabled_rules: tuple[str, ...] = RULE_IDENTIFIERS
    use_before_explanation_min_uses: int = 1
    missing_explanation_min_occurrences: int = 4
    missing_explanation_min_sections: int = 2
    # A concept the book never explains is treated as familiar vocabulary (not reported as
    # unexplained or as an unresolved back-reference) when even its rarest word has at least
    # this wordfreq Zipf frequency ("price", "direction"). 8 disables.
    familiar_term_zipf: float = 4.5
    # Multi-word phrases whose least-common word exceeds this Zipf and whose words are similarly
    # common are ordinary English ("horizontal axis"), not subject terminology.
    familiar_phrase_part_zipf: float = 3.8
    # Maximum spread (max Zipf minus min Zipf) across phrase words for the balanced-familiar rule.
    familiar_phrase_balance_max: float = 0.5
    # Unexplained single words at or above this Zipf frequency ("worker", "quantity") are
    # treated as ordinary vocabulary rather than missing technical definitions.
    missing_unigram_zipf: float = 4.0
    # Multi-word C-value at or above this value can make a repeated phrase diagnostic.
    min_term_c_value: float = 1.0
    # Unigrams with no author signal are diagnostic only below this general-English Zipf.
    diagnostic_unigram_zipf: float = 3.5
    back_reference_window_words: int = 30
    density_min_section_words: int = 150
    density_mad_threshold: float = 3.5
    density_min_new_concepts: int = 5
    max_findings_per_rule: int = 500

    # Persistence bound for symmetric R(c) edges (scoring always uses the full relation).
    max_related_edges: int = 20000

    baseline_weights: BaselineWeights = field(default_factory=BaselineWeights)

    def __post_init__(self) -> None:
        errors: dict[str, str] = {}
        if self.scoring_method not in SCORING_METHODS:
            errors["scoring_method"] = f"Must be one of {', '.join(SCORING_METHODS)}."
        positive = (
            "relatedness_window_words",
            "relatedness_min_sections",
            "max_concept_words",
            "minimum_concept_frequency",
            "max_concepts",
            "use_before_explanation_min_uses",
            "missing_explanation_min_occurrences",
            "missing_explanation_min_sections",
            "back_reference_window_words",
            "density_min_new_concepts",
            "max_findings_per_rule",
        )
        for name in positive:
            if getattr(self, name) < 1:
                errors[name] = "Must be at least 1."
        for name in ("density_min_section_words", "max_related_edges"):
            if getattr(self, name) < 0:
                errors[name] = "Must not be negative."
        for name in (
            "common_word_zipf",
            "common_phrase_word_zipf",
            "rare_term_zipf",
            "familiar_term_zipf",
            "familiar_phrase_part_zipf",
            "familiar_phrase_balance_max",
            "missing_unigram_zipf",
            "diagnostic_unigram_zipf",
        ):
            if not 0 <= getattr(self, name) <= 8:
                errors[name] = "Must be a Zipf frequency between 0 and 8."
        if self.min_term_c_value < 0:
            errors["min_term_c_value"] = "Must not be negative."
        if self.max_concept_words > 10:
            errors["max_concept_words"] = "Must be at most 10."
        if self.density_mad_threshold <= 0:
            errors["density_mad_threshold"] = "Must be positive."
        weights = dataclasses.asdict(self.baseline_weights)
        if any(value < 0 for value in weights.values()) or not sum(weights.values()):
            errors["baseline_weights"] = "Weights must be non-negative and not all zero."
        unknown_rules = set(self.enabled_rules) - set(RULE_IDENTIFIERS)
        if unknown_rules:
            errors["enabled_rules"] = (
                f"Unknown rules: {', '.join(sorted(unknown_rules))}. "
                f"Valid rules: {', '.join(RULE_IDENTIFIERS)}."
            )
        if errors:
            raise ConfigurationError("Invalid analysis configuration.", errors=errors)
        # Term lists are compared case-insensitively and are order-independent.
        object.__setattr__(self, "assumed_knowledge", _normalize_terms(self.assumed_knowledge))
        object.__setattr__(self, "excluded_concepts", _normalize_terms(self.excluded_concepts))
        object.__setattr__(
            self,
            "enabled_rules",
            tuple(rule for rule in RULE_IDENTIFIERS if rule in self.enabled_rules),
        )

    def to_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        for name in ("assumed_knowledge", "excluded_concepts", "enabled_rules"):
            data[name] = list(getattr(self, name))
        return data

    def fingerprint(self) -> str:
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> AnalysisConfiguration:
        """Build a configuration from untrusted input, rejecting unknown or mistyped keys."""
        data = dict(data or {})
        errors: dict[str, str] = {}
        kwargs: dict[str, Any] = {}
        hints = typing.get_type_hints(cls)
        known = {f.name for f in dataclasses.fields(cls)}
        for key in data.keys() - known:
            errors[key] = "Unknown option."
        for name in known & data.keys():
            value = data[name]
            if name == "baseline_weights":
                weights, weight_errors = _parse_weights(value)
                errors.update({f"baseline_weights.{k}": v for k, v in weight_errors.items()})
                kwargs[name] = weights
                continue
            parsed = _coerce(value, hints[name])
            if parsed is _INVALID:
                errors[name] = f"Invalid value {value!r}."
            else:
                kwargs[name] = parsed
        if errors:
            raise ConfigurationError("Invalid analysis configuration.", errors=errors)
        return cls(**kwargs)


_INVALID = object()


def _normalize_terms(terms: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(sorted({" ".join(term.lower().split()) for term in terms if term.strip()}))


def _coerce(value: Any, annotation: Any) -> Any:
    if isinstance(annotation, typing.TypeAliasType):
        annotation = annotation.__value__
    origin = typing.get_origin(annotation)
    if origin is Literal:
        return value if value in typing.get_args(annotation) else _INVALID
    if annotation is bool:
        return value if isinstance(value, bool) else _INVALID
    if annotation is int:
        return value if isinstance(value, int) and not isinstance(value, bool) else _INVALID
    if annotation is float:
        valid = isinstance(value, int | float) and not isinstance(value, bool)
        return float(value) if valid else _INVALID
    if origin is tuple:
        if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
            return _INVALID
        if len(value) > 5000 or any(len(v) > 255 for v in value):
            return _INVALID
        return tuple(value)
    return _INVALID


def _parse_weights(value: Any) -> tuple[BaselineWeights, dict[str, str]]:
    if not isinstance(value, Mapping):
        return BaselineWeights(), {"": "Must be an object."}
    known = {f.name for f in dataclasses.fields(BaselineWeights)}
    errors = dict.fromkeys(value.keys() - known, "Unknown option.")
    kwargs: dict[str, float] = {}
    for name in known & value.keys():
        parsed = _coerce(value[name], float)
        if parsed is _INVALID:
            errors[name] = f"Invalid value {value[name]!r}."
        else:
            kwargs[name] = parsed
    return BaselineWeights(**kwargs), errors
