"""ABOUTME: Integration tests that services ask the right permission, against a real database
ABOUTME: For each area, one call a role may make and one it may not, through a real UnitOfWork"""

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, RespondentStatus
from opendlp.service_layer import (
    assembly_service,
    dashboard_stats,
    email_template_service,
    invite_service,
    registration_page_service,
    respondent_field_schema_service,
    respondent_service,
    sortition,
    target_service,
    user_service,
)
from opendlp.service_layer.exceptions import InsufficientPermissions
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork


@pytest.fixture
def uow(postgres_session_factory):
    """An already-entered UnitOfWork; the whole test is one transaction."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as entered:
        yield entered


@pytest.fixture
def assembly(uow):
    project = Assembly(title="Permissions", question="?", number_to_select=10)
    uow.assemblies.add(project)
    uow.flush()
    return project


@pytest.fixture
def admin(uow):
    user = User(email="admin@perm.test", global_role=GlobalRole.ADMIN, password_hash="hash")  # pragma: allowlist secret
    uow.users.add(user)
    uow.flush()
    return user


def _member(uow, assembly: Assembly, role: AssemblyRole) -> User:
    user = User(
        email=f"{role.value}@perm.test",
        global_role=GlobalRole.USER,
        password_hash="hash",  # pragma: allowlist secret
    )
    user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
    uow.users.add(user)
    uow.flush()
    return user


@pytest.fixture
def caller(uow, assembly):
    return _member(uow, assembly, AssemblyRole.CONFIRMATION_CALLER)


@pytest.fixture
def read_only(uow, assembly):
    return _member(uow, assembly, AssemblyRole.READ_ONLY)


@pytest.fixture
def respondent(uow, admin, assembly):
    return respondent_service.create_respondent(
        uow, admin.id, assembly.id, "R1", {"Gender": "Female"}, selection_status=RespondentStatus.SELECTED
    )


class TestRespondents:
    """Callers edit and confirm; managers add, delete and export; read-only only looks."""

    def test_caller_may_edit_a_respondent(self, uow, assembly, caller, respondent):
        respondent_service.update_respondent(uow, caller.id, assembly.id, respondent.id, "fixed", email="a@b.test")

    def test_caller_may_not_delete_a_respondent(self, uow, assembly, caller, respondent):
        with pytest.raises(InsufficientPermissions):
            respondent_service.delete_respondent(uow, caller.id, assembly.id, respondent.id, "gone")

    def test_caller_may_not_add_a_respondent(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            respondent_service.create_respondent(uow, caller.id, assembly.id, "R2", {})

    def test_caller_may_not_delete_every_respondent(self, uow, assembly, caller, respondent):
        with pytest.raises(InsufficientPermissions):
            assembly_service.delete_respondents_for_assembly(uow, caller.id, assembly.id)

    def test_caller_may_confirm_a_selected_respondent(self, uow, assembly, caller, respondent):
        respondent_service.transition_respondent_status(
            uow, caller.id, assembly.id, respondent.id, RespondentStatus.CONFIRMED, "said yes"
        )

    def test_caller_may_not_move_a_respondent_back_to_the_pool(self, uow, assembly, caller, respondent):
        """Moving into or out of the pool is selection work, not confirmation work."""
        with pytest.raises(InsufficientPermissions):
            respondent_service.transition_respondent_status(
                uow, caller.id, assembly.id, respondent.id, RespondentStatus.POOL, "undo"
            )

    def test_read_only_may_view_a_respondent(self, uow, assembly, read_only, respondent):
        assert respondent_service.get_respondent(uow, read_only.id, assembly.id, respondent.id).id == respondent.id

    def test_read_only_may_not_edit_a_respondent(self, uow, assembly, read_only, respondent):
        with pytest.raises(InsufficientPermissions):
            respondent_service.update_respondent(uow, read_only.id, assembly.id, respondent.id, "no", email="x@y.test")


class TestTargets:
    """Every project member sees the targets; only managers change them or the respondent fields."""

    def test_caller_may_see_the_targets(self, uow, assembly, caller):
        assert target_service.get_targets_for_assembly(uow, caller.id, assembly.id) == []

    def test_caller_may_not_add_a_target_category(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            target_service.create_target_category(uow, caller.id, assembly.id, "Gender")

    def test_manager_may_add_a_target_category(self, uow, assembly):
        manager = _member(uow, assembly, AssemblyRole.ASSEMBLY_MANAGER)

        category = target_service.create_target_category(uow, manager.id, assembly.id, "Gender")

        assert category.name == "Gender"

    def test_read_only_may_see_the_respondent_fields(self, uow, assembly, read_only):
        respondent_field_schema_service.get_schema(uow, read_only.id, assembly.id)

    def test_read_only_may_not_add_a_respondent_field(self, uow, assembly, read_only):
        with pytest.raises(InsufficientPermissions):
            respondent_field_schema_service.add_field(uow, read_only.id, assembly.id, "postcode")


class TestRegistration:
    """Every project member sees the registration set-up; only managers edit or publish it."""

    def test_caller_may_list_registration_pages(self, uow, assembly, caller):
        assert registration_page_service.list_registration_pages(uow, caller.id, assembly.id) == []

    def test_caller_may_not_create_a_registration_page(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            registration_page_service.create_registration_page(uow, caller.id, assembly.id, name="Main")

    def test_caller_may_not_publish_registration_pages(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            registration_page_service.publish_all_registration_pages(uow, caller.id, assembly.id)

    def test_read_only_may_list_email_templates(self, uow, assembly, read_only):
        assert email_template_service.list_email_templates(uow, read_only.id, assembly.id) == []

    def test_read_only_may_not_create_an_email_template(self, uow, assembly, read_only):
        with pytest.raises(InsufficientPermissions):
            email_template_service.create_email_template(
                uow, read_only.id, assembly.id, name="Reply", subject="Thanks", body_html="<p>Hi</p>"
            )


class TestSelection:
    """Every project member sees the selection settings; only managers run a selection or change them."""

    def test_read_only_may_see_the_selection_settings(self, uow, assembly, read_only):
        assert assembly_service.get_or_create_selection_settings(uow, read_only.id, assembly.id) is not None

    def test_caller_may_not_change_the_selection_settings(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            assembly_service.update_selection_settings(uow, caller.id, assembly.id, check_same_address=False)

    def test_caller_may_not_check_the_selection_data(self, uow, assembly, caller):
        """Called by keyword, as two routes do - the check must still run."""
        with pytest.raises(InsufficientPermissions):
            sortition.check_db_selection_data(uow=uow, user_id=caller.id, assembly_id=assembly.id)


class TestProjectDetailsAndTeam:
    """Every project member sees the project and its team; only managers change, archive or staff it."""

    def test_read_only_may_view_the_project(self, uow, assembly, read_only):
        assert assembly_service.get_assembly_with_permissions(uow, assembly.id, read_only.id).id == assembly.id

    def test_caller_may_not_edit_the_project(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            assembly_service.update_assembly(uow, assembly.id, caller.id, title="Renamed")

    def test_caller_may_not_archive_the_project(self, uow, assembly, caller):
        with pytest.raises(InsufficientPermissions):
            assembly_service.archive_assembly(uow, assembly.id, caller.id)

    def test_caller_may_see_the_team(self, uow, assembly, caller):
        members = user_service.get_assembly_members(uow, assembly.id, caller)

        assert caller.id in {user.id for user, _role in members}

    def test_caller_may_not_add_to_the_team(self, uow, assembly, caller, read_only):
        with pytest.raises(InsufficientPermissions):
            user_service.grant_user_assembly_role(
                uow, read_only.id, assembly.id, AssemblyRole.CONFIRMATION_CALLER, caller
            )

    def test_admin_may_change_the_only_manager_to_another_role(self, uow, assembly, admin):
        """An admin can manage every team, so can always put a manager back."""
        manager = _member(uow, assembly, AssemblyRole.ASSEMBLY_MANAGER)

        role, _user = user_service.grant_user_assembly_role(uow, manager.id, assembly.id, AssemblyRole.READ_ONLY, admin)

        assert role.role is AssemblyRole.READ_ONLY


class TestDashboardAndReports:
    """Every project member sees the statistics; only managers export them."""

    def test_read_only_may_see_the_dashboard_summary(self, uow, assembly, read_only, respondent):
        summary = dashboard_stats.get_assembly_dashboard_summary(uow, read_only.id, assembly.id)

        assert summary.total_respondents == 1

    def test_read_only_may_not_export_the_report(self, uow, assembly, read_only):
        with pytest.raises(InsufficientPermissions):
            dashboard_stats.export_dashboard_report(uow, read_only.id, assembly.id, target=None)


class TestReadOnlyWithoutPersonalData:
    """Sees the project and counts of its respondents, never an individual respondent."""

    @pytest.fixture
    def observer(self, uow, assembly):
        return _member(uow, assembly, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

    def test_may_view_the_project(self, uow, assembly, observer):
        assert assembly_service.get_assembly_with_permissions(uow, assembly.id, observer.id).id == assembly.id

    def test_may_see_the_targets(self, uow, assembly, observer):
        assert target_service.get_targets_for_assembly(uow, observer.id, assembly.id) == []

    def test_may_see_the_dashboard_summary(self, uow, assembly, observer, respondent):
        summary = dashboard_stats.get_assembly_dashboard_summary(uow, observer.id, assembly.id)

        assert summary.total_respondents == 1

    def test_may_see_the_dashboard_report(self, uow, assembly, observer, respondent):
        dashboard_stats.get_assembly_dashboard_report(uow, observer.id, assembly.id)

    def test_may_count_the_respondents(self, uow, assembly, observer, respondent):
        assert assembly_service.get_csv_upload_status(uow, observer.id, assembly.id).respondents_count == 1

    def test_may_not_view_a_respondent(self, uow, assembly, observer, respondent):
        with pytest.raises(InsufficientPermissions):
            respondent_service.get_respondent(uow, observer.id, assembly.id, respondent.id)

    def test_may_not_list_the_respondents(self, uow, assembly, observer, respondent):
        with pytest.raises(InsufficientPermissions):
            respondent_service.get_respondents_for_assembly(uow, observer.id, assembly.id)

    def test_may_not_page_through_the_respondents(self, uow, assembly, observer, respondent):
        with pytest.raises(InsufficientPermissions):
            respondent_service.get_respondents_for_assembly_paginated(uow, observer.id, assembly.id)

    def test_may_not_export_the_report(self, uow, assembly, observer):
        with pytest.raises(InsufficientPermissions):
            dashboard_stats.export_dashboard_report(uow, observer.id, assembly.id, target=None)


def _global_user(uow, role: GlobalRole) -> User:
    user = User(
        email=f"global-{role.value}@perm.test",
        global_role=role,
        password_hash="hash",  # pragma: allowlist secret
    )
    uow.users.add(user)
    uow.flush()
    return user


class TestGlobalPermissions:
    """Organisers create projects; only admins manage users and invites."""

    def test_organiser_may_create_a_project(self, uow):
        organiser = _global_user(uow, GlobalRole.ORGANISER)

        assert assembly_service.create_assembly(uow, "Mine", organiser.id).title == "Mine"

    def test_user_may_not_create_a_project(self, uow):
        user = _global_user(uow, GlobalRole.USER)

        with pytest.raises(InsufficientPermissions):
            assembly_service.create_assembly(uow, "Mine", user.id)

    def test_organiser_may_not_list_invites(self, uow):
        organiser = _global_user(uow, GlobalRole.ORGANISER)

        with pytest.raises(InsufficientPermissions):
            invite_service.list_invites(uow, organiser.id)

    def test_organiser_may_not_list_users(self, uow):
        organiser = _global_user(uow, GlobalRole.ORGANISER)

        with pytest.raises(InsufficientPermissions):
            user_service.list_users_paginated(uow, organiser.id)

    def test_admin_may_list_users(self, uow, admin):
        users, _total, _pages = user_service.list_users_paginated(uow, admin.id)

        assert admin.id in {user.id for user in users}
