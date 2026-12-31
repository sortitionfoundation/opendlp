"""ABOUTME: End-to-end tests that working on a project through its pages fills in its activity log
ABOUTME: Drives real routes over PostgreSQL and reads the log back as a member of the team would"""

import uuid

import pytest

from opendlp.domain.activity_events import RespondentEdited
from opendlp.domain.activity_log import Actor
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole
from opendlp.service_layer.activity_log_service import entry_for, list_activity
from opendlp.service_layer.target_service import create_target_category
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.e2e.helpers import get_csrf_token


@pytest.fixture
def sentences(existing_assembly, postgres_session_factory):
    """Reads the log as a user would, the latest first."""

    def _read(user_id: uuid.UUID) -> list[str]:
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            return [item.sentence for item in list_activity(uow, user_id, existing_assembly.id).items]

    return _read


def test_editing_targets_names_who_did_it_and_what_changed(
    logged_in_admin, admin_user, existing_assembly, postgres_session_factory
):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        category_id = create_target_category(uow, admin_user.id, existing_assembly.id, "Gender").id

    targets_url = f"/backoffice/project/{existing_assembly.id}/targets"
    response = logged_in_admin.post(
        f"{targets_url}/save-all",
        data={"csrf_token": get_csrf_token(logged_in_admin, targets_url), f"cat[{category_id}][name]": "Sex"},
    )

    assert response.status_code == 302
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        (entry,) = uow.activity_log.list_for_assembly(existing_assembly.id, include_personal_data=False, limit=1)
        assert (entry.activity_type, entry.actor_user_id) == ("targets.saved", admin_user.id)
        assert entry.details["changes"] == {"changed": {"Sex": {"name": ["Gender", "Sex"]}}}


def test_downloading_the_respondents_is_logged_though_it_changes_nothing(
    logged_in_admin, admin_user, existing_assembly, postgres_session_factory
):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        uow.respondents.add(Respondent(assembly_id=existing_assembly.id, external_id="R001"))

    assert logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/export").status_code == 200

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        (entry,) = uow.activity_log.list_for_assembly(existing_assembly.id, include_personal_data=False, limit=1)
        assert (entry.activity_type, entry.actor_user_id) == ("export.done", admin_user.id)
        assert "R001" not in str(entry.details)


def test_read_only_without_personal_data_is_not_shown_what_was_done_to_a_respondent(
    admin_user, regular_user, existing_assembly, postgres_session_factory, sentences
):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        uow.user_assembly_roles.add(
            UserAssemblyRole(
                user_id=regular_user.id,
                assembly_id=existing_assembly.id,
                role=AssemblyRole.READ_ONLY_NO_PERSONAL_DATA,
            )
        )
        respondent = Respondent(assembly_id=existing_assembly.id, external_id="R001")
        uow.respondents.add(respondent)
        edited = RespondentEdited(existing_assembly.id, respondent_id=respondent.id, fields=("comments",))
        uow.activity_log.add(entry_for(edited, Actor.user(admin_user.id)))

    about_the_respondent = set(sentences(admin_user.id)) - set(sentences(regular_user.id))
    assert len(about_the_respondent) == 1
    assert "edited" in about_the_respondent.pop()
