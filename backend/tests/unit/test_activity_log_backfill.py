"""ABOUTME: Unit tests for filling in the activity log from what a project already records
ABOUTME: Covers what each old record becomes, who it is put down to, and that nothing is written twice"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from opendlp.domain.activity_events import RegistrationPagePublished, SelectionCompleted
from opendlp.domain.activity_log import Actor
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageAction, RegistrationPageActivity
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole, SelectionRunStatus, SelectionTaskType
from opendlp.service_layer.activity_log_backfill import backfill_activity_log
from opendlp.service_layer.activity_log_service import entry_for, list_activity
from tests.fakes import FakeUnitOfWork

LONG_AGO = datetime(2025, 3, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def uow():
    with FakeUnitOfWork() as unit:
        yield unit


@pytest.fixture
def sam(uow):
    sam = User(email="sam@example.com", global_role=GlobalRole.ADMIN, password_hash="hash", first_name="Sam")
    uow.users.add(sam)
    return sam


@pytest.fixture
def assembly(uow, sam):
    assembly = Assembly(title="Climate", created_at=LONG_AGO, created_by_user_id=sam.id)
    uow.assemblies.add(assembly)
    return assembly


def _add_run(uow, assembly, user, task_type=SelectionTaskType.SELECT_FROM_DB, **kwargs):
    fields = {
        "status": SelectionRunStatus.COMPLETED,
        "created_at": LONG_AGO + timedelta(days=1),
        "completed_at": LONG_AGO + timedelta(days=1, minutes=5),
        **kwargs,
    }
    record = SelectionRunRecord(
        assembly_id=assembly.id, task_id=uuid.uuid4(), task_type=task_type, user_id=user.id, **fields
    )
    uow.selection_run_records.add(record)
    return record


def _add_page(uow, assembly, author_id, *actions):
    page = RegistrationPage(assembly_id=assembly.id, name="English")
    page.activity = [
        RegistrationPageActivity("In English", author_id, LONG_AGO + timedelta(hours=hour), action)
        for hour, action in enumerate(actions, start=1)
    ]
    uow.registration_pages.add(page)
    return page


def _entries(uow, assembly):
    return list(reversed(uow.activity_log.list_for_assembly(assembly.id, include_personal_data=True)))


def _sentences(uow, assembly, reader):
    return [item.sentence for item in reversed(list_activity(uow, reader.id, assembly.id).items)]


def test_the_projects_creation(uow, assembly, sam):
    assert backfill_activity_log(uow, assembly.id) == 1
    (entry,) = _entries(uow, assembly)
    assert (entry.activity_type, entry.occurred_at, entry.actor_user_id) == ("project.created", LONG_AGO, sam.id)
    assert entry.details["backfilled"] is True
    assert entry.personal_data is False


def test_a_project_nobody_is_recorded_as_creating(uow, assembly, sam):
    assembly.created_by_user_id = None
    backfill_activity_log(uow, assembly.id)
    assert _sentences(uow, assembly, sam) == ["an unknown user created the project"]


def test_selection_runs_and_a_reset(uow, assembly, sam):
    _add_run(uow, assembly, sam, selected_ids=[["a", "b", "c"]])
    _add_run(
        uow,
        assembly,
        sam,
        SelectionTaskType.RESET_TO_POOL,
        created_at=LONG_AGO + timedelta(days=2),
        completed_at=LONG_AGO + timedelta(days=2),
        log_messages=["Reset 3 respondents to the pool"],
    )
    _add_run(uow, assembly, sam, SelectionTaskType.LOAD_GSHEET)

    backfill_activity_log(uow, assembly.id)
    assert _sentences(uow, assembly, sam)[1:] == [
        "Sam started a selection",
        "Sam's selection finished. People selected: 3",
        "Sam reset 3 respondents to the pool",
    ]


@pytest.mark.parametrize(
    ("status", "log", "ending"),
    [
        (SelectionRunStatus.FAILED, [], "A selection failed: something went wrong"),
        (SelectionRunStatus.CANCELLED, ["Task cancelled by Sam at 2025-03-02"], "Sam cancelled a selection"),
        (
            SelectionRunStatus.CANCELLED,
            ["Task cancelled by Ali at 2025-03-02"],
            "an unknown user cancelled a selection",
        ),
    ],
)
def test_how_an_unsuccessful_run_ended(uow, assembly, sam, status, log, ending):
    """Someone else may have cancelled it, and the run names them without saying which user they are."""
    _add_run(uow, assembly, sam, status=status, log_messages=log)
    backfill_activity_log(uow, assembly.id)
    assert _sentences(uow, assembly, sam)[-1] == ending


def test_a_run_still_going_has_only_started(uow, assembly, sam):
    _add_run(uow, assembly, sam, status=SelectionRunStatus.RUNNING, completed_at=None)
    backfill_activity_log(uow, assembly.id)
    assert _sentences(uow, assembly, sam)[1:] == ["Sam started a selection"]


def test_deleting_old_tabs(uow, assembly, sam):
    _add_run(
        uow,
        assembly,
        sam,
        SelectionTaskType.DELETE_OLD_TABS,
        log_messages=["Starting task", "Successfully deleted 4 old output tab(s)"],
    )
    backfill_activity_log(uow, assembly.id)
    assert _sentences(uow, assembly, sam)[1:] == ["Sam deleted 4 old tabs from the Google Sheet"]


def test_what_was_done_to_a_page(uow, assembly, sam):
    """The old text is in English only, so it is not carried over."""
    _add_page(
        uow,
        assembly,
        sam.id,
        RegistrationPageAction.CREATE,
        RegistrationPageAction.EDIT,
        RegistrationPageAction.PUBLISH,
        RegistrationPageAction.UNPUBLISH,
        RegistrationPageAction.CLOSE,
        RegistrationPageAction.REOPEN,
    )
    backfill_activity_log(uow, assembly.id)
    entries = _entries(uow, assembly)[1:]
    assert [entry.activity_type.removeprefix("registration_page.") for entry in entries] == [
        "created",
        "edited",
        "published",
        "unpublished",
        "closed",
        "reopened",
    ]
    assert entries[-1].details["to_test"] is True
    assert "In English" not in str([entry.details for entry in entries])


def test_an_author_with_no_account(uow, assembly):
    _add_page(uow, assembly, uuid.uuid4(), RegistrationPageAction.CREATE)
    backfill_activity_log(uow, assembly.id)
    assert _entries(uow, assembly)[-1].actor_user_id is None


def test_running_it_again_writes_nothing(uow, assembly, sam):
    _add_run(uow, assembly, sam)
    _add_page(uow, assembly, sam.id, RegistrationPageAction.CREATE, RegistrationPageAction.EDIT)
    assert backfill_activity_log(uow, assembly.id) == 5
    assert backfill_activity_log(uow, assembly.id) == 0


def test_what_the_log_already_holds_is_left_out(uow, assembly, sam):
    """The project spans the release: a run that finished after it, and a page published after it."""
    run = _add_run(uow, assembly, sam)
    page = _add_page(uow, assembly, sam.id, RegistrationPageAction.CREATE, RegistrationPageAction.PUBLISH)
    completed = SelectionCompleted(assembly.id, run_id=run.task_id, task_type=run.task_type, selected_count=2)
    published = RegistrationPagePublished(assembly.id, page_id=page.id, page_name="English")
    uow.activity_log.add(entry_for(completed, Actor.user(sam.id), run.completed_at))
    just_after = page.activity[-1].created_at + timedelta(milliseconds=5)
    uow.activity_log.add(entry_for(published, Actor.user(sam.id), just_after))

    backfill_activity_log(uow, assembly.id)
    assert [entry.activity_type for entry in _entries(uow, assembly)] == [
        "project.created",
        "registration_page.created",
        "registration_page.published",
        "selection.started",
        "selection.completed",
    ]
