"""ABOUTME: Tests the migration that adds the search key columns to the invited addresses.
ABOUTME: Runs its upgrade and downgrade against PostgreSQL in a transaction that is rolled back afterwards."""

import importlib
import uuid
from collections.abc import Callable, Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Connection

migration = importlib.import_module("migrations.versions.f79de85a9c26_add_search_keys_to_invited_addresses")

NEW_COLUMNS = {"number_parts", "word_starts"}
NEW_INDEXES = {"ix_invited_addresses_number_parts", "ix_invited_addresses_word_starts"}


@pytest.fixture
def connection(postgres_engine, postgres_session_factory) -> Iterator[Connection]:
    """A connection whose schema changes are undone at the end: PostgreSQL's DDL is transactional.

    The test database's tables are made from the current models, so they start
    with the migration already applied.
    """
    with postgres_engine.connect() as conn:
        transaction = conn.begin()
        try:
            yield conn
        finally:
            transaction.rollback()


def _run(connection: Connection, step: Callable[[], None]) -> None:
    """Run the migration's upgrade() or downgrade() on this connection, as alembic would."""
    with Operations.context(MigrationContext.configure(connection)):
        step()


def _columns(connection: Connection) -> set[str]:
    return {column["name"] for column in sa.inspect(connection).get_columns("invited_addresses")}


def _indexes(connection: Connection) -> set[str]:
    return {index["name"] for index in sa.inspect(connection).get_indexes("invited_addresses")}


def _insert_address_as_the_previous_release_does(connection: Connection) -> uuid.UUID:
    """An insert that names neither new column, as code that does not know them would write it."""
    assembly_id, address_id = uuid.uuid4(), uuid.uuid4()
    connection.execute(
        sa.text(
            """
            INSERT INTO assemblies (id, title, question, number_to_select, status, created_at, updated_at)
            VALUES (:id, 'Older project', '', 0, 'active', now(), now())
            """
        ),
        {"id": assembly_id},
    )
    connection.execute(
        sa.text(
            "INSERT INTO invited_addresses (id, assembly_id, postcode_key, postcode, lines, created_at) "
            "VALUES (:id, :assembly_id, 'AB12CD', 'AB1 2CD', '[\"12 HIGH ST\"]', now())"
        ),
        {"id": address_id, "assembly_id": assembly_id},
    )
    return address_id


def _keys(connection: Connection, address_id: uuid.UUID) -> tuple[list[str], list[str]]:
    row = connection.execute(
        sa.text("SELECT number_parts, word_starts FROM invited_addresses WHERE id = :id"), {"id": address_id}
    ).one()
    return (row[0], row[1])


class TestSearchKeysMigration:
    def test_downgrade_removes_the_columns_and_indexes(self, connection):
        _run(connection, migration.downgrade)

        assert NEW_COLUMNS.isdisjoint(_columns(connection))
        assert NEW_INDEXES.isdisjoint(_indexes(connection))

    def test_upgrade_adds_them_back(self, connection):
        _run(connection, migration.downgrade)
        _run(connection, migration.upgrade)

        assert NEW_COLUMNS.issubset(_columns(connection))
        assert NEW_INDEXES.issubset(_indexes(connection))

    def test_an_address_stored_before_comes_through_with_no_keys(self, connection):
        _run(connection, migration.downgrade)
        address_id = _insert_address_as_the_previous_release_does(connection)

        _run(connection, migration.upgrade)

        assert _keys(connection, address_id) == ([], [])

    def test_the_previous_release_can_still_insert_an_address_after_the_upgrade(self, connection):
        """The deploy runs the migration while the old code is serving: its inserts must not fail."""
        assert _keys(connection, _insert_address_as_the_previous_release_does(connection)) == ([], [])
