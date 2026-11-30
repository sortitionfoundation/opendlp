"""ABOUTME: Writes a running task's progress and log to its SelectionRunRecord, each in a transaction of its own
ABOUTME: DatabaseProgressReporter throttles the algorithm's progress events; DatabaseRunLog appends log messages"""

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import sessionmaker

from opendlp.bootstrap import bootstrap


class DatabaseProgressReporter:
    """Persist sortition-algorithms progress events to a SelectionRunRecord row.

    Implements the ``ProgressReporter`` Protocol from
    ``sortition_algorithms.progress`` (see that module for the start_phase /
    update / end_phase contract). Throttles writes to at most once per
    ``min_interval_seconds``; phase transitions always force-flush so the UI
    sees them with polling-interval lag at most. If the record has been
    deleted while the task is still running (e.g. after a cancel), writes
    become a silent no-op.
    """

    def __init__(
        self,
        task_id: uuid.UUID,
        *,
        session_factory: sessionmaker | None = None,
        min_interval_seconds: float = 0.5,
    ) -> None:
        self._task_id = task_id
        self._session_factory = session_factory
        self._min_interval = min_interval_seconds
        self._last_write = 0.0
        self._phase_name = ""
        self._phase_total: int | None = None

    def start_phase(self, name: str, total: int | None = None, *, message: str | None = None) -> None:
        self._phase_name = name
        self._phase_total = total
        self._write(current=0, force=True)

    def update(self, current: int, *, message: str | None = None) -> None:
        self._write(current=current, force=False)

    def end_phase(self) -> None:
        pass

    def _write(self, *, current: int, force: bool) -> None:
        now = time.monotonic()
        if not force and (now - self._last_write) < self._min_interval:
            return
        self._last_write = now

        payload: dict[str, Any] = {
            "phase": self._phase_name,
            "current": current,
            "total": self._phase_total,
            "updated_at": datetime.now(UTC).isoformat(),
        }

        with bootstrap(session_factory=self._session_factory) as uow:
            uow.selection_run_records.set_progress(self._task_id, payload)
            uow.commit()


class DatabaseRunLog:
    """The RunLog port over a SelectionRunRecord: each call appends to its log and commits.

    It opens a UnitOfWork of its own, as DatabaseProgressReporter does, which
    is the out-of-band exception to the rule that only entrypoints open one: a
    user watching the run sees each message as it is written, not when the
    run's own work commits. It only ever appends, through
    ``append_log``, so it cannot overwrite a message, a status or a result
    written by anyone else.
    """

    def __init__(self, task_id: uuid.UUID, *, session_factory: sessionmaker | None = None) -> None:
        self._task_id = task_id
        self._session_factory = session_factory

    def add(self, *messages: str) -> None:
        if not messages:
            return
        with bootstrap(session_factory=self._session_factory) as uow:
            uow.selection_run_records.append_log(self._task_id, *messages)
            uow.commit()
