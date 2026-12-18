"""ABOUTME: Tests the migration that adds the address check tables and the four respondent columns.
ABOUTME: Runs its upgrade and downgrade against PostgreSQL in a transaction that is rolled back afterwards."""

import importlib
import uuid
from collections.abc import Callable, Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Connection

migration = importlib.import_module("migrations.versions.5684a1654418_add_the_address_check_tables_and_")

NEW_TABLES = {"invited_addresses", "address_check_settings"}
NEW_COLUMNS = {"address_check_calc", "address_check_reason", "address_check_decision", "address_check_matched_id"}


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


def _respondent_columns(connection: Connection) -> dict[str, dict]:
    return {column["name"]: column for column in sa.inspect(connection).get_columns("respondents")}


def _insert_assembly(connection: Connection) -> uuid.UUID:
    assembly_id = uuid.uuid4()
    connection.execute(
        sa.text(
            """
            INSERT INTO assemblies (id, title, question, number_to_select, status, created_at, updated_at)
            VALUES (:id, 'Older project', '', 0, 'active', now(), now())
            """
        ),
        {"id": assembly_id},
    )
    return assembly_id


def _insert_respondent_as_the_previous_release_does(connection: Connection, assembly_id: uuid.UUID) -> uuid.UUID:
    """An insert that names none of the new columns, as code that does not know them would write it."""
    respondent_id = uuid.uuid4()
    connection.execute(
        sa.text(
            """
            INSERT INTO respondents (id, assembly_id, external_id, selection_status, email, source_type,
                                     attributes, comments, created_at, updated_at)
            VALUES (:id, :assembly_id, 'R1', 'POOL', '', 'MANUAL_ENTRY', '{}', '[]', now(), now())
            """
        ),
        {"id": respondent_id, "assembly_id": assembly_id},
    )
    return respondent_id


class TestAddressCheckMigration:
    def test_downgrade_removes_the_tables_and_columns(self, connection):
        _run(connection, migration.downgrade)

        assert NEW_TABLES.isdisjoint(sa.inspect(connection).get_table_names())
        assert NEW_COLUMNS.isdisjoint(_respondent_columns(connection))

    def test_upgrade_adds_them_back(self, connection):
        _run(connection, migration.downgrade)
        _run(connection, migration.upgrade)

        assert NEW_TABLES.issubset(sa.inspect(connection).get_table_names())
        columns = _respondent_columns(connection)
        assert NEW_COLUMNS.issubset(columns)
        for name in ("address_check_calc", "address_check_reason", "address_check_decision"):
            assert columns[name]["nullable"] is False
        assert columns["address_check_matched_id"]["nullable"] is True

    def test_existing_respondents_come_through_not_checked(self, connection):
        _run(connection, migration.downgrade)
        respondent_id = _insert_respondent_as_the_previous_release_does(connection, _insert_assembly(connection))

        _run(connection, migration.upgrade)

        row = connection.execute(
            sa.text(
                "SELECT address_check_calc, address_check_reason, address_check_decision, address_check_matched_id "
                "FROM respondents WHERE id = :id"
            ),
            {"id": respondent_id},
        ).one()
        assert tuple(row) == ("", "", "", None)

    def test_the_previous_release_can_still_insert_a_respondent_after_the_upgrade(self, connection):
        """The deploy runs the migration while the old code is serving: its inserts must not fail."""
        respondent_id = _insert_respondent_as_the_previous_release_does(connection, _insert_assembly(connection))

        calc = connection.execute(
            sa.text("SELECT address_check_calc FROM respondents WHERE id = :id"), {"id": respondent_id}
        ).scalar_one()
        assert calc == ""

    def test_deleting_an_invited_address_empties_the_matched_id(self, connection):
        assembly_id = _insert_assembly(connection)
        respondent_id = _insert_respondent_as_the_previous_release_does(connection, assembly_id)
        address_id = uuid.uuid4()
        connection.execute(
            sa.text(
                "INSERT INTO invited_addresses (id, assembly_id, postcode_key, postcode, lines, created_at) "
                "VALUES (:id, :assembly_id, 'AB12CD', 'AB1 2CD', '[\"12 HIGH ST\"]', now())"
            ),
            {"id": address_id, "assembly_id": assembly_id},
        )
        connection.execute(
            sa.text("UPDATE respondents SET address_check_matched_id = :address WHERE id = :id"),
            {"address": address_id, "id": respondent_id},
        )

        connection.execute(sa.text("DELETE FROM invited_addresses WHERE id = :id"), {"id": address_id})

        matched = connection.execute(
            sa.text("SELECT address_check_matched_id FROM respondents WHERE id = :id"), {"id": respondent_id}
        ).scalar_one()
        assert matched is None
