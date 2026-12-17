"""ABOUTME: The target steward's tools - reads over existing services and a proposal check that writes nothing
ABOUTME: Each tool takes an open UnitOfWork and the acting user's id, and answers errors as dicts, never by raising"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from opendlp.domain.assembly import Assembly
from opendlp.domain.targets import TargetCategory
from opendlp.service_layer import assembly_service, target_service
from opendlp.service_layer.exceptions import InsufficientPermissions, NotFoundError, OpenDLPError
from opendlp.service_layer.steward.clone_spec import (
    CLONE_SPEC_SCHEMA,
    SpecError,
    clone_spec_to_dict,
    parse_clone_spec,
)
from opendlp.service_layer.steward.resolve import diff_text, resolve
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork

ToolResult = dict[str, Any] | list[dict[str, Any]]


@dataclass(frozen=True)
class StewardTool:
    """A tool as a client sees it, and the function behind it.

    `handler(uow, user_id, **arguments)` expects the UnitOfWork's context to be
    open; the entrypoint opens one per call.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., ToolResult]


def _error(message: str, problems: list[str] | None = None) -> dict[str, Any]:
    return {"error": message, "problems": problems or []}


def _service_error(exc: OpenDLPError) -> dict[str, Any]:
    """A service refusal in words safe to hand on - never the exception's own text."""
    if isinstance(exc, InsufficientPermissions):
        return _error(exc.user_msg())
    if isinstance(exc, NotFoundError):
        return _error("Not found: no such assembly, or the acting user may not see it.")
    return _error(exc.user_msg())


def _parse_id(assembly_id: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(assembly_id))
    except ValueError:
        return None


def _assembly_dict(a: Assembly) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "title": a.title,
        "question": a.question,
        "number_to_select": a.number_to_select,
        "status": a.status.value,
    }


def _category_dict(c: TargetCategory) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "name": c.name,
        "comment": c.comment,
        "source_url": c.source_url,
        "values": [
            {
                "value": v.value,
                "percentage": v.percentage_target,
                "min": v.min,
                "max": v.max,
                "comment": v.comment,
            }
            for v in c.values
        ],
    }


def list_assemblies(uow: AbstractUnitOfWork, user_id: uuid.UUID) -> ToolResult:
    try:
        return [_assembly_dict(a) for a in assembly_service.get_user_accessible_assemblies(uow, user_id)]
    except OpenDLPError as exc:
        return _service_error(exc)


def get_assembly(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: str) -> dict[str, Any]:
    parsed = _parse_id(assembly_id)
    if parsed is None:
        return _error(f"'{assembly_id}' is not an assembly id; take one from list_assemblies.")
    try:
        return _assembly_dict(assembly_service.get_assembly_with_permissions(uow, parsed, user_id))
    except OpenDLPError as exc:
        return _service_error(exc)


def get_targets(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: str) -> dict[str, Any]:
    parsed = _parse_id(assembly_id)
    if parsed is None:
        return _error(f"'{assembly_id}' is not an assembly id; take one from list_assemblies.")
    try:
        categories = target_service.get_targets_for_assembly(uow, user_id, parsed)
    except OpenDLPError as exc:
        return _service_error(exc)
    return {"assembly_id": str(parsed), "categories": [_category_dict(c) for c in categories]}


def new_proposal_id() -> str:
    """A timestamp and a short random part. Open DLP keeps nothing under it; the client does."""
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def propose_clone_spec(uow: AbstractUnitOfWork, user_id: uuid.UUID, spec: object) -> dict[str, Any]:
    """Check a spec and resolve it as the acting user. Stores nothing and writes nothing."""
    try:
        parsed = parse_clone_spec(spec)
    except SpecError as exc:
        return _error("invalid spec", exc.problems)

    def read_targets(assembly_id: uuid.UUID) -> list[TargetCategory]:
        return target_service.get_targets_for_assembly(uow, user_id, assembly_id)

    try:
        resolved = resolve(parsed, read_targets)
    except SpecError as exc:
        return _error(str(exc), exc.problems)
    except OpenDLPError as exc:
        return _service_error(exc)

    return {
        "proposal_id": new_proposal_id(),
        "diff": diff_text(parsed, resolved),
        "categories": len(resolved),
        "values": sum(len(c.values) for c in resolved),
        "resolved": [c.to_dict() for c in resolved],
        "spec": clone_spec_to_dict(parsed),
    }


_ASSEMBLY_ID_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"assembly_id": {"type": "string", "description": "An assembly id from list_assemblies"}},
    "required": ["assembly_id"],
    "additionalProperties": False,
}

TOOLS: tuple[StewardTool, ...] = (
    StewardTool(
        name="list_assemblies",
        description=(
            "List the assemblies (projects) the acting user may see: id, title, question, number_to_select, "
            "status. Use it to turn a name the organiser typed into an assembly id. Never guess an id; "
            "if a name matches none or several, ask the organiser."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=list_assemblies,
    ),
    StewardTool(
        name="get_assembly",
        description=("One assembly's title, question, number_to_select and status, if the acting user may view it."),
        input_schema=_ASSEMBLY_ID_SCHEMA,
        handler=get_assembly,
    ),
    StewardTool(
        name="get_targets",
        description=(
            "The target categories of one assembly, with every value's percentage, min, max and comment. "
            "These are the only numbers you may use: never invent one. A percentage is null when the "
            "organiser typed min and max by hand; Open DLP then derives it from them. Read the targets of "
            "every source before proposing."
        ),
        input_schema=_ASSEMBLY_ID_SCHEMA,
        handler=get_targets,
    ),
    StewardTool(
        name="propose_clone_spec",
        description=(
            "Check a CloneSpec and resolve it against its source assemblies, as the acting user. Returns a "
            "proposal id, the diff the organiser reviews, the resolved categories and the spec as checked; "
            "or an error with the problems to fix. Nothing is stored and no target is written.\n"
            "Each category is either 'from' (copy a source category, optionally with drop_values, "
            "rename_values, rename_category, comment) or 'new' (a name and values with percentages that sum "
            "to 100, which must come from the organiser; if they gave none, ask rather than estimate). "
            "Percentages of copied values carry over from the source; after a drop the rest are scaled back "
            "to 100. Do not compute min or max: Open DLP computes them for the new seat count. If an error "
            "comes back, fix exactly what it names and call again."
        ),
        input_schema={
            "type": "object",
            "properties": {"spec": CLONE_SPEC_SCHEMA},
            "required": ["spec"],
            "additionalProperties": False,
        },
        handler=propose_clone_spec,
    ),
)

TOOLS_BY_NAME: dict[str, StewardTool] = {tool.name: tool for tool in TOOLS}
