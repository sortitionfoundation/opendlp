"""ABOUTME: End-to-end PostgreSQL smokes + DB-semantics for backoffice assembly routes
ABOUTME: Behavioural coverage (validation, permissions, render, branches) lives in tests/component/"""

from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.permissions import has_project_permission
from opendlp.service_layer.registration_page_service import create_registration_page_with_slugs
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from opendlp.service_layer.user_service import create_user, grant_user_assembly_role
from tests.e2e.helpers import get_csrf_token


class TestBackofficeAssemblyDetails:
    """Test backoffice assembly details page."""

    def test_view_assembly_details_page_loads(self, logged_in_admin, existing_assembly):
        """Test that assembly details page loads successfully."""
        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}")
        assert response.status_code == 200
        assert existing_assembly.title.encode() in response.data

    def test_registration_link_card_shows_the_pages_links(
        self, logged_in_admin, existing_assembly, admin_user, postgres_session_factory
    ):
        """The card links to the page's URL, its short URL, and the QR code download."""
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            page = create_registration_page_with_slugs(
                uow, admin_user.id, existing_assembly.id, name="Registration page"
            )

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}")
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "Registration link" in body
        assert f"/register/{page.url_slug}" in body
        assert f"/r/{page.short_url_slug}" in body
        assert f"/backoffice/project/{existing_assembly.id}/registration/{page.url_slug}/qr-code.png" in body
        assert "See details" in body

    def test_registration_qr_code_endpoint_returns_png(
        self, logged_in_admin, existing_assembly, admin_user, postgres_session_factory
    ):
        """GET .../registration/qr-code.png returns a PNG attachment for the short URL."""
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            page = create_registration_page_with_slugs(
                uow, admin_user.id, existing_assembly.id, name="Registration page"
            )

        response = logged_in_admin.get(
            f"/backoffice/project/{existing_assembly.id}/registration/{page.url_slug}/qr-code.png"
        )
        assert response.status_code == 200
        assert response.mimetype == "image/png"
        # PNG signature: 89 50 4E 47 0D 0A 1A 0A
        assert response.data.startswith(b"\x89PNG\r\n\x1a\n")
        assert "attachment" in response.headers.get("Content-Disposition", "")


class TestBackofficeAssemblyCreate:
    """Test backoffice assembly creation functionality."""

    def test_create_assembly_success(self, logged_in_admin):
        """Saving the create dialog makes the project and sends htmx to its page."""
        response = logged_in_admin.post(
            "/backoffice/project/new/save",
            data={
                "title": "New Backoffice Assembly",
                "question": "What should we discuss in this assembly?",
                "number_to_select": "50",
                "location": "csv",
                "csrf_token": get_csrf_token(logged_in_admin, "/backoffice/project/new"),
            },
            headers={"HX-Request": "true"},
        )

        assert response.status_code == 200
        assert "/backoffice/project/" in response.headers["HX-Redirect"]

        # Check flash message
        with logged_in_admin.session_transaction() as session:
            flash_messages = [msg[1] for msg in session.get("_flashes", [])]
            assert any("created successfully" in msg for msg in flash_messages)


