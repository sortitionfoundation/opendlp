"""ABOUTME: Unit tests for respondent service layer functions
ABOUTME: Uses FakeUnitOfWork to test service-level behaviour without a database"""

import uuid
from datetime import UTC, datetime

import pytest

from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.permissions import PROJECT_ROLE_GRANTS, ProjectPermission
from opendlp.domain.respondent_field_schema import (
    ChoiceOption,
    DerivationType,
    FieldType,
    RespondentFieldDefinition,
    RespondentFieldMappingEntry,
)
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import (
    ALLOWED_SELECTION_STATUS_TRANSITIONS,
    AssemblyRole,
    GlobalRole,
    RespondentAction,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.service_layer import respondent_service
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    InsufficientPermissions,
    RespondentNotFoundError,
    UserNotFoundError,
)
from opendlp.service_layer.tabular_data import TabularDataError
from tests.fakes import FakeUnitOfWork


def _seed(uow: FakeUnitOfWork, *, global_role: GlobalRole = GlobalRole.ADMIN) -> tuple[User, Assembly, Respondent]:
    user = User(email="admin@example.com", global_role=global_role, password_hash="hash")
    uow.users.add(user)

    assembly = Assembly(title="Test Assembly")
    uow.assemblies.add(assembly)

    respondent = Respondent(assembly_id=assembly.id, external_id="R001", email="alice@example.com")
    uow.respondents.add(respondent)

    return user, assembly, respondent


class TestGetRespondent:
    def test_returns_respondent_for_admin(self, uow):
        user, assembly, respondent = _seed(uow)

        result = respondent_service.get_respondent(uow, user.id, assembly.id, respondent.id)

        assert result.id == respondent.id
        assert result.external_id == "R001"
        assert result.email == "alice@example.com"

    def test_returns_detached_copy(self, uow):
        user, assembly, respondent = _seed(uow)

        result = respondent_service.get_respondent(uow, user.id, assembly.id, respondent.id)

        assert result is not respondent

    def test_raises_when_user_missing(self, uow):
        _, assembly, respondent = _seed(uow)

        with pytest.raises(UserNotFoundError):
            respondent_service.get_respondent(uow, uuid.uuid4(), assembly.id, respondent.id)

    def test_raises_when_assembly_missing(self, uow):
        user, _, respondent = _seed(uow)

        with pytest.raises(AssemblyNotFoundError):
            respondent_service.get_respondent(uow, user.id, uuid.uuid4(), respondent.id)

    def test_raises_when_user_lacks_permission(self, uow):
        _, assembly, respondent = _seed(uow)
        outsider = User(email="outsider@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(outsider)

        with pytest.raises(InsufficientPermissions):
            respondent_service.get_respondent(uow, outsider.id, assembly.id, respondent.id)

    def test_raises_when_respondent_missing(self, uow):
        user, assembly, _ = _seed(uow)

        with pytest.raises(RespondentNotFoundError):
            respondent_service.get_respondent(uow, user.id, assembly.id, uuid.uuid4())

    def test_raises_when_respondent_belongs_to_other_assembly(self, uow):
        user, assembly, _ = _seed(uow)
        other_assembly = Assembly(title="Other")
        uow.assemblies.add(other_assembly)
        other_respondent = Respondent(assembly_id=other_assembly.id, external_id="R-OTHER")
        uow.respondents.add(other_respondent)

        with pytest.raises(RespondentNotFoundError):
            respondent_service.get_respondent(uow, user.id, assembly.id, other_respondent.id)


def _make_assembly_manager(uow: FakeUnitOfWork, assembly: Assembly) -> User:
    user = User(email=f"manager-{uuid.uuid4().hex[:6]}@example.com", global_role=GlobalRole.USER, password_hash="h")
    user.assembly_roles.append(
        UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)
    )
    uow.users.add(user)
    return user


def _make_confirmation_caller(uow: FakeUnitOfWork, assembly: Assembly) -> User:
    user = User(email=f"caller-{uuid.uuid4().hex[:6]}@example.com", global_role=GlobalRole.USER, password_hash="h")
    user.assembly_roles.append(
        UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.CONFIRMATION_CALLER)
    )
    uow.users.add(user)
    return user


