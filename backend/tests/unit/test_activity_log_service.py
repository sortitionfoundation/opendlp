"""ABOUTME: Unit tests for the activity log service, over a FakeUnitOfWork
ABOUTME: Covers writing entries from events, who may read what, comments, redaction and last updated"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest

from opendlp.domain.activity_events import ActivityEvent
from opendlp.domain.activity_log import MAX_COMMENT_LENGTH, ActivityLogEntry, Actor, ActorKind
from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.service_layer.activity_log_service import (
    add_comment,
    has_happened,
    last_updated,
    list_activity,
    record_entry,
    redact_comment,
)
from opendlp.service_layer.exceptions import (
    ActivityCommentError,
    ActivityLogEntryNotFoundError,
    InsufficientPermissions,
    ProjectArchived,
)
from opendlp.service_layer.unit_of_work_events import MissingActorError
from tests.fakes import FakeUnitOfWork


@dataclass(frozen=True)
class PageShut(ActivityEvent):
    activity_type: ClassVar[str] = "test.page_shut"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    role: AssemblyRole
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class PersonMoved(ActivityEvent):
    activity_type: ClassVar[str] = "test.person_moved"
    personal_data: ClassVar[bool] = True


@pytest.fixture
def uow():
    """An open UnitOfWork that writes log entries, acting as the system."""
    unit = FakeUnitOfWork(event_handlers={ActivityEvent: [record_entry]})
    unit.act_as(Actor.system())
    with unit:
        yield unit


@pytest.fixture
def assembly(uow):
    assembly = Assembly(title="Climate")
    uow.assemblies.add(assembly)
    return assembly


def _member(uow, assembly, role=AssemblyRole.ASSEMBLY_MANAGER, name="Sam"):
    user = User(
        email=f"{name}@example.com",
        global_role=GlobalRole.USER,
        first_name=name,
        password_hash="hash",  # pragma: allowlist secret
    )
    if role is not None:
        user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
    uow.users.add(user)
    return user


class TestRecordEntry:
    def test_an_event_becomes_an_entry(self, uow, assembly):
        user_id, page_id = uuid.uuid4(), uuid.uuid4()
        uow.act_as(Actor.user(user_id))

        uow.record(PageShut(assembly.id, page_id, AssemblyRole.READ_ONLY, ("a", "b")))

        (entry,) = uow.activity_log.all()
        assert entry.assembly_id == assembly.id
        assert entry.activity_type == "test.page_shut"
        assert (entry.actor_kind, entry.actor_user_id) == ("user", user_id)
        assert entry.subject_id == page_id
        assert entry.details == {"role": "read-only", "names": ["a", "b"]}
        assert entry.personal_data is False

    def test_the_event_says_whether_it_is_personal_data(self, uow, assembly):
        uow.record(PersonMoved(assembly.id))
        (entry,) = uow.activity_log.all()
        assert entry.personal_data is True
        assert entry.subject_id is None

    def test_without_an_actor_it_is_refused(self, assembly):
        unit = FakeUnitOfWork(event_handlers={ActivityEvent: [record_entry]})
        with pytest.raises(MissingActorError, match="PersonMoved"), unit:
            unit.record(PersonMoved(assembly.id))


class TestListActivity:
    def test_the_latest_comes_first_with_its_sentence(self, uow, assembly):
        sam = _member(uow, assembly)
        first = add_comment(uow, sam.id, assembly.id, "Why?")
        reply = add_comment(uow, sam.id, assembly.id, "Because", in_reply_to=first.id)

        page = list_activity(uow, sam.id, assembly.id)

        assert [item.id for item in page.items] == [reply.id, first.id]
        assert [item.sentence for item in page.items] == ["Sam replied", "Sam left a comment"]
        assert page.items[0].in_reply_to == first.id
        assert page.next_page is None

    def test_carries_on_from_the_page_before(self, uow, assembly):
        sam = _member(uow, assembly)
        entries = [add_comment(uow, sam.id, assembly.id, str(n)) for n in range(3)]

        first = list_activity(uow, sam.id, assembly.id, limit=2)
        second = list_activity(uow, sam.id, assembly.id, limit=2, before=first.next_page)

        assert [item.id for item in first.items] == [entries[2].id, entries[1].id]
        assert [item.id for item in second.items] == [entries[0].id]
        assert second.next_page is None

    def test_personal_data_is_left_out_for_the_role_that_may_not_see_respondents(self, uow, assembly):
        manager = _member(uow, assembly)
        reader = _member(uow, assembly, AssemblyRole.READ_ONLY, "Ali")
        no_personal_data = _member(uow, assembly, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA, "Kit")
        uow.record(PageShut(assembly.id, uuid.uuid4(), AssemblyRole.READ_ONLY))
        uow.record(PersonMoved(assembly.id))
        add_comment(uow, manager.id, assembly.id, "Jo rang")

        assert len(list_activity(uow, reader.id, assembly.id).items) == 3
        (shown,) = list_activity(uow, no_personal_data.id, assembly.id).items
        assert shown.activity_type == "test.page_shut"

    def test_is_refused_to_someone_not_on_the_project(self, uow, assembly):
        stranger = _member(uow, assembly, role=None)
        with pytest.raises(InsufficientPermissions):
            list_activity(uow, stranger.id, assembly.id)

    def test_an_unknown_type_still_reads_as_a_sentence(self, uow, assembly):
        sam = _member(uow, assembly)
        uow.record(PersonMoved(assembly.id))
        assert list_activity(uow, sam.id, assembly.id).items[0].sentence == "The system made a change"

    def test_someone_whose_id_is_gone_is_an_unknown_user(self, uow, assembly):
        sam = _member(uow, assembly)
        uow.activity_log.add(ActivityLogEntry(assembly.id, "comment.added", Actor.user(None)))
        assert list_activity(uow, sam.id, assembly.id).items[0].sentence == "an unknown user left a comment"


class TestHasHappened:
    def test_says_whether_it_has(self, uow, assembly):
        sam, page_id = _member(uow, assembly), uuid.uuid4()
        assert not has_happened(uow, sam.id, assembly.id, "test.page_shut")
        uow.record(PageShut(assembly.id, page_id, AssemblyRole.READ_ONLY))
        assert has_happened(uow, sam.id, assembly.id, "test.page_shut")
        assert has_happened(uow, sam.id, assembly.id, "test.page_shut", subject_id=page_id)
        assert not has_happened(uow, sam.id, assembly.id, "test.page_shut", subject_id=uuid.uuid4())

    def test_does_not_give_away_what_the_user_may_not_see(self, uow, assembly):
        kit = _member(uow, assembly, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)
        uow.record(PersonMoved(assembly.id))
        assert not has_happened(uow, kit.id, assembly.id, "test.person_moved")


class TestLastUpdated:
    def test_is_the_last_thing_the_team_did(self, uow, assembly):
        sam = _member(uow, assembly)
        when = datetime(2026, 12, 1, tzinfo=UTC)
        uow.activity_log.add(ActivityLogEntry(assembly.id, "x", Actor.user(sam.id), occurred_at=when))
        uow.activity_log.add(ActivityLogEntry(assembly.id, "x", Actor.system(), occurred_at=when + timedelta(days=1)))

        assert last_updated(uow, sam.id, [assembly.id])[assembly.id].when == when
        assert last_updated(uow, sam.id, [assembly.id])[assembly.id].who == "Sam"
        anyone = last_updated(uow, sam.id, [assembly.id], actor_kinds=list(ActorKind))
        assert anyone[assembly.id].who == "The system"

    def test_leaves_out_what_the_user_cannot_see(self, uow, assembly):
        sam = _member(uow, assembly)
        stranger = _member(uow, assembly, role=None, name="Lee")
        add_comment(uow, sam.id, assembly.id, "Hello")
        assert last_updated(uow, stranger.id, [assembly.id, uuid.uuid4()]) == {}
        assert last_updated(uow, uuid.uuid4(), [assembly.id]) == {}


class TestComments:
    def test_a_comment_is_personal_data_by_its_author(self, uow, assembly):
        sam = _member(uow, assembly)
        entry = add_comment(uow, sam.id, assembly.id, "  Jo rang  ")
        assert entry.comment_text == "Jo rang"
        assert entry.personal_data is True
        assert (entry.actor_kind, entry.actor_user_id) == ("user", sam.id)

    @pytest.mark.parametrize("text", ["", "   ", "x" * (MAX_COMMENT_LENGTH + 1)])
    def test_refuses_nothing_and_too_much(self, uow, assembly, text):
        sam = _member(uow, assembly)
        with pytest.raises(ActivityCommentError):
            add_comment(uow, sam.id, assembly.id, text)

    def test_cannot_reply_to_another_projects_entry(self, uow, assembly):
        other = Assembly(title="Transport")
        uow.assemblies.add(other)
        sam, lee = _member(uow, assembly), _member(uow, other, name="Lee")
        theirs = add_comment(uow, lee.id, other.id, "Hello")
        with pytest.raises(ActivityLogEntryNotFoundError):
            add_comment(uow, sam.id, assembly.id, "Hello", in_reply_to=theirs.id)

    @pytest.mark.parametrize("role", [AssemblyRole.READ_ONLY, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA])
    def test_read_only_may_not_comment(self, uow, assembly, role):
        with pytest.raises(InsufficientPermissions):
            add_comment(uow, _member(uow, assembly, role).id, assembly.id, "Hello")

    def test_not_on_an_archived_project(self, uow, assembly):
        sam = _member(uow, assembly)
        assembly.archive()
        with pytest.raises(ProjectArchived):
            add_comment(uow, sam.id, assembly.id, "Hello")


class TestRedactComment:
    def test_blanks_the_text_and_records_who_and_why(self, uow, assembly):
        sam = _member(uow, assembly)
        comment = add_comment(uow, sam.id, assembly.id, "Jo rang")
        assembly.archive()

        redact_comment(uow, sam.id, assembly.id, comment.id, "names someone")

        redaction, redacted = list_activity(uow, sam.id, assembly.id).items
        assert (redacted.comment_text, redacted.is_redacted) == ("", True)
        assert redaction.sentence == "Sam removed the text of a comment"
        assert (redaction.subject_id, redaction.comment_text) == (comment.id, "names someone")
        assert all(entry.personal_data for entry in uow.activity_log.all())

    def test_needs_text_to_remove_and_a_reason(self, uow, assembly):
        sam = _member(uow, assembly)
        comment = add_comment(uow, sam.id, assembly.id, "Jo rang")
        with pytest.raises(ActivityCommentError):
            redact_comment(uow, sam.id, assembly.id, comment.id, " ")
        redact_comment(uow, sam.id, assembly.id, comment.id, "names someone")
        with pytest.raises(ActivityCommentError):
            redact_comment(uow, sam.id, assembly.id, comment.id, "again")

    def test_a_confirmation_caller_may_not(self, uow, assembly):
        sam = _member(uow, assembly)
        caller = _member(uow, assembly, AssemblyRole.CONFIRMATION_CALLER, "Lee")
        comment = add_comment(uow, sam.id, assembly.id, "Jo rang")
        with pytest.raises(InsufficientPermissions):
            redact_comment(uow, caller.id, assembly.id, comment.id, "names someone")
