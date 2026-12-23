"""Framework-independent document ingestion and comprehension-burden analysis engine.

Nothing in this package may import Django, DRF, or application models. All boundaries use
frozen dataclasses so the engine can run from plain Python (``python -m engine``).
"""