class TestBackofficeAssemblyEdit:
    """A project's details are edited in place on its details page."""

    def test_edit_assembly_success(self, logged_in_admin, existing_assembly):
        """Saving one value answers htmx with its row and flashes the save."""
        details_url = f"/backoffice/project/{existing_assembly.id}"
        response = logged_in_admin.post(
            f"{details_url}/edit-field",
            data={
                "field": "title",
                "title": "Updated Backoffice Assembly",
                "csrf_token": get_csrf_token(logged_in_admin, details_url),
            },
            headers={"HX-Request": "true"},
        )

        assert response.status_code == 200
        assert b"Updated Backoffice Assembly" in response.data
        assert b"Project details saved" in response.data

    def test_a_panel_size_that_moves_targets_says_so(
        self, logged_in_admin, existing_assembly, postgres_session_factory
    ):
        """Edited in place, the recalculation happens on leaving the field, so it must not be silent."""
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            uow.assemblies.get(existing_assembly.id).number_to_select = 20
            value = TargetValue(value="North", min=0, max=0, percentage_target=50.0)
            value.apply_percentage(20)
            uow.target_categories.add(TargetCategory(assembly_id=existing_assembly.id, name="Region", values=[value]))
            uow.commit()
        details_url = f"/backoffice/project/{existing_assembly.id}"

        response = logged_in_admin.post(
            f"{details_url}/edit-field",
            data={
                "field": "number_to_select",
                "number_to_select": "40",
                "csrf_token": get_csrf_token(logged_in_admin, details_url),
            },
            headers={"HX-Request": "true"},
        )

        assert response.status_code == 200
        assert b"Panel size saved. Target min and max recalculated." in response.data
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            (category,) = uow.target_categories.get_by_assembly_id(existing_assembly.id)
            assert category.values[0].max >= 20

    def test_complete_create_view_edit_workflow(self, logged_in_admin):
        """Test complete workflow: create -> view -> edit assembly."""
        # Step 1: Create assembly
        create_response = logged_in_admin.post(
            "/backoffice/project/new/save",
            data={
                "title": "Workflow Test Assembly",
                "question": "What should we test?",
                "number_to_select": "30",
                "location": "csv",
                "csrf_token": get_csrf_token(logged_in_admin, "/backoffice/project/new"),
            },
            headers={"HX-Request": "true"},
        )

        assert create_response.status_code == 200
        assembly_url = create_response.headers["HX-Redirect"]

        # Step 2: View the created assembly
        view_response = logged_in_admin.get(assembly_url)
        assert view_response.status_code == 200
        assert b"Workflow Test Assembly" in view_response.data

        # Step 3: Edit its title and its panel size in place
        for field, value in (("title", "Updated Workflow Assembly"), ("number_to_select", "40")):
            edit_response = logged_in_admin.post(
                f"{assembly_url}/edit-field",
                data={"field": field, field: value, "csrf_token": get_csrf_token(logged_in_admin, assembly_url)},
                headers={"HX-Request": "true"},
            )
            assert edit_response.status_code == 200

        # Step 4: The details page shows both
        final_view_response = logged_in_admin.get(assembly_url)
        assert final_view_response.status_code == 200
        assert b"Updated Workflow Assembly" in final_view_response.data
        assert b'value="40"' in final_view_response.data


@pytest.fixture
def multiple_users(postgres_session_factory):
    """Create multiple users for search testing."""
    users = []
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        user, _ = create_user(
            uow,
            email="alice@example.com",
            global_role=GlobalRole.USER,
            password="SecurePass123!",  # pragma: allowlist secret
            first_name="Alice",
            last_name="Anderson",
            accept_data_agreement=True,
        )
        users.append(user)
        user, _ = create_user(
            uow,
            email="bob@example.com",
            global_role=GlobalRole.USER,
            password="SecurePass123!",  # pragma: allowlist secret
            first_name="Bob",
            last_name="Builder",
            accept_data_agreement=True,
        )
        users.append(user)
        user, _ = create_user(
            uow,
            email="charlie@example.com",
            global_role=GlobalRole.USER,
            password="SecurePass123!",  # pragma: allowlist secret
            first_name="Charlie",
            last_name="Chaplin",
            accept_data_agreement=True,
        )
        users.append(user)
    return users


def login_as_admin(client: FlaskClient, admin_user: User) -> None:
    """Helper function to login as admin."""
    client.post(
        "/auth/login",
        data={
            "email": admin_user.email,
            "password": "adminpass123",  # pragma: allowlist secret
            "csrf_token": get_csrf_token(client, "/auth/login"),
        },
    )