class TestDeleteRespondent:
    def test_admin_can_delete(self, uow):
        user, assembly, respondent = _seed(uow)

        respondent_service.delete_respondent(uow, user.id, assembly.id, respondent.id, comment="gdpr request")

        assert respondent.selection_status == RespondentStatus.DELETED
        assert respondent.email == ""
        assert len(respondent.comments) == 1
        assert respondent.comments[0].text == "gdpr request"
        assert respondent.comments[0].author_id == user.id
        assert respondent.comments[0].action is RespondentAction.DELETE

    def test_organiser_without_a_role_cannot_delete(self, uow):
        """Creating assemblies does not grant access to someone else's respondents."""
        user, assembly, respondent = _seed(uow, global_role=GlobalRole.ORGANISER)

        with pytest.raises(InsufficientPermissions):
            respondent_service.delete_respondent(uow, user.id, assembly.id, respondent.id, comment="gdpr request")

    def test_assembly_manager_can_delete(self, uow):
        _, assembly, respondent = _seed(uow, global_role=GlobalRole.USER)
        manager = _make_assembly_manager(uow, assembly)

        respondent_service.delete_respondent(uow, manager.id, assembly.id, respondent.id, comment="gdpr request")

        assert respondent.selection_status == RespondentStatus.DELETED

    def test_confirmation_caller_cannot_delete(self, uow):
        _, assembly, respondent = _seed(uow, global_role=GlobalRole.USER)
        caller = _make_confirmation_caller(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            respondent_service.delete_respondent(uow, caller.id, assembly.id, respondent.id, comment="gdpr request")
        assert respondent.selection_status == RespondentStatus.POOL

    def test_unrelated_user_cannot_delete(self, uow):
        _, assembly, respondent = _seed(uow, global_role=GlobalRole.USER)
        outsider = User(email="outsider@example.com", global_role=GlobalRole.USER, password_hash="h")
        uow.users.add(outsider)

        with pytest.raises(InsufficientPermissions):
            respondent_service.delete_respondent(uow, outsider.id, assembly.id, respondent.id, comment="gdpr request")

    def test_empty_comment_rejected(self, uow):
        user, assembly, respondent = _seed(uow)

        with pytest.raises(ValueError, match="comment is required"):
            respondent_service.delete_respondent(uow, user.id, assembly.id, respondent.id, comment="")
        assert respondent.selection_status == RespondentStatus.POOL

    def test_whitespace_comment_rejected(self, uow):
        user, assembly, respondent = _seed(uow)

        with pytest.raises(ValueError, match="comment is required"):
            respondent_service.delete_respondent(uow, user.id, assembly.id, respondent.id, comment="   ")

    def test_raises_when_respondent_in_other_assembly(self, uow):
        user, assembly, _ = _seed(uow)
        other = Assembly(title="Other")
        uow.assemblies.add(other)
        other_respondent = Respondent(assembly_id=other.id, external_id="R-X")
        uow.respondents.add(other_respondent)

        with pytest.raises(RespondentNotFoundError):
            respondent_service.delete_respondent(uow, user.id, assembly.id, other_respondent.id, comment="hi")

    def test_raises_when_respondent_missing(self, uow):
        user, assembly, _ = _seed(uow)

        with pytest.raises(RespondentNotFoundError):
            respondent_service.delete_respondent(uow, user.id, assembly.id, uuid.uuid4(), comment="hi")

    def test_raises_when_user_missing(self, uow):
        _, assembly, respondent = _seed(uow)

        with pytest.raises(UserNotFoundError):
            respondent_service.delete_respondent(uow, uuid.uuid4(), assembly.id, respondent.id, comment="hi")

    def test_raises_when_assembly_missing(self, uow):
        user, _, respondent = _seed(uow)

        with pytest.raises(AssemblyNotFoundError):
            respondent_service.delete_respondent(uow, user.id, uuid.uuid4(), respondent.id, comment="hi")


class TestAddRespondentComment:
    def test_manager_can_add_comment(self, uow):
        _, assembly, respondent = _seed(uow, global_role=GlobalRole.USER)
        manager = _make_assembly_manager(uow, assembly)

        respondent_service.add_respondent_comment(uow, manager.id, assembly.id, respondent.id, text="followed up")

        assert len(respondent.comments) == 1
        assert respondent.comments[0].text == "followed up"
        assert respondent.comments[0].action is RespondentAction.NONE
        assert respondent.comments[0].author_id == manager.id

    def test_confirmation_caller_can_add_comment(self, uow):
        """Callers talk to respondents, so may note what was said."""
        _, assembly, respondent = _seed(uow, global_role=GlobalRole.USER)
        caller = _make_confirmation_caller(uow, assembly)

        respondent_service.add_respondent_comment(uow, caller.id, assembly.id, respondent.id, text="call back Tuesday")

        assert [(c.text, c.author_id) for c in respondent.comments] == [("call back Tuesday", caller.id)]

    def test_read_only_cannot_add_comment(self, uow):
        _, assembly, respondent = _seed(uow, global_role=GlobalRole.USER)
        viewer = User(email="viewer@example.com", global_role=GlobalRole.USER, password_hash="h")
        viewer.assembly_roles.append(
            UserAssemblyRole(user_id=viewer.id, assembly_id=assembly.id, role=AssemblyRole.READ_ONLY)
        )
        uow.users.add(viewer)

        with pytest.raises(InsufficientPermissions):
            respondent_service.add_respondent_comment(uow, viewer.id, assembly.id, respondent.id, text="note")

        assert respondent.comments == []

    def test_empty_text_rejected(self, uow):
        user, assembly, respondent = _seed(uow)

        with pytest.raises(ValueError, match="Comment text is required"):
            respondent_service.add_respondent_comment(uow, user.id, assembly.id, respondent.id, text="")


class TestGetRespondentsIncludeDeleted:
    def test_excludes_deleted_by_default(self, uow):
        user, assembly, live = _seed(uow)
        dead = Respondent(
            assembly_id=assembly.id,
            external_id="R-DEAD",
            selection_status=RespondentStatus.DELETED,
        )
        uow.respondents.add(dead)

        results = respondent_service.get_respondents_for_assembly(uow, user.id, assembly.id)
        assert {r.id for r in results} == {live.id}

    def test_includes_deleted_when_requested(self, uow):
        user, assembly, live = _seed(uow)
        dead = Respondent(
            assembly_id=assembly.id,
            external_id="R-DEAD",
            selection_status=RespondentStatus.DELETED,
        )
        uow.respondents.add(dead)

        results = respondent_service.get_respondents_for_assembly(uow, user.id, assembly.id, include_deleted=True)
        assert {r.id for r in results} == {live.id, dead.id}


class TestGetRespondentWithCommentAuthors:
    def test_returns_detached_respondent_and_authors(self, uow):
        user, assembly, respondent = _seed(uow)
        other_author = User(email="author2@example.com", global_role=GlobalRole.USER, password_hash="h")
        uow.users.add(other_author)

        respondent.add_comment("note by admin", user.id)
        respondent.add_comment("note by other", other_author.id)

        fetched, authors = respondent_service.get_respondent_with_comment_authors(
            uow, user.id, assembly.id, respondent.id
        )

        assert fetched.id == respondent.id
        assert fetched is not respondent  # detached copy
        assert set(authors.keys()) == {user.id, other_author.id}
        assert authors[user.id].email == "admin@example.com"
        assert authors[other_author.id].email == "author2@example.com"

    def test_returns_empty_authors_when_no_comments(self, uow):
        user, assembly, respondent = _seed(uow)

        fetched, authors = respondent_service.get_respondent_with_comment_authors(
            uow, user.id, assembly.id, respondent.id
        )

        assert fetched.id == respondent.id
        assert authors == {}

    def test_skips_unknown_authors(self, uow):
        user, assembly, respondent = _seed(uow)
        missing_author_id = uuid.uuid4()
        # Manually append a comment authored by a user that no longer exists
        respondent.add_comment("ghost", missing_author_id)

        fetched, authors = respondent_service.get_respondent_with_comment_authors(
            uow, user.id, assembly.id, respondent.id
        )

        assert fetched.id == respondent.id
        assert missing_author_id not in authors

    def test_deduplicates_author_lookups(self, uow):
        """Multiple comments by the same author should only produce one dict entry."""
        user, assembly, respondent = _seed(uow)

        respondent.add_comment("one", user.id)
        respondent.add_comment("two", user.id)
        respondent.add_comment("three", user.id)

        _, authors = respondent_service.get_respondent_with_comment_authors(uow, user.id, assembly.id, respondent.id)

        assert list(authors.keys()) == [user.id]

    def test_raises_when_user_missing(self, uow):
        _, assembly, respondent = _seed(uow)

        with pytest.raises(UserNotFoundError):
            respondent_service.get_respondent_with_comment_authors(uow, uuid.uuid4(), assembly.id, respondent.id)

    def test_raises_when_assembly_missing(self, uow):
        user, _, respondent = _seed(uow)

        with pytest.raises(AssemblyNotFoundError):
            respondent_service.get_respondent_with_comment_authors(uow, user.id, uuid.uuid4(), respondent.id)

    def test_raises_when_user_lacks_permission(self, uow):
        _, assembly, respondent = _seed(uow)
        outsider = User(email="outsider@example.com", global_role=GlobalRole.USER, password_hash="h")
        uow.users.add(outsider)

        with pytest.raises(InsufficientPermissions):
            respondent_service.get_respondent_with_comment_authors(uow, outsider.id, assembly.id, respondent.id)

    def test_raises_when_respondent_in_other_assembly(self, uow):
        user, assembly, _ = _seed(uow)
        other = Assembly(title="Other")
        uow.assemblies.add(other)
        other_respondent = Respondent(assembly_id=other.id, external_id="R-X")
        uow.respondents.add(other_respondent)

        with pytest.raises(RespondentNotFoundError):
            respondent_service.get_respondent_with_comment_authors(uow, user.id, assembly.id, other_respondent.id)


class TestGetRespondentsForAssemblyPaginated:
    def test_returns_paginated_respondents(self, uow):
        user, assembly, _ = _seed(uow)
        # Add more respondents (seed already adds one)
        for i in range(4):
            uow.respondents.add(Respondent(assembly_id=assembly.id, external_id=f"R{i:03d}"))

        results, total_count = respondent_service.get_respondents_for_assembly_paginated(
            uow, user.id, assembly.id, page=1, per_page=2
        )

        assert len(results) == 2
        assert total_count == 5  # 1 from seed + 4 added

    def test_returns_detached_copies(self, uow):
        user, assembly, respondent = _seed(uow)

        results, _ = respondent_service.get_respondents_for_assembly_paginated(
            uow, user.id, assembly.id, page=1, per_page=10
        )

        assert results[0] is not respondent

    def test_filters_by_status(self, uow):
        user, assembly, _ = _seed(uow)  # seed adds one POOL respondent
        # Add a SELECTED respondent
        selected = Respondent(
            assembly_id=assembly.id, external_id="R-SELECTED", selection_status=RespondentStatus.SELECTED
        )
        uow.respondents.add(selected)

        results, total_count = respondent_service.get_respondents_for_assembly_paginated(
            uow, user.id, assembly.id, page=1, per_page=10, status=RespondentStatus.SELECTED
        )

        assert len(results) == 1
        assert total_count == 1
        assert results[0].selection_status == RespondentStatus.SELECTED

    def test_leaves_out_deleted_respondents_without_a_status_filter(self, uow):
        user, assembly, _ = _seed(uow)  # seed adds one POOL respondent
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R-GONE", selection_status=RespondentStatus.DELETED)
        )
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R-TEST", selection_status=RespondentStatus.TEST_SUBMISSION)
        )

        results, total_count = respondent_service.get_respondents_for_assembly_paginated(
            uow, user.id, assembly.id, page=1, per_page=10
        )

        assert total_count == 2
        assert {r.external_id for r in results} == {"R001", "R-TEST"}

    def test_returns_deleted_respondents_when_filtered_to_deleted(self, uow):
        user, assembly, _ = _seed(uow)
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R-GONE", selection_status=RespondentStatus.DELETED)
        )

        results, total_count = respondent_service.get_respondents_for_assembly_paginated(
            uow, user.id, assembly.id, page=1, per_page=10, status=RespondentStatus.DELETED
        )

        assert total_count == 1
        assert results[0].external_id == "R-GONE"

    def test_filters_by_selection_run(self, uow):
        user, assembly, _ = _seed(uow)
        run_id = uuid.uuid4()
        uow.respondents.add(
            Respondent(
                assembly_id=assembly.id,
                external_id="R-ROUND",
                selection_status=RespondentStatus.SELECTED,
                selection_run_id=run_id,
            )
        )
        uow.respondents.add(
            Respondent(
                assembly_id=assembly.id,
                external_id="R-OTHER",
                selection_status=RespondentStatus.SELECTED,
                selection_run_id=uuid.uuid4(),
            )
        )

        results, total_count = respondent_service.get_respondents_for_assembly_paginated(
            uow, user.id, assembly.id, page=1, per_page=10, selection_run_id=run_id
        )

        assert total_count == 1
        assert results[0].external_id == "R-ROUND"


