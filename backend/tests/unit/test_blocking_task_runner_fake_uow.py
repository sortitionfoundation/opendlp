"""ABOUTME: Runs a database selection end to end on a FakeUnitOfWork, through the BlockingTaskRunner
ABOUTME: Service starts it, the task runs in this process over a shared FakeStore, and no database is touched"""

import uuid

from opendlp.domain.assembly import Assembly
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole, RespondentStatus, SelectionRunStatus
from opendlp.service_layer.sortition import start_db_select_task
from tests.fakes import BlockingTaskRunner, FakeStore, FakeUnitOfWork


def _seed(store: FakeStore) -> tuple[uuid.UUID, uuid.UUID]:
    """An assembly that selects one man and one woman from four respondents."""
    assembly_id = uuid.uuid4()
    user = User(
        email="organiser@example.com",
        global_role=GlobalRole.ADMIN,
        password_hash="hash",  # pragma: allowlist secret
    )
    with FakeUnitOfWork(store=store) as uow:
        uow.users.add(user)
        uow.assemblies.add(Assembly(assembly_id=assembly_id, title="No database", number_to_select=2))
        category = TargetCategory(assembly_id=assembly_id, name="Gender")
        category.add_value(TargetValue(value="Male", min=1, max=1))
        category.add_value(TargetValue(value="Female", min=1, max=1))
        uow.target_categories.add(category)
        for external_id, gender in [("M1", "Male"), ("M2", "Male"), ("F1", "Female"), ("F2", "Female")]:
            uow.respondents.add(
                Respondent(
                    assembly_id=assembly_id,
                    external_id=external_id,
                    attributes={"Gender": gender},
                    eligible=True,
                    can_attend=True,
                    selection_status=RespondentStatus.POOL,
                )
            )
        uow.commit()
    return assembly_id, user.id


def test_a_database_selection_runs_start_to_finish_without_a_database():
    store = FakeStore()
    assembly_id, user_id = _seed(store)
    runner = BlockingTaskRunner(lambda: FakeUnitOfWork(store=store))

    with FakeUnitOfWork(store=store) as uow:
        task_id = start_db_select_task(uow, user_id, assembly_id, task_runner=runner)

    status = runner.status(str(task_id))
    assert status.successful, status.error
    success, panels, _report = status.value
    assert success
    with FakeUnitOfWork(store=store) as uow:
        record = uow.selection_run_records.get_by_task_id(task_id)
        selected = {
            r.external_id
            for r in uow.respondents.get_by_assembly_id(assembly_id)
            if r.selection_status == RespondentStatus.SELECTED
        }
    assert record.status == SelectionRunStatus.COMPLETED
    assert selected == set(panels[0])
    assert len(selected) == 2
