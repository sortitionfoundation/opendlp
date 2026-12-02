"""ABOUTME: Integration tests that services ask the right project permission, against a real database
ABOUTME: For each area, one call a role may make and one it may not, through a real UnitOfWork"""

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, RespondentStatus
from opendlp.service_layer import assembly_service, respondent_service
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
