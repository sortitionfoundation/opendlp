# ABOUTME: Integration tests for the auto_export_respondents Celery task
# ABOUTME: Runs the task function against Postgres and the test Redis with a fake sheet target

import uuid

import pytest

from opendlp.adapters.tabular_export import ExportTargetError
from opendlp.domain.assembly import Assembly
from opendlp.domain.assembly_export_gsheet import AssemblyExportGSheet
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import GSheetExportKind, RespondentStatus
from opendlp.entrypoints.celery.tasks import AUTO_EXPORT_MAX_RETRIES, auto_export_respondents
from opendlp.service_layer.respondent_auto_export import lock_key, pending_key
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.fakes import FakeGSheetExportTarget, uow_factory_over

# The integration directory is auto-marked requires_db only; this file also needs the test Redis.
pytestmark = pytest.mark.requires_redis

_SHEET_URL = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit"


@pytest.fixture
def auto_export_assembly(postgres_session_factory) -> uuid.UUID:
    """An assembly with two respondents and auto-export switched on for "all"."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = Assembly(title="Auto export assembly")
        uow.assemblies.add(assembly)
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="R1"))
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R2", selection_status=RespondentStatus.SELECTED)
        )
        uow.assembly_export_gsheets.add(
            AssemblyExportGSheet(
                assembly_id=assembly.id,
                export_kind=GSheetExportKind.RESPONDENTS,
                url=_SHEET_URL,
                worksheet_name="Live",
                auto_export=True,
            )
        )
        uow.commit()
        return assembly.id


def _task_kwargs(assembly_id, session_factory, target_factory, redis_client) -> dict:
    """The task's keyword arguments for an eager ``apply()``, which takes them as one dict."""
    return {
        "assembly_id": assembly_id,
        "uow_factory": uow_factory_over(session_factory),
        "target_factory": target_factory,
        "redis_client": redis_client,
    }


@pytest.fixture
def redis(test_redis_client):
    test_redis_client.flushdb()
    yield test_redis_client
    test_redis_client.flushdb()


