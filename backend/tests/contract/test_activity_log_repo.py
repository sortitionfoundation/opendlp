"""ABOUTME: Contract tests for ActivityLogRepository.
ABOUTME: Each test runs against both fake and SQL backends to verify identical behaviour."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from opendlp.domain.activity_log import ActivityLogEntry, Actor, ActorKind
from opendlp.service_layer.repositories import ActivityCursor, LastActivity

if TYPE_CHECKING:
    from tests.contract.conftest import ContractBackend

NOON = datetime(2026, 12, 1, 12, tzinfo=UTC)


def _add(
    backend: ContractBackend,
    assembly_id: uuid.UUID,
    activity_type: str = "project.archived",
    actor: Actor | None = None,
    **kwargs: Any,
) -> ActivityLogEntry:
    kwargs.setdefault("personal_data", False)
    kwargs.setdefault("occurred_at", NOON)
    entry = ActivityLogEntry(assembly_id, activity_type, actor or Actor.system(), **kwargs)
    backend.repo.add(entry)
    backend.commit()
    return entry


def _list(backend: ContractBackend, assembly_id: uuid.UUID, **kwargs: Any) -> list[ActivityLogEntry]:
    kwargs.setdefault("include_personal_data", True)
    return backend.repo.list_for_assembly(assembly_id, **kwargs)


def test_round_trip(activity_log_backend: ContractBackend) -> None:
    backend = activity_log_backend
    assembly, user = backend.make_assembly(), backend.make_user()
    subject_id = uuid.uuid4()
    first = _add(backend, assembly.id)
    entry = _add(
        backend,
        assembly.id,
        "comment.added",
        Actor.user(user.id),
        subject_id=subject_id,
        details={"count": 3},
        comment_text="Why?",
        in_reply_to=first.id,
        personal_data=True,
    )

    found = backend.repo.get(entry.id)
    assert found is not None
    assert found.actor_kind == "user"
    assert found.actor_user_id == user.id
    assert found.subject_id == subject_id
    assert found.details == {"count": 3}
    assert found.comment_text == "Why?"
    assert found.in_reply_to == first.id
    assert found.occurred_at == NOON
    assert found.personal_data is True
    assert found.seq > first.seq


def test_get_nonexistent_returns_none(activity_log_backend: ContractBackend) -> None:
    assert activity_log_backend.repo.get(uuid.uuid4()) is None


class TestListForAssembly:
    def test_latest_to_happen_comes_first_however_late_it_was_stored(
        self, activity_log_backend: ContractBackend
    ) -> None:
        backend = activity_log_backend
        assembly = backend.make_assembly()
        recent = _add(backend, assembly.id)
        backfilled = _add(backend, assembly.id, occurred_at=NOON - timedelta(days=9))
        assert _list(backend, assembly.id) == [recent, backfilled]

    def test_the_order_stored_settles_a_tie(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        assembly = backend.make_assembly()
        entries = [_add(backend, assembly.id) for _ in range(3)]
        assert _list(backend, assembly.id) == entries[::-1]

    def test_holds_only_that_projects_entries(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        ours, theirs = backend.make_assembly(), backend.make_assembly()
        entry = _add(backend, ours.id)
        _add(backend, theirs.id)
        assert _list(backend, ours.id) == [entry]

    def test_leaves_out_personal_data(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        assembly = backend.make_assembly()
        entry = _add(backend, assembly.id)
        _add(backend, assembly.id, "respondent.edited", personal_data=True)
        assert _list(backend, assembly.id, include_personal_data=False) == [entry]

    def test_filters(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        assembly, user = backend.make_assembly(), backend.make_user()
        subject_id = uuid.uuid4()
        page = _add(backend, assembly.id, "page.closed", subject_id=subject_id)
        by_user = _add(backend, assembly.id, "targets.saved", Actor.user(user.id))
        assert _list(backend, assembly.id, types=["page.closed", "page.opened"]) == [page]
        assert _list(backend, assembly.id, subject_id=subject_id) == [page]
        assert _list(backend, assembly.id, actor_user_id=user.id) == [by_user]

    def test_pages_carry_on_through_a_tie(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        assembly = backend.make_assembly()
        old = _add(backend, assembly.id, occurred_at=NOON - timedelta(hours=1))
        tied = [_add(backend, assembly.id) for _ in range(3)]

        first = _list(backend, assembly.id, limit=2)
        cursor = ActivityCursor(first[-1].occurred_at, first[-1].seq)
        second = _list(backend, assembly.id, limit=2, before=cursor)

        assert first == [tied[2], tied[1]]
        assert second == [tied[0], old]


class TestExists:
    def test_by_type_and_subject(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        assembly = backend.make_assembly()
        page_id = uuid.uuid4()
        _add(backend, assembly.id, "page.published", subject_id=page_id)

        def exists(activity_type: str, **kwargs: Any) -> bool:
            return backend.repo.exists(assembly.id, activity_type, include_personal_data=False, **kwargs)

        assert exists("page.published")
        assert exists("page.published", subject_id=page_id)
        assert not exists("page.published", subject_id=uuid.uuid4())
        assert not exists("page.closed")

    def test_personal_data_only_when_asked_for(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, "respondent.deleted", personal_data=True)
        assert backend.repo.exists(assembly.id, "respondent.deleted", include_personal_data=True)
        assert not backend.repo.exists(assembly.id, "respondent.deleted", include_personal_data=False)


class TestLastActivity:
    def test_latest_by_those_actors_in_each_project(self, activity_log_backend: ContractBackend) -> None:
        backend = activity_log_backend
        busy, quiet, empty = (backend.make_assembly() for _ in range(3))
        user = backend.make_user()
        _add(backend, busy.id, actor=Actor.user(None), occurred_at=NOON - timedelta(days=2))
        _add(backend, busy.id, actor=Actor.user(user.id), occurred_at=NOON - timedelta(days=1))
        _add(backend, busy.id, actor=Actor.system())
        _add(backend, quiet.id, actor=Actor.system())

        found = backend.repo.last_activity([busy.id, quiet.id, empty.id], [ActorKind.USER])
        assert found == {busy.id: LastActivity(NOON - timedelta(days=1), "user", user.id)}

        found = backend.repo.last_activity([busy.id, quiet.id], [ActorKind.USER, ActorKind.SYSTEM])
        assert {assembly_id: last.occurred_at for assembly_id, last in found.items()} == {
            busy.id: NOON,
            quiet.id: NOON,
        }

    def test_of_no_projects_is_empty(self, activity_log_backend: ContractBackend) -> None:
        assert activity_log_backend.repo.last_activity([], [ActorKind.USER]) == {}