class TestBackofficeAddUserToAssembly:
    """Test adding users to assemblies via backoffice."""

    def test_add_user_to_assembly_success(
        self,
        client: FlaskClient,
        admin_user: User,
        regular_user: User,
        existing_assembly: Assembly,
        postgres_session_factory,
    ):
        """Test successfully adding a user to an assembly."""
        login_as_admin(client, admin_user)

        response = client.post(
            f"/backoffice/project/{existing_assembly.id}/team/add",
            data={
                "user_id": str(regular_user.id),
                "role": AssemblyRole.CONFIRMATION_CALLER.name,
                "csrf_token": get_csrf_token(client, f"/backoffice/project/{existing_assembly.id}"),
            },
            headers={"HX-Request": "true"},
        )

        # The dialog closes and the Team card comes back with the new member in it
        assert response.status_code == 200
        assert b'<div id="team" hx-swap-oob="true">' in response.data
        assert regular_user.email.encode() in response.data

        # Reload user from database to get updated assembly_roles
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            refreshed_user = uow.users.get(regular_user.id)
            refreshed_assembly = uow.assemblies.get(existing_assembly.id)
            assert has_project_permission(refreshed_user, refreshed_assembly, ProjectPermission.VIEW_PROJECT)
            assert not has_project_permission(
                refreshed_user, refreshed_assembly, ProjectPermission.EDIT_PROJECT_DETAILS
            )

    def test_add_user_sends_notification_email(
        self,
        client: FlaskClient,
        admin_user: User,
        regular_user: User,
        existing_assembly: Assembly,
        capture_json_handler,
    ):
        """Test that adding user to assembly sends notification email."""
        login_as_admin(client, admin_user)

        response = client.post(
            f"/backoffice/project/{existing_assembly.id}/team/add",
            data={
                "user_id": str(regular_user.id),
                "role": AssemblyRole.ASSEMBLY_MANAGER.name,
                "csrf_token": get_csrf_token(client, f"/backoffice/project/{existing_assembly.id}"),
            },
            headers={"HX-Request": "true"},
        )

        assert response.status_code == 200

        # Verify the send was logged with user_id, not the email (PII redaction / audit)
        log_output = capture_json_handler.getvalue()
        assert "Assembly role assigned email sent" in log_output
        assert str(regular_user.id) in log_output
        assert regular_user.email not in log_output


class TestBackofficeRemoveUserFromAssembly:
    """Test removing users from assemblies via backoffice."""

    def test_remove_user_from_assembly_success(
        self,
        client: FlaskClient,
        admin_user: User,
        regular_user: User,
        existing_assembly: Assembly,
        postgres_session_factory,
    ):
        """Test successfully removing a user from an assembly."""
        login_as_admin(client, admin_user)

        # First add user to assembly
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            grant_user_assembly_role(
                uow=uow,
                user_id=regular_user.id,
                assembly_id=existing_assembly.id,
                role=AssemblyRole.CONFIRMATION_CALLER,
                current_user=admin_user,
            )

        response = client.post(
            f"/backoffice/project/{existing_assembly.id}/members/{regular_user.id}/remove",
            data={
                "csrf_token": get_csrf_token(client, f"/backoffice/project/{existing_assembly.id}/members"),
            },
            follow_redirects=False,
        )

        assert response.status_code == 302  # Redirect after success
        assert response.location.endswith(f"/backoffice/project/{existing_assembly.id}#team")

        # Reload user from database to verify removal
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            refreshed_user = uow.users.get(regular_user.id)
            refreshed_assembly = uow.assemblies.get(existing_assembly.id)
            assert not has_project_permission(refreshed_user, refreshed_assembly, ProjectPermission.VIEW_PROJECT)


