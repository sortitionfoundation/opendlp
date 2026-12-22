"""ABOUTME: Works out what changed between two readings of a project's targets
ABOUTME: The result is what the activity log stores when targets are edited"""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from opendlp.domain.activity_log import changed_values
from opendlp.domain.targets import TargetCategory


@dataclass(frozen=True)
class _TargetReading:
    name: str
    fields: dict[str, Any]
    values: dict[uuid.UUID | None, dict[str, Any]]


TargetsReading = Mapping[uuid.UUID, _TargetReading]


def read_targets(categories: Iterable[TargetCategory]) -> TargetsReading:
    """The targets as they stand and in their order, copied so that a later edit does not reach them."""
    return {
        category.id: _TargetReading(
            name=category.name,
            fields={"name": category.name, "comment": category.comment, "source_url": category.source_url},
            values={
                value.value_id: {
                    "name": value.value,
                    "min": value.min,
                    "max": value.max,
                    "percentage": value.percentage_target,
                    "comment": value.comment,
                }
                for value in category.values
            },
        )
        for category in sorted(categories, key=lambda category: category.sort_order)
    }


def target_changes(before: TargetsReading, after: TargetsReading) -> dict[str, Any]:
    """The names of targets added and removed, and what changed in each of the others. Empty if nothing did.

    ``{"added": [...], "removed": [...], "reordered": True, "changed": {target: {field: change, "values": {...}}}}``,
    where ``values`` has the same shape again for the values of that target. A
    changed target or value is listed under the name it has now.
    """
    changes: dict[str, Any] = {
        "added": [target.name for key, target in after.items() if key not in before],
        "removed": [target.name for key, target in before.items() if key not in after],
        "changed": {
            target.name: change
            for key, target in after.items()
            if key in before and (change := _target_change(before[key], target))
        },
    }
    order_before = [key for key in before if key in after]
    if order_before != [key for key in after if key in before]:
        changes["reordered"] = True
    return {key: value for key, value in changes.items() if value}


def _target_change(before: _TargetReading, after: _TargetReading) -> dict[str, Any]:
    values = {
        "added": [value["name"] for key, value in after.values.items() if key not in before.values],
        "removed": [value["name"] for key, value in before.values.items() if key not in after.values],
        "changed": {
            value["name"]: change
            for key, value in after.values.items()
            if key in before.values and (change := changed_values(before.values[key], value))
        },
    }
    value_changes = {key: value for key, value in values.items() if value}
    change = changed_values(before.fields, after.fields)
    return {**change, "values": value_changes} if value_changes else change
