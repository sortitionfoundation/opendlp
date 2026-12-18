"""ABOUTME: Unit tests for the `opendlp steward` CLI commands that need no database
ABOUTME: With FF_STEWARD off, `steward mcp` stops at once with a one-line reason"""

import pytest
from click.testing import CliRunner

from opendlp.entrypoints.cli import cli
from opendlp.feature_flags import reload_flags


@pytest.fixture
def steward_flag_off(monkeypatch):
    monkeypatch.delenv("FF_STEWARD", raising=False)
    reload_flags()
    yield
    monkeypatch.undo()
    reload_flags()


def test_mcp_refuses_with_the_flag_off(steward_flag_off):
    result = CliRunner().invoke(cli, ["steward", "mcp", "--user-email", "admin@example.com"])

    assert result.exit_code == 1
    assert result.output.strip().splitlines() == ["✗ The steward is switched off: set FF_STEWARD=true to run it."]


def test_mcp_needs_a_user_email():
    result = CliRunner().invoke(cli, ["steward", "mcp"])

    assert result.exit_code == 2
    assert "--user-email" in result.output
