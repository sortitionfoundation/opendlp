"""ABOUTME: Integration tests for the activity log against PostgreSQL
ABOUTME: Covers entries sharing the transaction of their change, and what outlives what"""

from dataclasses import dataclass
from typing import ClassVar

import pytest

from opendlp.adapters import orm
from opendlp.domain.activity_events import ActivityEvent
from opendlp.domain.activity_log import Actor
from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole


@dataclass(frozen=True)
class SomethingHappened(ActivityEvent):
    activity_type: ClassVar[str] = "test.something"

    count: int = 0


@pytest.fixture
def user_id(postgres_uow_factory):
    user = User(
        email="sam@example.com",
        global_role=GlobalRole.ADMIN,
        password_hash="hash",  # pragma: allowlist secret
    )
    user_id = user.id
    with postgres_uow_factory() as uow:
        uow.users.add(user)
    return user_id


def _actors(postgres_uow_factory):
    """The kind and user id of the actor behind each entry in the log."""
    with postgres_uow_factory() as uow:
        return [(entry.actor_kind, entry.actor_user_id) for entry in uow.activity_log.all()]


def _uow_for(postgres_uow_factory, user_id):
    uow = postgres_uow_factory()
    uow.act_as(Actor.user(user_id))
    return uow


def test_a_new_project_and_its_entries_commit_together_in_order(postgres_uow_factory, user_id):
    with _uow_for(postgres_uow_factory, user_id) as uow:
        assembly = Assembly(title="Climate")
        assembly_id = assembly.id
        uow.assemblies.add(assembly)
        for count in range(5):
            uow.record(SomethingHappened(assembly.id, count))

    with postgres_uow_factory() as uow:
        entries = uow.activity_log.list_for_assembly(assembly_id, include_personal_data=False)
        assert [entry.details["count"] for entry in entries] == [4, 3, 2, 1, 0]
        assert {entry.actor_user_id for entry in entries} == {user_id}


def test_a_failure_rolls_both_back(postgres_uow_factory, user_id):
    with pytest.raises(ValueError, match="boom"), _uow_for(postgres_uow_factory, user_id) as uow:  # noqa: PT012
        assembly = Assembly(title="Climate")
        uow.assemblies.add(assembly)
        uow.record(SomethingHappened(assembly.id))
        raise ValueError("boom")

    assert _actors(postgres_uow_factory) == []


def test_an_entry_outlives_its_user_but_not_its_project(postgres_uow_factory, postgres_session, user_id):
    with _uow_for(postgres_uow_factory, user_id) as uow:
        assembly = Assembly(title="Climate")
        uow.assemblies.add(assembly)
        uow.record(SomethingHappened(assembly.id))

    postgres_session.execute(orm.users.delete())
    postgres_session.commit()
    assert _actors(postgres_uow_factory) == [("user", None)]

    postgres_session.execute(orm.assemblies.delete())
    postgres_session.commit()
    assert _actors(postgres_uow_factory) == []
