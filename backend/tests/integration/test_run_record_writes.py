"""ABOUTME: Integration tests that two writers to a SelectionRunRecord cannot overwrite each other's work
ABOUTME: Run at READ COMMITTED, production's isolation level, where a lost write is silent rather than an error"""

import uuid

import pytest
from sqlalchemy.orm import sessionmaker

from opendlp.adapters.sortition_progress import DatabaseRunLog
from opendlp.bootstrap import bootstrap
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.value_objects import SelectionRunStatus, SelectionTaskType
from tests.fakes import uow_factory_over


@pytest.fixture
def read_committed(postgres_session_factory, postgres_engine) -> sessionmaker:
    """A session factory like production's. The test engine is SERIALIZABLE, which raises instead of losing a write."""
    engine = postgres_engine.execution_options(isolation_level="READ COMMITTED")
    return sessionmaker(bind=engine, expire_on_commit=False)


def _running_record(session_factory: sessionmaker) -> uuid.UUID:
    assembly_id, task_id = uuid.uuid4(), uuid.uuid4()
    with bootstrap(session_factory=session_factory) as uow:
        uow.assemblies.add(Assembly(assembly_id=assembly_id, title="Run record writes", number_to_select=2))
        record = SelectionRunRecord(
            assembly_id=assembly_id,
            task_id=task_id,
            celery_task_id=str(task_id),
            task_type=SelectionTaskType.SELECT_FROM_DB,
            status=SelectionRunStatus.RUNNING,
        )
        record.log_messages = ["start"]
        uow.selection_run_records.add(record)
        uow.commit()
    return task_id


class TestTwoWritersKeepTheirWork:
    def test_a_line_appended_by_another_writer_survives_a_commit_made_from_an_older_read(self, read_committed):
        task_id = _running_record(read_committed)

        with bootstrap(session_factory=read_committed) as finishing:
            held = finishing.selection_run_records.get_by_task_id(task_id)
            with bootstrap(session_factory=read_committed) as other:
                other.selection_run_records.append_log(task_id, "written meanwhile")
                other.commit()
            finishing.selection_run_records.append_log(task_id, "end")
            held.error_message = "finished"
            finishing.commit()

        with bootstrap(session_factory=read_committed) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record.log_messages == ["start", "written meanwhile", "end"]
            assert record.error_message == "finished"

    def test_get_for_update_reads_a_commit_made_after_this_session_read_the_record(self, read_committed):
        task_id = _running_record(read_committed)

        with bootstrap(session_factory=read_committed) as finishing:
            held = finishing.selection_run_records.get_by_task_id(task_id)
            with bootstrap(session_factory=read_committed) as canceller:
                record = canceller.selection_run_records.get_for_update(task_id)
                record.status = SelectionRunStatus.CANCELLED
                canceller.commit()

            locked = finishing.selection_run_records.get_for_update(task_id)

            assert locked is held
            assert locked.has_finished

    def test_progress_after_the_run_finished_is_dropped(self, read_committed):
        task_id = _running_record(read_committed)
        with bootstrap(session_factory=read_committed) as uow:
            uow.selection_run_records.get_for_update(task_id).status = SelectionRunStatus.FAILED
            uow.commit()

        with bootstrap(session_factory=read_committed) as uow:
            uow.selection_run_records.set_progress(task_id, {"phase": "solve"})
            uow.commit()

        with bootstrap(session_factory=read_committed) as uow:
            assert uow.selection_run_records.get_by_task_id(task_id).progress is None


class TestDatabaseRunLog:
    def test_each_message_is_committed_at_once_and_the_status_is_left_alone(self, read_committed):
        task_id = _running_record(read_committed)
        with bootstrap(session_factory=read_committed) as uow:
            uow.selection_run_records.get_for_update(task_id).status = SelectionRunStatus.CANCELLED
            uow.commit()

        DatabaseRunLog(task_id, uow_factory=uow_factory_over(read_committed)).add("one", "two")

        with bootstrap(session_factory=read_committed) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record.log_messages == ["start", "one", "two"]
            assert record.status == SelectionRunStatus.CANCELLED

    def test_it_does_not_wait_for_an_open_unit_of_work(self, read_committed):
        """A message written while the caller's own work is uncommitted is visible to a reader straight away."""
        task_id = _running_record(read_committed)

        with bootstrap(session_factory=read_committed) as callers_work:
            callers_work.selection_run_records.get_by_task_id(task_id)
            DatabaseRunLog(task_id, uow_factory=uow_factory_over(read_committed)).add("visible now")
            with bootstrap(session_factory=read_committed) as reader:
                assert reader.selection_run_records.get_by_task_id(task_id).log_messages[-1] == "visible now"