class TestAutoExportRespondentsTask:
    def test_writes_every_respondent_and_clears_the_pending_key(
        self, auto_export_assembly, postgres_session_factory, redis
    ):
        redis.set(pending_key(auto_export_assembly), "1")
        targets: list[FakeGSheetExportTarget] = []

        def factory(url: str) -> FakeGSheetExportTarget:
            targets.append(FakeGSheetExportTarget(result_title="Live Data"))
            return targets[-1]

        result = auto_export_respondents(
            assembly_id=auto_export_assembly,
            uow_factory=uow_factory_over(postgres_session_factory),
            target_factory=factory,
            redis_client=redis,
        )

        assert result is True
        title, table = targets[0].writes[0]
        assert title == "Live"
        assert {row[0] for row in table.rows} == {"R1", "R2"}
        assert redis.get(pending_key(auto_export_assembly)) is None
        assert redis.get(lock_key(auto_export_assembly)) is None
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            config = uow.assembly_export_gsheets.get_by_assembly_and_kind(
                auto_export_assembly, GSheetExportKind.RESPONDENTS
            )
            assert config is not None
            assert config.spreadsheet_title == "Live Data"

    def test_lock_held_requests_another_run_instead_of_writing(
        self, auto_export_assembly, postgres_session_factory, redis, task_runner
    ):
        """A second run for the same assembly re-queues itself rather than interleaving writes."""
        redis.set(lock_key(auto_export_assembly), "held")
        targets: list[FakeGSheetExportTarget] = []

        def factory(url: str) -> FakeGSheetExportTarget:
            targets.append(FakeGSheetExportTarget())
            return targets[-1]

        result = auto_export_respondents(
            assembly_id=auto_export_assembly,
            uow_factory=uow_factory_over(postgres_session_factory),
            target_factory=factory,
            redis_client=redis,
        )

        assert result is False
        assert targets == []
        assert [task.name for task in task_runner.submitted] == ["auto_export_respondents"]
        assert redis.get(pending_key(auto_export_assembly)) is not None
        # The lock belongs to the other run and is left alone.
        assert redis.get(lock_key(auto_export_assembly)) == "held"

    def test_lock_expiring_mid_write_is_logged_not_raised(
        self, auto_export_assembly, postgres_session_factory, redis, caplog
    ):
        """A lock that expired during the write means runs may have interleaved: worth a warning, not a failure."""

        class _TargetThatOutlivesTheLock(FakeGSheetExportTarget):
            def write_sheet(self, title, table):
                redis.delete(lock_key(auto_export_assembly))
                super().write_sheet(title, table)

        with caplog.at_level("WARNING"):
            result = auto_export_respondents(
                assembly_id=auto_export_assembly,
                uow_factory=uow_factory_over(postgres_session_factory),
                target_factory=lambda url: _TargetThatOutlivesTheLock(),
                redis_client=redis,
            )

        assert result is True
        assert "Automatic export lock expired before release" in caplog.text

    def test_switched_off_since_queued_writes_nothing(self, auto_export_assembly, postgres_session_factory, redis):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            config = uow.assembly_export_gsheets.get_by_assembly_and_kind(
                auto_export_assembly, GSheetExportKind.RESPONDENTS
            )
            assert config is not None
            config.update_values(auto_export=False)
            uow.commit()
        targets: list[FakeGSheetExportTarget] = []

        def factory(url: str) -> FakeGSheetExportTarget:
            targets.append(FakeGSheetExportTarget())
            return targets[-1]

        result = auto_export_respondents(
            assembly_id=auto_export_assembly,
            uow_factory=uow_factory_over(postgres_session_factory),
            target_factory=factory,
            redis_client=redis,
        )

        assert result is False
        assert targets == []

    def test_write_failure_is_logged_and_raised_for_retry(
        self, auto_export_assembly, postgres_session_factory, redis, caplog
    ):
        """Called directly there is no worker to retry, so the error surfaces after the warning."""

        def factory(url: str) -> FakeGSheetExportTarget:
            return FakeGSheetExportTarget(error=ExportTargetError("quota exceeded"))

        with caplog.at_level("WARNING"), pytest.raises(ExportTargetError):
            auto_export_respondents(
                assembly_id=auto_export_assembly,
                uow_factory=uow_factory_over(postgres_session_factory),
                target_factory=factory,
                redis_client=redis,
            )

        assert "Automatic export failed; will retry" in caplog.text
        assert "quota exceeded" in caplog.text
        assert redis.get(lock_key(auto_export_assembly)) is None

    def test_celery_retries_until_the_write_succeeds(
        self, auto_export_assembly, postgres_session_factory, redis, caplog
    ):
        """Run eagerly, so Celery's own autoretry drives the attempts: two transient failures, then a write."""
        targets: list[FakeGSheetExportTarget] = []

        def factory(url: str) -> FakeGSheetExportTarget:
            error = ExportTargetError("flaky") if len(targets) < 2 else None
            targets.append(FakeGSheetExportTarget(error=error))
            return targets[-1]

        with caplog.at_level("WARNING"):
            result = auto_export_respondents.apply(
                kwargs=_task_kwargs(auto_export_assembly, postgres_session_factory, factory, redis)
            )

        assert result.state == "SUCCESS"
        assert result.result is True
        assert len(targets) == 3
        assert len(targets[-1].writes) == 1
        assert caplog.text.count("Automatic export failed; will retry") == 2

    def test_celery_gives_up_after_the_configured_retries(
        self, auto_export_assembly, postgres_session_factory, redis, caplog
    ):
        targets: list[FakeGSheetExportTarget] = []

        def factory(url: str) -> FakeGSheetExportTarget:
            targets.append(FakeGSheetExportTarget(error=ExportTargetError("still not shared")))
            return targets[-1]

        with caplog.at_level("WARNING"):
            result = auto_export_respondents.apply(
                kwargs=_task_kwargs(auto_export_assembly, postgres_session_factory, factory, redis)
            )

        assert result.state == "SUCCESS"
        assert result.result is False
        assert len(targets) == AUTO_EXPORT_MAX_RETRIES + 1
        assert caplog.text.count("Automatic export failed; will retry") == AUTO_EXPORT_MAX_RETRIES
        assert "Automatic export failed and will not be retried" in caplog.text

    def test_final_attempt_failure_is_logged_as_an_error_and_not_raised(
        self, auto_export_assembly, postgres_session_factory, redis, caplog
    ):
        def factory(url: str) -> FakeGSheetExportTarget:
            return FakeGSheetExportTarget(error=ExportTargetError("still not shared"))

        auto_export_respondents.push_request(retries=AUTO_EXPORT_MAX_RETRIES)
        try:
            with caplog.at_level("WARNING"):
                result = auto_export_respondents(
                    assembly_id=auto_export_assembly,
                    uow_factory=uow_factory_over(postgres_session_factory),
                    target_factory=factory,
                    redis_client=redis,
                )
        finally:
            auto_export_respondents.pop_request()

        assert result is False
        assert "Automatic export failed and will not be retried" in caplog.text
        assert "still not shared" in caplog.text
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            entries = uow.activity_log.list_for_assembly(auto_export_assembly, include_personal_data=True)
            assert [entry.activity_type for entry in entries] == ["export.auto_failed"]
