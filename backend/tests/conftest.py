"""Fixtures for integration and end-to-end tests that use the production task backend.

Application tests run tasks inline with ``ImmediateBackend``. These suites instead enqueue
through ``django_tasks_db.DatabaseBackend`` exactly as production does and execute the queued
rows with the worker's own ``run_task``. ``Worker.run`` itself is not used because its
connection housekeeping (``close_old_connections``) would close the test transaction.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from asgiref.local import Local
from django.db import transaction
from django.tasks import task_backends
from django_tasks_db.management.commands.db_worker import Worker
from django_tasks_db.models import DBTaskResult

from engine.evaluation.fixtures import load_book
from engine.evaluation.runner import DEFAULT_FIXTURES
from engine.tests.fixtures.builders import build_docx

type RunWorker = Callable[..., int]

DATABASE_TASKS = {
    "default": {
        "BACKEND": "django_tasks_db.DatabaseBackend",
        "QUEUES": ["default"],
        "OPTIONS": {"id_function": "uuid.uuid7"},
    }
}


def _reset_task_backends() -> None:
    """Django does not rebuild task backends when TASKS changes; drop the cached ones."""
    state = vars(task_backends)
    state.pop("settings", None)
    state.update(_settings=None, _connections=Local(task_backends.thread_critical))


@pytest.fixture
def database_tasks(settings: Any) -> Iterator[None]:
    settings.TASKS = DATABASE_TASKS
    _reset_task_backends()
    yield
    _reset_task_backends()


@pytest.fixture
def run_worker(database_tasks: None) -> RunWorker:
    """Run every ready task (including retries they enqueue); return how many ran."""
    worker = Worker(
        queue_names=["default"],
        interval=0,
        batch=True,
        backend_name="default",
        startup_delay=False,
        max_tasks=None,
        worker_id="test-worker",
        excluded_queue_names=[],
    )

    def run(limit: int = 25) -> int:
        for executed in range(limit + 1):
            with transaction.atomic():
                task_result = DBTaskResult.objects.ready().get_locked()
                if task_result is not None:
                    task_result.claim(worker.worker_id)
            if task_result is None:
                return executed
            worker.run_task(task_result)
        raise AssertionError(f"More than {limit} tasks ran; is a task re-enqueueing forever?")

    return run


@pytest.fixture(scope="session")
def chemistry_docx() -> bytes:
    return build_docx(load_book(DEFAULT_FIXTURES / "17_mixed_issues_chemistry.toml"))
