"""Measure ingestion and analysis runtime and Python-heap memory on a real file.

Timing runs execute without tracing. A separate run with ``tracemalloc`` reports the peak of
memory allocated through Python's allocators (including NumPy buffers, which register with
tracemalloc); memory held by native libraries outside those allocators is not included, so this
is a lower bound on process memory, not RSS.
"""

import io
import statistics
import time
import tracemalloc
from pathlib import Path
from typing import Any

from engine.analysis import ENGINE_VERSION
from engine.analysis.annotation import load_pipeline, model_version
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.ingestion import PARSER_VERSION
from engine.ingestion.pipeline import ingest


def run_benchmark(
    path: Path,
    *,
    repeat: int = 3,
    config: AnalysisConfiguration | None = None,
    measure_memory: bool = True,
) -> dict[str, Any]:
    data = path.read_bytes()
    load_started = time.perf_counter()
    nlp = load_pipeline()
    model_load_seconds = time.perf_counter() - load_started

    ingestion_times: list[float] = []
    analysis_times: list[float] = []
    stage_timings: list[dict[str, float]] = []
    summary: dict[str, Any] = {}
    for _ in range(max(repeat, 1)):
        started = time.perf_counter()
        document = ingest(io.BytesIO(data))
        ingested = time.perf_counter()
        result = analyze(document, config, nlp=nlp)
        finished = time.perf_counter()
        ingestion_times.append(ingested - started)
        analysis_times.append(finished - ingested)
        stage_timings.append(dict(result.statistics["timings_seconds"]))
        summary = {
            "pages": document.page_count,
            "words": document.word_count,
            "sections": len(document.sections),
            "blocks": len(document.blocks),
            "concepts": len(result.concepts),
            "occurrences": len(result.occurrences),
            "findings": len(result.findings),
        }

    report: dict[str, Any] = {
        "file": path.name,
        "bytes": len(data),
        "engine_version": ENGINE_VERSION,
        "parser_version": PARSER_VERSION,
        "model_version": model_version(),
        "repeat": len(ingestion_times),
        "document": summary,
        "model_load_seconds": round(model_load_seconds, 3),
        "ingestion_seconds": describe(ingestion_times),
        "analysis_seconds": describe(analysis_times),
        "analysis_stage_seconds_median": {
            stage: round(statistics.median(run.get(stage, 0.0) for run in stage_timings), 4)
            for stage in stage_timings[0]
        },
    }
    words = summary.get("words") or 0
    if words:
        report["words_per_second"] = round(
            words / (statistics.median(ingestion_times) + statistics.median(analysis_times)), 1
        )
    if measure_memory:
        tracemalloc.start()
        try:
            analyze(ingest(io.BytesIO(data)), config, nlp=nlp)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        report["python_heap_peak_mib"] = round(peak / 2**20, 1)
    return report


def describe(values: list[float]) -> dict[str, float]:
    return {
        "median": round(statistics.median(values), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
    }