class TestGetSelectionRounds:
    def test_names_and_counts_the_runs_respondents_are_selected_in(self, uow):
        _, assembly, _ = _seed(uow)
        initial = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            created_at=datetime(2026, 3, 1, tzinfo=UTC),
        )
        replacement = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
            created_at=datetime(2026, 3, 2, tzinfo=UTC),
        )
        uow.selection_run_records.add(initial)
        uow.selection_run_records.add(replacement)
        for i, run in enumerate([initial, initial, replacement]):
            uow.respondents.add(
                Respondent(
                    assembly_id=assembly.id,
                    external_id=f"S{i}",
                    selection_status=RespondentStatus.SELECTED,
                    selection_run_id=run.task_id,
                )
            )

        rounds = respondent_service.get_selection_rounds(uow, assembly.id)

        assert [(r.run_id, r.name, r.count) for r in rounds] == [
            (initial.task_id, "Initial selection", 2),
            (replacement.task_id, "Replacement selection (round 1)", 1),
        ]

    def test_no_one_selected_gives_no_rounds(self, uow):
        _, assembly, _ = _seed(uow)

        assert respondent_service.get_selection_rounds(uow, assembly.id) == []


class TestGetSelectionRoundName:
    def _runs(self, uow, assembly_id):
        initial = SelectionRunRecord(
            assembly_id=assembly_id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            created_at=datetime(2026, 3, 1, tzinfo=UTC),
        )
        replacements = [
            SelectionRunRecord(
                assembly_id=assembly_id,
                task_id=uuid.uuid4(),
                status=SelectionRunStatus.COMPLETED,
                task_type=SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
                created_at=datetime(2026, 3, day, tzinfo=UTC),
            )
            for day in (2, 3)
        ]
        for run in [initial, *replacements]:
            uow.selection_run_records.add(run)
        return initial, replacements

    def test_no_run_has_no_name(self, uow):
        _, assembly, _ = _seed(uow)

        assert respondent_service.get_selection_round_name(uow, assembly.id, None) is None

    def test_names_the_initial_selection(self, uow):
        _, assembly, _ = _seed(uow)
        initial, _ = self._runs(uow, assembly.id)

        assert respondent_service.get_selection_round_name(uow, assembly.id, initial.task_id) == "Initial selection"

    def test_names_a_replacement_round_by_its_number(self, uow):
        _, assembly, _ = _seed(uow)
        _, replacements = self._runs(uow, assembly.id)

        name = respondent_service.get_selection_round_name(uow, assembly.id, replacements[1].task_id)

        assert name == "Replacement selection (round 2)"

    def test_a_run_missing_from_the_history_is_unknown(self, uow):
        _, assembly, _ = _seed(uow)
        self._runs(uow, assembly.id)

        assert respondent_service.get_selection_round_name(uow, assembly.id, uuid.uuid4()) == "Unknown selection"

    def test_names_every_run_at_once(self, uow):
        # For a page that names several runs, such as a respondent's activity.
        _, assembly, _ = _seed(uow)
        initial, replacements = self._runs(uow, assembly.id)

        names = respondent_service.get_selection_run_names(uow, assembly.id)

        assert names == {
            initial.task_id: "Initial selection",
            replacements[0].task_id: "Replacement selection (round 1)",
            replacements[1].task_id: "Replacement selection (round 2)",
        }


