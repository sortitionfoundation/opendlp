"""ABOUTME: Tests that the activity guard catches a change to a project that nobody logged
ABOUTME: Each test makes such a change as an entrypoint would, then clears what the guard found"""

import pytest

from opendlp.bootstrap import bootstrap
from opendlp.domain.activity_events import ProjectDetailsChanged
from opendlp.domain.activity_log import Actor
from opendlp.domain.assembly import Assembly
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork


@pytest.fixture
def assembly_id(postgres_session_factory):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = Assembly(title="Guarded")
        uow.assemblies.add(assembly)
        return assembly.id


@pytest.fixture
def entrypoint_uow(postgres_session_factory):
    uow = bootstrap(session_factory=postgres_session_factory)
    uow.act_as(Actor.system())
    return uow


def test_a_change_with_no_event_is_caught(activity_guard, assembly_id, entrypoint_uow):
    with entrypoint_uow as uow:
        uow.assemblies.get(assembly_id).title = "Changed"
    message = activity_guard.failure_message()
    activity_guard.unlogged.clear()
    assert "assemblies changed" in message
    assert "SqlAlchemyUnitOfWork(session_factory), not bootstrap()" in message


def test_a_logged_change_is_not(activity_guard, assembly_id, entrypoint_uow):
    with entrypoint_uow as uow:
        uow.assemblies.get(assembly_id).title = "Changed"
        uow.record(ProjectDetailsChanged(assembly_id, changes={"title": ["Guarded", "Changed"]}))
    assert activity_guard.unlogged == []


def test_nor_is_one_rolled_back_or_only_read(activity_guard, assembly_id, entrypoint_uow):
    with entrypoint_uow as uow:
        uow.assemblies.get(assembly_id).title = "Changed"
        uow.flush()
        uow.rollback()
    with entrypoint_uow as uow:
        uow.assemblies.get(assembly_id)
    assert activity_guard.unlogged == []


def test_nor_is_what_the_public_does(activity_guard, assembly_id, entrypoint_uow):
    entrypoint_uow.act_as(Actor.public())
    with entrypoint_uow as uow:
        uow.assemblies.get(assembly_id).title = "Changed"
    assert activity_guard.unlogged == []