@pytest.mark.db_semantics
class TestBackofficeSearchUsers:
    """Test searching users for adding to assemblies via backoffice (search_users_not_in_assembly)."""

    def test_search_users_returns_matching_users(
        self, client: FlaskClient, admin_user: User, existing_assembly: Assembly, multiple_users: list[User]
    ):
        """Test that search returns users matching the search term."""
        login_as_admin(client, admin_user)

        response = client.get(f"/backoffice/project/{existing_assembly.id}/members/search?q=Alice")

        assert response.status_code == 200
        data = response.get_json()
        assert isinstance(data, list)
        assert len(data) >= 1
        assert any(
            "alice" in item.get("label", "").lower() or "alice" in item.get("sublabel", "").lower() for item in data
        )

    def test_search_users_excludes_users_already_in_assembly(
        self,
        client: FlaskClient,
        admin_user: User,
        existing_assembly: Assembly,
        multiple_users: list[User],
        postgres_session_factory,
    ):
        """Test that search excludes users already in assembly."""
        login_as_admin(client, admin_user)

        # Add Alice to assembly
        alice = multiple_users[0]
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            grant_user_assembly_role(
                uow=uow,
                user_id=alice.id,
                assembly_id=existing_assembly.id,
                role=AssemblyRole.CONFIRMATION_CALLER,
                current_user=admin_user,
            )

        # Search for Alice - should not appear
        response = client.get(f"/backoffice/project/{existing_assembly.id}/members/search?q=Alice")

        assert response.status_code == 200
        data = response.get_json()
        # Alice should not be in results
        assert not any(
            "alice" in item.get("label", "").lower() or "alice" in item.get("sublabel", "").lower() for item in data
        )

    def test_search_users_case_insensitive(
        self, client: FlaskClient, admin_user: User, existing_assembly: Assembly, multiple_users: list[User]
    ):
        """Test that search is case-insensitive."""
        login_as_admin(client, admin_user)

        response = client.get(f"/backoffice/project/{existing_assembly.id}/members/search?q=alice")

        assert response.status_code == 200
        data = response.get_json()
        assert len(data) >= 1

    def test_search_users_by_email(
        self, client: FlaskClient, admin_user: User, existing_assembly: Assembly, multiple_users: list[User]
    ):
        """Test searching users by email address."""
        login_as_admin(client, admin_user)

        response = client.get(f"/backoffice/project/{existing_assembly.id}/members/search?q=bob@example")

        assert response.status_code == 200
        data = response.get_json()
        assert len(data) >= 1
        assert any("bob" in item.get("label", "").lower() or "bob" in item.get("sublabel", "").lower() for item in data)

    def test_search_users_by_last_name(
        self, client: FlaskClient, admin_user: User, existing_assembly: Assembly, multiple_users: list[User]
    ):
        """Test searching users by last name."""
        login_as_admin(client, admin_user)

        response = client.get(f"/backoffice/project/{existing_assembly.id}/members/search?q=Chaplin")

        assert response.status_code == 200
        data = response.get_json()
        assert len(data) >= 1


class TestBackofficeCsvUpload:
    """Test CSV upload functionality in backoffice."""

    def test_upload_targets_csv_success(
        self,
        logged_in_admin,
        existing_assembly: Assembly,
        postgres_session_factory,
    ):
        """Test successfully uploading a targets CSV file."""
        # CSV format must use: feature,value,min,max (matching sortition-algorithms library)
        csv_content = "feature,value,min,max\nGender,Male,10,20\nGender,Female,10,20\nAge,18-30,5,15\nAge,31-50,5,15"

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/data-source/upload-targets",
            data={
                "csv_file": (BytesIO(csv_content.encode()), "targets.csv"),
                "csrf_token": get_csrf_token(logged_in_admin, f"/backoffice/project/{existing_assembly.id}"),
            },
            content_type="multipart/form-data",
            headers={"HX-Request": "true"},
        )

        assert response.status_code == 200
        assert b"2 targets uploaded" in response.data

        # Verify targets were created
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            categories = uow.target_categories.get_by_assembly_id(existing_assembly.id)
            assert len(categories) == 2  # Gender and Age
            category_names = {c.name for c in categories}
            assert category_names == {"Gender", "Age"}


