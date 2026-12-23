"""Transaction-safe task dispatch.

Workers must never observe a task for an application record that has not been committed.

* With ``django_tasks_db.DatabaseBackend`` the task row is written through the ORM to the same
  database, so enqueueing inside the caller's ``transaction.atomic()`` block is atomic: either
  both the run and its task commit, or neither does.
* With any other backend (e.g. the immediate backend used by tests) enqueueing happens in
  ``transaction.on_commit``. If that enqueue fails, the run stays QUEUED and
  ``recover_processing_jobs`` re-dispatches it; duplicate delivery is harmless because workers
  claim runs atomically.
"""

import logging
from datetime import datetime
from typing import Any

from django.db import DEFAULT_DB_ALIAS, router, transaction
from django.tasks import Task
from django_tasks_db import DatabaseBackend
from django_tasks_db.models import DBTaskResult

logger = logging.getLogger(__name__)


def _enqueues_transactionally(task: Task[Any, Any]) -> bool:
    backend = task.get_backend()
    return (
        isinstance(backend, DatabaseBackend)
        and router.db_for_write(DBTaskResult) == DEFAULT_DB_ALIAS
    )


def dispatch(task: Task[Any, Any], *, run_after: datetime | None = None, **kwargs: Any) -> None:
    if run_after is not None and task.get_backend().supports_defer:
        task = task.using(run_after=run_after)

    if _enqueues_transactionally(task):
        task.enqueue(**kwargs)
        return

    def enqueue_after_commit() -> None:
        try:
            task.enqueue(**kwargs)
        except Exception:
            logger.exception(
                "Task dispatch failed after commit; recovery will re-dispatch.",
                extra={"task": task.module_path, "task_kwargs": kwargs},
            )

    transaction.on_commit(enqueue_after_commit)
