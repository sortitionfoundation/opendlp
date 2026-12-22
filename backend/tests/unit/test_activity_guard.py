"""ABOUTME: Tests for which SQL statements the activity guard takes for a change to a project
ABOUTME: tests/integration/test_activity_guard.py checks that it catches a change nobody logged"""

import pytest

from opendlp.adapters import orm
from tests.activity_guard import PROJECT_TABLES, QUIET_COLUMNS, table_written

#: Tables that are not part of a project, or are logs of their own.
NOT_WATCHED = {
    "activity_log_entries",
    "email_confirmation_tokens",
    "password_reset_tokens",
    "respondent_email_send_records",
    "selection_run_records",
    "totp_verification_attempts",
    "two_factor_audit_log",
    "user_backup_codes",
    "user_invites",
    "user_signup_surveys",
    "users",
}


@pytest.mark.parametrize(
    ("statement", "table"),
    [
        ("INSERT INTO respondents (id, eligible) VALUES (%(id)s, %(eligible)s)", "respondents"),
        ("DELETE FROM invited_addresses WHERE invited_addresses.id = %(id)s", "invited_addresses"),
        ("UPDATE assemblies SET title=%(title)s, updated_at=%(updated_at)s WHERE assemblies.id = %(id)s", "assemblies"),
        ("UPDATE respondents SET attributes=(respondents.attributes - %(key)s)", "respondents"),
        ("UPDATE assemblies SET questions_updated_at=%(a)s, updated_at=%(b)s WHERE assemblies.id = %(id)s", ""),
        ("INSERT INTO selection_settings (id) VALUES (%(id)s)", ""),
        ("UPDATE selection_settings SET id_column=%(id_column)s WHERE id = %(id)s", "selection_settings"),
        ("INSERT INTO selection_run_records (task_id) VALUES (%(task_id)s)", ""),
        ("SELECT assemblies.id FROM assemblies", ""),
    ],
)
def test_which_statements_change_a_project(statement, table):
    assert table_written(statement) == table


def test_every_table_is_watched_or_known_not_to_be():
    """A table added later has to be put on one side or the other."""
    assert set(orm.metadata.tables) == set(PROJECT_TABLES) | NOT_WATCHED


def test_the_columns_left_out_exist():
    for table, columns in QUIET_COLUMNS.items():
        if table != "*":
            assert columns <= set(orm.metadata.tables[table].columns.keys())
