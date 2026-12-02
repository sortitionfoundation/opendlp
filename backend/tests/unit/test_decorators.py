"""ABOUTME: Unit tests for the route decorators in entrypoints/decorators.py
ABOUTME: Exercises the permission decorators directly, including the branches login_required usually shadows"""

import uuid
from dataclasses import dataclass

import pytest
from flask import Flask
from flask.testing import FlaskClient
from flask_login import LoginManager

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.entrypoints.decorators import require_global_permission, require_project_permission
from tests.fakes import FakeUnitOfWork


def _user(global_role: GlobalRole) -> User:
    return User(
        email=f"{global_role.name.lower()}@example.com",
        global_role=global_role,
        password_hash="hash",  # pragma: allowlist secret
    )


@dataclass
class GatedApp:
    """A minimal app with one permission-gated route, plus a way to sign someone in.

    The route deliberately has no @login_required, which is what the real routes
    stack on top: the decorator has to be safe on its own, so this is what
    exercises its own anonymous branch.
    """

    client: FlaskClient
    signed_in: dict[str, User | None]
    uow: FakeUnitOfWork

    def sign_in(self, user: User) -> None:
        self.signed_in["user"] = user
        with self.client.session_transaction() as session:
            session["_user_id"] = user.get_id()


@pytest.fixture
def gated() -> GatedApp:
    app = Flask(__name__)
    app.secret_key = "test-secret"  # pragma: allowlist secret
    signed_in: dict[str, User | None] = {"user": None}
    uow = FakeUnitOfWork()
    app.extensions["uow_factory"] = lambda: uow

    login_manager = LoginManager()
    login_manager.init_app(app)
    login_manager.user_loader(lambda _user_id: signed_in["user"])

    @app.route("/login", endpoint="auth.login")
    def login() -> str:
        return "sign in"

    @app.route("/gated")
    @require_global_permission(GlobalPermission.CREATE_PROJECT)
    def gated_view() -> str:
        return "allowed"

    @app.route("/project/<uuid:assembly_id>/targets")
    @require_project_permission(ProjectPermission.EDIT_TARGETS)
    def project_view(assembly_id: uuid.UUID) -> str:
        return "allowed"

    @app.route("/unchecked-project/<assembly_id>/targets")
    @require_project_permission(ProjectPermission.EDIT_TARGETS)
    def unconverted_project_view(assembly_id: str) -> str:
        return "allowed"

    @app.route("/no-project")
    @require_project_permission(ProjectPermission.EDIT_TARGETS)
    def no_project_view() -> str:
        return "allowed"

    return GatedApp(client=app.test_client(), signed_in=signed_in, uow=uow)


class TestRequireGlobalPermission:
    def test_a_user_with_the_permission_is_let_through(self, gated: GatedApp) -> None:
        gated.sign_in(_user(GlobalRole.ORGANISER))

        response = gated.client.get("/gated")
        assert response.status_code == 200
        assert response.data == b"allowed"

    def test_an_admin_is_let_through(self, gated: GatedApp) -> None:
        gated.sign_in(_user(GlobalRole.ADMIN))

        assert gated.client.get("/gated").status_code == 200

    def test_a_user_without_the_permission_is_refused(self, gated: GatedApp) -> None:
        gated.sign_in(_user(GlobalRole.USER))

        assert gated.client.get("/gated").status_code == 403

    def test_an_anonymous_visitor_is_sent_to_sign_in(self, gated: GatedApp) -> None:
        """The decorator does not rely on @login_required having run first."""
        response = gated.client.get("/gated")

        assert response.status_code == 302
        assert "/login" in response.headers["Location"]


@pytest.fixture
def project(gated: GatedApp) -> Assembly:
    assembly = Assembly(title="Gated project")
    gated.uow.fake_assemblies.add(assembly)
    return assembly


def _member(role: AssemblyRole, assembly: Assembly) -> User:
    user = _user(GlobalRole.USER)
    user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
    return user


class TestRequireProjectPermission:
    def test_a_member_with_the_permission_is_let_through(self, gated: GatedApp, project: Assembly) -> None:
        gated.sign_in(_member(AssemblyRole.ASSEMBLY_MANAGER, project))

        response = gated.client.get(f"/project/{project.id}/targets")
        assert response.status_code == 200
        assert response.data == b"allowed"

    def test_an_admin_is_let_through_without_a_role(self, gated: GatedApp, project: Assembly) -> None:
        gated.sign_in(_user(GlobalRole.ADMIN))

        assert gated.client.get(f"/project/{project.id}/targets").status_code == 200

    def test_a_member_without_the_permission_is_refused(self, gated: GatedApp, project: Assembly) -> None:
        gated.sign_in(_member(AssemblyRole.READ_ONLY, project))

        assert gated.client.get(f"/project/{project.id}/targets").status_code == 403

    def test_a_role_on_another_project_does_not_count(self, gated: GatedApp, project: Assembly) -> None:
        other = Assembly(title="Other project")
        gated.uow.fake_assemblies.add(other)
        gated.sign_in(_member(AssemblyRole.ASSEMBLY_MANAGER, other))

        assert gated.client.get(f"/project/{project.id}/targets").status_code == 403

    def test_an_organiser_without_a_role_is_refused(self, gated: GatedApp, project: Assembly) -> None:
        """Organisers may create projects, but hold nothing on one they are not a member of."""
        gated.sign_in(_user(GlobalRole.ORGANISER))

        assert gated.client.get(f"/project/{project.id}/targets").status_code == 403

    def test_a_missing_project_is_not_found(self, gated: GatedApp) -> None:
        gated.sign_in(_user(GlobalRole.ADMIN))

        assert gated.client.get(f"/project/{uuid.uuid4()}/targets").status_code == 404

    def test_a_malformed_project_id_is_a_bad_request(self, gated: GatedApp) -> None:
        gated.sign_in(_user(GlobalRole.ADMIN))

        assert gated.client.get("/unchecked-project/not-a-uuid/targets").status_code == 400

    def test_a_route_without_a_project_id_is_a_bad_request(self, gated: GatedApp) -> None:
        """Fails closed: with no project to ask about, nobody is let through, admin included."""
        gated.sign_in(_user(GlobalRole.ADMIN))

        assert gated.client.get("/no-project").status_code == 400

    def test_an_anonymous_visitor_is_sent_to_sign_in(self, gated: GatedApp, project: Assembly) -> None:
        """The decorator does not rely on @login_required having run first."""
        response = gated.client.get(f"/project/{project.id}/targets")

        assert response.status_code == 302
        assert "/login" in response.headers["Location"]