@pytest.fixture
def assembly_with_targets(postgres_session_factory, admin_user):
    """Create an assembly with target categories for testing."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = create_assembly(
            uow=uow,
            title="Assembly with Targets",
            created_by_user_id=admin_user.id,
            question="What is the question?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
        )
        assembly_id = assembly.id

    # Add target categories
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        category = TargetCategory(
            assembly_id=assembly_id,
            name="Gender",
            sort_order=0,
        )
        category.values = [
            TargetValue(value="Male", min=10, max=20),
            TargetValue(value="Female", min=10, max=20),
        ]
        uow.target_categories.add(category)
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = uow.assemblies.get(assembly_id)
        return assembly.create_detached_copy()


class TestBackofficeCsvDelete:
    """Test CSV delete functionality in backoffice."""

    def test_delete_targets_success(
        self,
        logged_in_admin,
        assembly_with_targets: Assembly,
        postgres_session_factory,
    ):
        """Test successfully deleting targets for an assembly."""
        # Verify targets exist before deletion
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            categories = uow.target_categories.get_by_assembly_id(assembly_with_targets.id)
            assert len(categories) > 0

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_with_targets.id}/data/delete-targets",
            data={
                "csrf_token": get_csrf_token(logged_in_admin, f"/backoffice/project/{assembly_with_targets.id}"),
            },
            follow_redirects=False,
        )

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{assembly_with_targets.id}?data_source=1")

        # Verify targets were deleted
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            categories = uow.target_categories.get_by_assembly_id(assembly_with_targets.id)
            assert len(categories) == 0


class TestTargetsTabCreateTargetsFromRespondents:
    """The Targets tab dialog that builds target categories from respondent columns."""

    def _add_respondents(self, postgres_session_factory, assembly_id, respondents_data):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            for ext_id, attributes in respondents_data:
                uow.respondents.add(Respondent(assembly_id=assembly_id, external_id=ext_id, attributes=attributes))
            uow.commit()

    @pytest.mark.db_semantics
    def test_targets_page_offers_the_respondent_columns(
        self, logged_in_admin, existing_assembly: Assembly, postgres_session_factory
    ):
        self._add_respondents(
            postgres_session_factory,
            existing_assembly.id,
            [("1", {"Gender": "Male", "Region": "North"}), ("2", {"Gender": "Female", "Region": "South"})],
        )

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/targets")

        assert response.status_code == 200
        html = response.data.decode()
        assert "Create from respondent data" in html
        assert 'value="Gender"' in html
        assert 'value="Region"' in html

    @pytest.mark.db_semantics
    def test_creating_from_columns_lands_on_the_targets_page(
        self, logged_in_admin, existing_assembly: Assembly, postgres_session_factory
    ):
        """The new categories carry no numbers yet, so the targets page is next."""
        self._add_respondents(
            postgres_session_factory,
            existing_assembly.id,
            [("1", {"Gender": "Male"}), ("2", {"Gender": "Female"})],
        )

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/targets/categories/add-from-columns",
            data={"columns": ["Gender"]},
            follow_redirects=False,
        )

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{existing_assembly.id}/targets")

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            categories = uow.target_categories.get_by_assembly_id(existing_assembly.id)
            assert [c.name for c in categories] == ["Gender"]
            assert sorted(v.value for v in categories[0].values) == ["Female", "Male"]

    @pytest.mark.db_semantics
    def test_selecting_nothing_returns_to_the_targets_page(
        self, logged_in_admin, existing_assembly: Assembly, postgres_session_factory
    ):
        """Nothing was created, so there is nothing to go and set numbers for."""
        self._add_respondents(postgres_session_factory, existing_assembly.id, [("1", {"Gender": "Male"})])

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/targets/categories/add-from-columns",
            data={},
            follow_redirects=False,
        )

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{existing_assembly.id}/targets")
