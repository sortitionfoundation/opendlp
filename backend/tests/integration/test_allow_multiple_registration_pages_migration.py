"""ABOUTME: Tests the data migration that lets projects keep the several registration pages they already have.
ABOUTME: Seeds projects through the repositories, then runs the migration's SQL against a real Postgres."""

import importlib
import uuid

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork

migration = importlib.import_module("migrations.versions.c8f400f26e07_add_allow_multiple_registration_pages_")


@pytest.fixture
def projects(postgres_session_factory):
    """Three projects as the new column's server default leaves them: no pages, one page, two pages."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        ids = {}
        for key, page_names in (("none", []), ("one", ["a"]), ("two", ["a", "b"])):
            assembly = Assembly(title=f"Project with {key}", question="?", number_to_select=10)
            uow.assemblies.add(assembly)
            for name in page_names:
                uow.registration_pages.add(RegistrationPage(assembly_id=assembly.id, name=name))
            ids[key] = assembly.id
        uow.commit()
    return ids


def _upgrade(session_factory) -> None:
    session = session_factory()
    try:
        session.execute(migration.ALLOW_WHERE_SEVERAL_PAGES_EXIST)
        session.commit()
    finally:
        session.close()


def _allows_multiple(session_factory, assembly_id: uuid.UUID) -> bool:
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        return uow.assemblies.get(assembly_id).allow_multiple_registration_pages


class TestAllowMultipleRegistrationPagesMigration:
    def test_a_project_with_several_pages_is_allowed_them(self, postgres_session_factory, projects):
        _upgrade(postgres_session_factory)

        assert _allows_multiple(postgres_session_factory, projects["two"]) is True

    def test_a_project_with_one_page_or_none_stays_limited_to_one(self, postgres_session_factory, projects):
        _upgrade(postgres_session_factory)

        assert _allows_multiple(postgres_session_factory, projects["one"]) is False
        assert _allows_multiple(postgres_session_factory, projects["none"]) is False