class TestCreateRespondentEmitsCreateComment:
    def test_manual_create_records_create_comment(self, uow):
        user, assembly, _ = _seed(uow)

        resp = respondent_service.create_respondent(
            uow,
            user.id,
            assembly.id,
            external_id="MANUAL-1",
            attributes={"Gender": "Female"},
        )

        create_comments = [c for c in resp.comments if c.action is RespondentAction.CREATE]
        assert len(create_comments) == 1
        assert "manual entry" in create_comments[0].text
        assert create_comments[0].author_id == user.id

    def test_csv_import_records_create_comment_per_row_with_filename(self, uow):
        user, assembly, _ = _seed(uow)
        csv_content = "external_id,Gender\nCSV-1,Female\nCSV-2,Male\n"

        respondents, _errors, _id_col = respondent_service.import_respondents_from_csv(
            uow,
            user.id,
            assembly.id,
            csv_content,
            filename="people.csv",
        )

        assert len(respondents) == 2
        for r in respondents:
            create_comments = [c for c in r.comments if c.action is RespondentAction.CREATE]
            assert len(create_comments) == 1
            assert "CSV import" in create_comments[0].text
            assert "people.csv" in create_comments[0].text
            assert create_comments[0].author_id == user.id


class TestStatusTransitionsOpenTo:
    """The moves a page offers are the moves transition_respondent_status would allow."""

    def test_recording_confirmations_offers_no_move_into_or_out_of_the_pool(self):
        perms = frozenset({ProjectPermission.RECORD_CONFIRMATIONS})

        assert respondent_service.status_transitions_open_to(perms, RespondentStatus.SELECTED) == [
            RespondentStatus.CONFIRMED,
            RespondentStatus.WITHDRAWN,
        ]
        assert respondent_service.status_transitions_open_to(perms, RespondentStatus.POOL) == []

    def test_running_selection_offers_the_pool_moves(self):
        perms = frozenset({ProjectPermission.RUN_SELECTION})

        assert respondent_service.status_transitions_open_to(perms, RespondentStatus.SELECTED) == [
            RespondentStatus.POOL
        ]

    def test_holding_both_offers_every_allowed_move(self):
        perms = frozenset({ProjectPermission.RUN_SELECTION, ProjectPermission.RECORD_CONFIRMATIONS})

        for status, moves in ALLOWED_SELECTION_STATUS_TRANSITIONS.items():
            assert respondent_service.status_transitions_open_to(perms, status) == moves

    def test_a_caller_is_refused_none_of_the_moves_offered(self, uow):
        """Each offered move goes through: the offer and the check agree."""
        _, assembly, respondent = _seed(uow)
        respondent.selection_status = RespondentStatus.SELECTED
        caller = _make_confirmation_caller(uow, assembly)
        perms = frozenset(PROJECT_ROLE_GRANTS[AssemblyRole.CONFIRMATION_CALLER])

        for new_status in respondent_service.status_transitions_open_to(perms, RespondentStatus.SELECTED):
            respondent.selection_status = RespondentStatus.SELECTED
            respondent_service.transition_respondent_status(
                uow, caller.id, assembly.id, respondent.id, new_status, comment="Called"
            )


