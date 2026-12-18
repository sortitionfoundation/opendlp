"""ABOUTME: End-to-end tests for `opendlp steward mcp` against a real database
ABOUTME: The server acts only as an active admin; anyone else is refused before it starts"""

import pytest

from opendlp.adapters.database import start_mappers
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.entrypoints.cli import cli
from opendlp.feature_flags import reload_flags
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork


@pytest.fixture(autouse=True)
def setup_mappers():
    start_mappers()


@pytest.fixture
def steward_flag_on(monkeypatch):
    monkeypatch.setenv("FF_STEWARD", "true")
    reload_flags()
    yield
    monkeypatch.undo()
    reload_flags()


@pytest.fixture
def organiser_email(postgres_session_factory):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        organiser = User(
            email="organiser@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(organiser)
        uow.commit()
    return "organiser@example.com"


def test_refuses_a_user_who_is_not_an_admin(steward_flag_on, organiser_email, cli_with_session_factory):
    result = cli_with_session_factory(cli, ["steward", "mcp", "--user-email", organiser_email])

    assert result.exit_code == 1
    assert "must be an active user with the ADMIN role to run the steward" in result.output


def test_refuses_an_unknown_email(steward_flag_on, cli_with_session_factory):
    result = cli_with_session_factory(cli, ["steward", "mcp", "--user-email", "nobody@example.com"])

    assert result.exit_code == 1
    assert "User with email 'nobody@example.com' not found." in result.output
