"""ABOUTME: Unit tests for the steward's MCP server module, which needs the optional `steward` dependency group
ABOUTME: It lists the four tools with their hand-written schemas and runs a call as the named user, writing nothing"""

import asyncio
import json

import pytest

pytest.importorskip("mcp", reason="the MCP server needs the optional `steward` dependency group")

from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.entrypoints.mcp.server import SERVER_NAME, build_server
from opendlp.service_layer.steward.tools import TOOLS
from tests.fakes import FakeStore, FakeUnitOfWork


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def admin_id(store):
    with FakeUnitOfWork(store) as uow:
        admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin)
        uow.assemblies.add(Assembly(title="Northgate 2025", number_to_select=30))
        uow.commit()
    return admin.id


def test_lists_the_four_tools_with_their_hand_written_schemas(store, admin_id):
    server = build_server(admin_id, lambda: FakeUnitOfWork(store))

    listed = asyncio.run(server.list_tools())

    assert server.name == SERVER_NAME
    assert [(t.name, t.description, t.input_schema) for t in listed] == [
        (t.name, t.description, t.input_schema) for t in TOOLS
    ]


def test_a_call_runs_as_the_named_user_and_commits_nothing(store, admin_id):
    opened = []

    def uow_factory():
        opened.append(FakeUnitOfWork(store))
        return opened[-1]

    server = build_server(admin_id, uow_factory)

    result = asyncio.run(server.call_tool("list_assemblies", {}))

    text = "".join(block.text for block in result.content if hasattr(block, "text"))
    assert "Northgate 2025" in json.dumps(result.structured_content) + text
    assert len(opened) == 1
    assert not opened[0].committed