class TestImportRespondentsFromRows:
    # Row-to-Respondent mapping (attributes, flags, internal columns, comment) is
    # covered directly in TestRespondentFromRow. These tests cover the
    # orchestration: id-column resolution, deduplication, and permissions.
    def test_auto_detects_id_column_from_first_column(self, uow):
        user, assembly, _ = _seed(uow)
        headers = ["person_id", "Gender"]
        rows = [{"person_id": "ROW-1", "Gender": "Female"}, {"person_id": "ROW-2", "Gender": "Male"}]

        respondents, errors, id_col = respondent_service.import_respondents_from_rows(
            uow, user.id, assembly.id, headers, rows
        )

        assert errors == []
        assert id_col == "person_id"
        assert {r.external_id for r in respondents} == {"ROW-1", "ROW-2"}

    def test_skips_empty_and_duplicate_ids(self, uow):
        user, assembly, _ = _seed(uow)
        headers = ["external_id", "Gender"]
        rows = [
            {"external_id": "R1", "Gender": "Female"},
            {"external_id": "  ", "Gender": "Male"},  # empty id → skipped
            {"external_id": "R1", "Gender": "Other"},  # duplicate within import → skipped
        ]

        respondents, errors, _id = respondent_service.import_respondents_from_rows(
            uow, user.id, assembly.id, headers, rows
        )

        assert [r.external_id for r in respondents] == ["R1"]
        assert len(errors) == 2
        # Errors carry the file line number (header is line 1, so data starts at 2).
        assert any(e.startswith("Row 3:") and "empty" in e for e in errors)
        assert any(e.startswith("Row 4:") and "duplicate" in e.lower() for e in errors)

    def test_empty_headers_raise(self, uow):
        user, assembly, _ = _seed(uow)
        with pytest.raises(TabularDataError) as exc_info:
            respondent_service.import_respondents_from_rows(uow, user.id, assembly.id, [], [])

        assert exc_info.value.user_msg() == "The file is empty or has no header row."

    def test_a_missing_id_column_names_the_columns(self, uow):
        user, assembly, _ = _seed(uow)
        with pytest.raises(TabularDataError) as exc_info:
            respondent_service.import_respondents_from_rows(
                uow, user.id, assembly.id, ["id", "age"], [{"id": "R1", "age": "30"}], id_column="ref"
            )

        assert "no column called 'ref'" in exc_info.value.user_msg()

    def test_requires_manage_permission(self, uow):
        user = User(email="plain@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(user)
        assembly = Assembly(title="Locked")
        uow.assemblies.add(assembly)
        with pytest.raises(InsufficientPermissions):
            respondent_service.import_respondents_from_rows(
                uow, user.id, assembly.id, ["external_id"], [{"external_id": "R1"}]
            )


class TestImportReplacingExisting:
    """Replacing deletes every respondent already there, so it needs DELETE_RESPONDENTS as well as ADD_RESPONDENTS."""

    @pytest.fixture
    def adder(self, uow, monkeypatch) -> tuple[User, Assembly]:
        """A caller who may also add respondents, but not delete them - a role no one holds today."""
        caller_grants = PROJECT_ROLE_GRANTS[AssemblyRole.CONFIRMATION_CALLER]
        monkeypatch.setitem(
            PROJECT_ROLE_GRANTS, AssemblyRole.CONFIRMATION_CALLER, caller_grants | {ProjectPermission.ADD_RESPONDENTS}
        )
        _, assembly, _ = _seed(uow)
        return _make_confirmation_caller(uow, assembly), assembly

    def test_adding_without_replacing_needs_only_add(self, uow, adder):
        user, assembly = adder

        respondents, _, _ = respondent_service.import_respondents_from_rows(
            uow, user.id, assembly.id, ["external_id"], [{"external_id": "R2"}]
        )

        assert [r.external_id for r in respondents] == ["R2"]

    def test_replacing_is_refused_without_delete(self, uow, adder):
        user, assembly = adder

        with pytest.raises(InsufficientPermissions):
            respondent_service.import_respondents_from_rows(
                uow, user.id, assembly.id, ["external_id"], [{"external_id": "R2"}], replace_existing=True
            )

        assert [r.external_id for r in uow.fake_respondents.get_by_assembly_id(assembly.id)] == ["R001"]

    def test_replacing_from_csv_is_refused_without_delete(self, uow, adder):
        user, assembly = adder

        with pytest.raises(InsufficientPermissions):
            respondent_service.import_respondents_from_csv(
                uow, user.id, assembly.id, "external_id\nR2\n", replace_existing=True
            )

    def test_a_manager_may_replace(self, uow):
        _, assembly, _ = _seed(uow)
        manager = _make_assembly_manager(uow, assembly)

        respondent_service.import_respondents_from_rows(
            uow, manager.id, assembly.id, ["external_id"], [{"external_id": "R2"}], replace_existing=True
        )

        assert [r.external_id for r in uow.fake_respondents.get_by_assembly_id(assembly.id)] == ["R2"]


class TestImportRespondentsFromCsv:
    def test_checks_permission_before_examining_the_file(self, uow):
        user = User(email="plain@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(user)
        assembly = Assembly(title="Locked")
        uow.assemblies.add(assembly)
        # An unnamed column with data in it would be a TabularDataError.
        with pytest.raises(InsufficientPermissions):
            respondent_service.import_respondents_from_csv(uow, user.id, assembly.id, "id,\nR1,note\n")

    def test_checks_the_assembly_exists_before_examining_the_file(self, uow):
        user, _, _ = _seed(uow)
        with pytest.raises(AssemblyNotFoundError):
            respondent_service.import_respondents_from_csv(uow, user.id, uuid.uuid4(), "id,\nR1,note\n")


class TestImportSkipsInternalColumns:
    # That the internal columns are discarded from attributes is covered by
    # TestRespondentFromRow.test_discards_internal_columns. This test covers the
    # import-level behaviour: the columns are reported to the organiser, and a
    # re-imported (previously exported) row lands back in POOL.
    def test_internal_columns_are_reported_and_reset_to_pool(self, uow):
        user, assembly, _ = _seed(uow)
        headers = ["external_id", "Gender", "selection_status", "source_type", "selection_run_id"]
        rows = [
            {
                "external_id": "R1",
                "Gender": "Female",
                "selection_status": "SELECTED",
                "source_type": "CSV_IMPORT",
                "selection_run_id": "abc",
            }
        ]

        respondents, errors, _id = respondent_service.import_respondents_from_rows(
            uow, user.id, assembly.id, headers, rows
        )

        # A new record imported afresh keeps the default POOL status, even though
        # the row said SELECTED.
        assert respondents[0].selection_status == RespondentStatus.POOL
        # The skipped columns are reported so the organiser knows they were ignored.
        assert any("selection_status" in e for e in errors)


class TestRespondentFromRow:
    def test_maps_id_column_and_attributes(self):
        row = {"external_id": "R1", "Gender": "Female", "Age": "42"}
        respondent = respondent_service.respondent_from_row(uuid.uuid4(), uuid.uuid4(), row, "R1", "external_id")
        assert respondent.external_id == "R1"
        assert respondent.attributes == {"Gender": "Female", "Age": "42"}

    def test_extracts_boolean_flags_and_email(self):
        row = {
            "external_id": "R1",
            "email": "a@b.com",
            "consent": "true",
            "eligible": "true",
            "can_attend": "false",
            "stay_on_db": "true",
        }
        respondent = respondent_service.respondent_from_row(uuid.uuid4(), uuid.uuid4(), row, "R1", "external_id")
        assert respondent.email == "a@b.com"
        assert respondent.consent is True
        assert respondent.eligible is True
        assert respondent.can_attend is False
        assert respondent.stay_on_db is True
        # The lifted fields must not linger in attributes.
        for key in ("email", "consent", "eligible", "can_attend", "stay_on_db"):
            assert key not in respondent.attributes

    def test_missing_flags_are_none(self):
        respondent = respondent_service.respondent_from_row(
            uuid.uuid4(), uuid.uuid4(), {"external_id": "R1"}, "R1", "external_id"
        )
        assert respondent.consent is None
        assert respondent.eligible is None
        assert respondent.can_attend is None
        assert respondent.stay_on_db is None

    def test_discards_internal_columns(self):
        row = {"external_id": "R1", "Gender": "Female", "selection_status": "SELECTED", "source_type": "CSV_IMPORT"}
        respondent = respondent_service.respondent_from_row(uuid.uuid4(), uuid.uuid4(), row, "R1", "external_id")
        assert respondent.attributes == {"Gender": "Female"}

    def test_adds_create_comment_with_filename(self):
        user_id = uuid.uuid4()
        respondent = respondent_service.respondent_from_row(
            uuid.uuid4(), user_id, {"external_id": "R1"}, "R1", "external_id", filename="people.csv"
        )
        create_comments = [c for c in respondent.comments if c.action == RespondentAction.CREATE]
        assert len(create_comments) == 1
        assert "people.csv" in create_comments[0].text
        assert create_comments[0].author_id == user_id


class TestDerivationOnWritePaths:
    """The create, import and update paths all run apply_derivations."""

    def _add_dob_and_bracket(self, uow, assembly):
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key="date_of_birth",
                label="Date of birth",
                sort_order=10,
                field_type=FieldType.DATE,
            )
        )
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key="age_bracket",
                label="Age bracket",
                sort_order=10,
                is_derived=True,
                derived_from=["date_of_birth"],
                derivation_type=DerivationType.AGE_BRACKET,
                derivation_config={
                    "as_of_date": "2026-05-13",
                    "brackets": [
                        {"from_age": 16, "label": "16-21"},
                        {"from_age": 22, "label": "22-29"},
                        {"from_age": 30, "label": "30-54"},
                        {"from_age": 55, "label": "55+"},
                    ],
                    "fallback": "UNKNOWN",
                },
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="30-54"), ChoiceOption(value="UNKNOWN")],
            )
        )

    def _add_postcode_and_region(self, uow, assembly):
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key="postcode",
                label="Postcode",
                sort_order=10,
                field_type=FieldType.TEXT,
            )
        )
        region = RespondentFieldDefinition(
            assembly_id=assembly.id,
            field_key="region",
            label="Region",
            sort_order=10,
            is_derived=True,
            derived_from=["postcode"],
            derivation_type=DerivationType.LARGE_MAPPING,
            derivation_config={"fallback": "UNKNOWN"},
            field_type=FieldType.CHOICE_RADIO,
            options=[ChoiceOption(value="London"), ChoiceOption(value="UNKNOWN")],
        )
        uow.respondent_field_definitions.add(region)
        uow.respondent_field_mapping_entries.add(
            RespondentFieldMappingEntry(field_id=region.id, lookup_key="SW1A1AA", output_value="London")
        )

    def test_create_respondent_derives(self, uow):
        user, assembly, _ = _seed(uow)
        self._add_dob_and_bracket(uow, assembly)

        created = respondent_service.create_respondent(
            uow, user.id, assembly.id, "R100", {"date_of_birth": "1990-06-15"}
        )

        assert created.attributes["age_bracket"] == "30-54"

    def test_import_derives_via_large_mapping(self, uow):
        user, assembly, _ = _seed(uow)
        self._add_postcode_and_region(uow, assembly)

        respondents, _, _ = respondent_service.import_respondents_from_rows(
            uow,
            user.id,
            assembly.id,
            headers=["ref", "postcode"],
            rows=[
                {"ref": "A1", "postcode": "sw1a 1aa"},
                {"ref": "A2", "postcode": "ZZ99 9ZZ"},
            ],
        )

        by_id = {r.external_id: r for r in respondents}
        assert by_id["A1"].attributes["region"] == "London"
        assert by_id["A2"].attributes["region"] == "UNKNOWN"

    def test_import_notes_when_a_supplied_derived_column_is_overwritten(self, uow):
        user, assembly, _ = _seed(uow)
        self._add_postcode_and_region(uow, assembly)

        respondents, errors, _ = respondent_service.import_respondents_from_rows(
            uow,
            user.id,
            assembly.id,
            headers=["ref", "postcode", "region"],
            rows=[{"ref": "A1", "postcode": "SW1A 1AA", "region": "hand-typed"}],
        )

        assert respondents[0].attributes["region"] == "London"
        assert any(e.startswith("Row 2") and "region" in e for e in errors)

    def test_import_keeps_supplied_derived_value_when_source_is_blank(self, uow):
        user, assembly, _ = _seed(uow)
        self._add_postcode_and_region(uow, assembly)

        respondents, _, _ = respondent_service.import_respondents_from_rows(
            uow,
            user.id,
            assembly.id,
            headers=["ref", "postcode", "region"],
            rows=[{"ref": "A1", "postcode": "", "region": "North"}],
        )

        assert respondents[0].attributes["region"] == "North"

    def test_update_respondent_rederives_after_source_edit(self, uow):
        user, assembly, respondent = _seed(uow)
        self._add_dob_and_bracket(uow, assembly)
        respondent.attributes = {"date_of_birth": "1990-06-15", "age_bracket": "30-54"}

        respondent_service.update_respondent(
            uow,
            user.id,
            assembly.id,
            respondent.id,
            comment="fix a typo in the date of birth",
            attributes={"date_of_birth": "2004-06-15"},
        )

        assert respondent.attributes["age_bracket"] == "16-21"

    def test_update_respondent_falls_back_when_source_edit_cannot_derive(self, uow):
        user, assembly, respondent = _seed(uow)
        self._add_dob_and_bracket(uow, assembly)
        respondent.attributes = {"date_of_birth": "1990-06-15", "age_bracket": "30-54"}

        respondent_service.update_respondent(
            uow,
            user.id,
            assembly.id,
            respondent.id,
            comment="date of birth unknown after all",
            attributes={"date_of_birth": "not a date"},
        )

        assert respondent.attributes["age_bracket"] == "UNKNOWN"

    def test_import_batch_lookup_is_one_query_not_one_per_row(self, uow, monkeypatch):
        user, assembly, _ = _seed(uow)
        self._add_postcode_and_region(uow, assembly)
        calls = []
        original_get_many = uow.respondent_field_mapping_entries.get_many

        def counting_get_many(field_id, lookup_keys):
            calls.append(list(lookup_keys))
            return original_get_many(field_id, lookup_keys)

        monkeypatch.setattr(uow.respondent_field_mapping_entries, "get_many", counting_get_many)

        rows = [{"ref": f"A{i}", "postcode": f"SW{i} {i}AA"} for i in range(50)]
        respondent_service.import_respondents_from_rows(
            uow, user.id, assembly.id, headers=["ref", "postcode"], rows=rows
        )

        assert len(calls) == 1
        assert len(calls[0]) == 50
