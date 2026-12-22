"""ABOUTME: The target steward's MCP server - the steward tools over streamable HTTP on 127.0.0.1
ABOUTME: Thin: one UnitOfWork per call, as one named user; tools and schemas come from service_layer.steward.tools"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import structlog
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools import Tool
from sqlalchemy.orm import sessionmaker

from opendlp import bootstrap
from opendlp.service_layer.steward.tools import TOOLS_BY_NAME, ToolResult
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)

SERVER_NAME = "opendlp-steward"
HOST = "127.0.0.1"
DEFAULT_PORT = 8772
PATH = "/mcp"

INSTRUCTIONS = (
    "Open DLP's target steward tools. Read with list_assemblies, get_assembly and get_targets, then check a "
    "CloneSpec with propose_clone_spec. The model proposes; Open DLP validates and computes min and max. "
    "Nothing is written."
)


def build_server(user_id: uuid.UUID, uow_factory: Callable[[], AbstractUnitOfWork]) -> MCPServer:
    """An MCP server whose every tool call runs as `user_id`, in a UnitOfWork of its own that is never committed."""

    def call(name: str, **arguments: Any) -> ToolResult:
        logger.info("steward tool call", tool=name, user_id=str(user_id))
        uow = uow_factory()
        with uow:
            # No commit: the tools only read, so the context's exit rolls back.
            return TOOLS_BY_NAME[name].handler(uow, user_id, **arguments)

    def one(name: str, **arguments: Any) -> dict[str, Any]:
        result = call(name, **arguments)
        assert isinstance(result, dict)
        return result

    # The return annotations decide the structured output: a dict is sent as it
    # is, and list_assemblies's list (or error dict) is wrapped as {"result": ...}.
    def list_assemblies() -> list[dict[str, Any]] | dict[str, Any]:
        return call("list_assemblies")

    def get_assembly(assembly_id: Any) -> dict[str, Any]:
        return one("get_assembly", assembly_id=assembly_id)

    def get_targets(assembly_id: Any) -> dict[str, Any]:
        return one("get_targets", assembly_id=assembly_id)

    def propose_clone_spec(spec: Any) -> dict[str, Any]:
        return one("propose_clone_spec", spec=spec)

    functions: list[Callable[..., Any]] = [list_assemblies, get_assembly, get_targets, propose_clone_spec]
    tools = []
    for fn in functions:
        steward_tool = TOOLS_BY_NAME[fn.__name__]
        tool = Tool.from_function(fn, name=steward_tool.name, description=steward_tool.description)
        # The advertised schema is the hand-written one, not one derived from the wrapper's signature.
        tools.append(tool.model_copy(update={"parameters": steward_tool.input_schema}))
    return MCPServer(SERVER_NAME, instructions=INSTRUCTIONS, tools=tools)


def serve(user_id: uuid.UUID, port: int = DEFAULT_PORT, session_factory: sessionmaker | None = None) -> None:
    """Serve the tools at http://127.0.0.1:<port>/mcp until interrupted. Never listens beyond this machine."""
    server = build_server(user_id, lambda: bootstrap.bootstrap(session_factory=session_factory))
    server.run(transport="streamable-http", host=HOST, port=port, streamable_http_path=PATH)
