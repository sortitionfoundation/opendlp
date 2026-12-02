"""ABOUTME: End-to-end tests that routes and pages ask the right permission
ABOUTME: Signs in as a project member without some permission and checks what is refused, and which controls are shown"""

import pytest

from opendlp.domain.value_objects import AssemblyRole, RespondentStatus, respondent_status_labels
from opendlp.service_layer import respondent_service
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from opendlp.service_layer.user_service import assign_assembly_role


@pytest.fixture
def caller_client(logged_in_user, regular_user, existing_assembly, postgres_session_factory):
    """The regular user, signed in, as a confirmation caller on the existing project."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assign_assembly_role(uow, regular_user.id, existing_assembly.id, AssemblyRole.CONFIRMATION_CALLER)
        uow.commit()
    return logged_in_user


@pytest.fixture
def observer_client(logged_in_user, regular_user, existing_assembly, postgres_session_factory):
    """The regular user, signed in, as Read Only (no personal data) on the existing project."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assign_assembly_role(uow, regular_user.id, existing_assembly.id, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)
        uow.commit()
    return logged_in_user


@pytest.fixture
def respondent_id(postgres_session_factory, admin_user, existing_assembly):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        respondent = respondent_service.create_respondent(
            uow,
            admin_user.id,
            existing_assembly.id,
            "R1",
            {"Gender": "Female"},
            selection_status=RespondentStatus.SELECTED,
        )
        uow.commit()
        return respondent.id


class TestRouteDecorators:
    def test_caller_is_refused_a_selection_route(self, caller_client, existing_assembly):
        """The settings dialog asks RUN_SELECTION, which a caller does not hold."""
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}/data/csv/settings")

        assert response.status_code == 403

    def test_user_is_refused_a_route_needing_a_global_permission(self, logged_in_user):
        """Creating a project asks CREATE_PROJECT, which a plain user does not hold."""
        assert logged_in_user.get("/backoffice/project/new").status_code == 403

    def test_user_is_refused_the_invites_page(self, logged_in_user):
        assert logged_in_user.get("/admin/invites").status_code == 403

    def test_admin_may_open_the_invites_page(self, logged_in_admin):
        assert logged_in_admin.get("/admin/invites").status_code == 200


class TestCallerSeesOnlyWhatTheyMayDo:
    def test_respondent_page_offers_edit_but_not_delete(self, caller_client, existing_assembly, respondent_id):
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}")

        assert response.status_code == 200
        assert f"/respondents/{respondent_id}/edit".encode() in response.data
        assert b"Delete personal data" not in response.data

    def test_respondent_page_offers_only_the_moves_a_caller_may_make(
        self, caller_client, existing_assembly, respondent_id
    ):
        """Moving someone into the pool asks RUN_SELECTION, so a caller is not offered it."""
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}")
        page = response.data.decode()

        assert f"Change to {respondent_status_labels[RespondentStatus.CONFIRMED]}" in page
        assert f"Change to {respondent_status_labels[RespondentStatus.POOL]}" not in page

    def test_edit_page_offers_only_the_moves_a_caller_may_make(self, caller_client, existing_assembly, respondent_id):
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}/edit")
        page = response.data.decode()

        assert response.status_code == 200
        assert f"Change to {respondent_status_labels[RespondentStatus.CONFIRMED]}" in page
        assert f"Change to {respondent_status_labels[RespondentStatus.POOL]}" not in page

    def test_respondents_list_offers_no_export(self, caller_client, existing_assembly, respondent_id):
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}/respondents")

        assert response.status_code == 200
        assert b'data-focus-id="respondents-export"' not in response.data

    def test_details_page_offers_no_archive(self, caller_client, existing_assembly):
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}")

        assert response.status_code == 200
        assert f'/backoffice/project/{existing_assembly.id}/archive"'.encode() not in response.data

    def test_admin_sees_the_controls_a_caller_does_not(self, logged_in_admin, existing_assembly, respondent_id):
        """The same pages, as someone who holds every permission - so the markers above are real."""
        respondent_page = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}")
        details_page = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}")
        respondents_list = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents")

        assert b"Delete personal data" in respondent_page.data
        assert b'data-focus-id="respondents-export"' in respondents_list.data
        assert f'/backoffice/project/{existing_assembly.id}/archive"'.encode() in details_page.data
        assert f"Change to {respondent_status_labels[RespondentStatus.POOL]}".encode() in respondent_page.data


class TestReadOnlyWithoutPersonalData:
    def test_details_page_has_no_respondents_tab(self, observer_client, existing_assembly):
        response = observer_client.get(f"/backoffice/project/{existing_assembly.id}")

        assert response.status_code == 200
        assert f'/backoffice/project/{existing_assembly.id}/respondents"'.encode() not in response.data

    def test_is_refused_the_respondents_list(self, observer_client, existing_assembly):
        assert observer_client.get(f"/backoffice/project/{existing_assembly.id}/respondents").status_code == 403

    def test_is_refused_a_respondent(self, observer_client, existing_assembly, respondent_id):
        response = observer_client.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}")

        assert response.status_code == 403

    def test_caller_has_the_respondents_tab(self, caller_client, existing_assembly):
        """The same marker, for someone who may see respondents - so its absence above means something."""
        response = caller_client.get(f"/backoffice/project/{existing_assembly.id}")

        assert f'/backoffice/project/{existing_assembly.id}/respondents"'.encode() in response.data
