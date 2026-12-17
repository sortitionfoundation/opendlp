"""ABOUTME: The CloneSpec - what a model proposes for a new project's targets - and its parser
ABOUTME: Plain dataclasses; parse_clone_spec checks a JSON dict and reports every problem by field path"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: How far a new category's percentages may stray from 100 and still be accepted.
NEW_CATEGORY_TOLERANCE = 1.0

TARGET_MODES = ("new_assembly",)


class SpecError(ValueError):
    """A spec that cannot be used. Each problem says what to fix, so a model can act on it."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class SourceRef:
    assembly_id: str
    category: str


@dataclass(frozen=True)
class ValueSpec:
    value: str
    percentage: float
    comment: str = ""


@dataclass(frozen=True)
class NewCategory:
    name: str
    values: list[ValueSpec]
    comment: str = ""
    source_url: str = ""


@dataclass(frozen=True)
class CategorySpec:
    """One target of the new project: copied from a source (`from_`) or created (`new`), never both."""

    from_: SourceRef | None = None
    new: NewCategory | None = None
    rename_category: str = ""
    drop_values: list[str] = field(default_factory=list)
    rename_values: dict[str, str] = field(default_factory=dict)
    #: None keeps the source category's comment; a string replaces it.
    comment: str | None = None


@dataclass(frozen=True)
class TargetAssembly:
    title: str
    number_to_select: int
    question: str = ""
    mode: str = "new_assembly"


@dataclass(frozen=True)
class CloneSpec:
    target: TargetAssembly
    categories: list[CategorySpec]
    notes: str = ""


# ---- parsing ----


class _Problems:
    """Collects "field.path: message" lines while a spec is walked."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, path: str, message: str) -> None:
        self.lines.append(f"{path}: {message}" if path else message)

    def obj(self, data: object, path: str, allowed: set[str]) -> dict[str, Any] | None:
        if not isinstance(data, dict):
            self.add(path, "must be an object")
            return None
        for key in sorted(set(data) - allowed):
            self.add(_join(path, key), "unknown field")
        return data

    def text(self, data: dict[str, Any], key: str, path: str, required: bool = False, default: str = "") -> str:
        if key not in data or data[key] is None:
            if required:
                self.add(_join(path, key), "is required")
            return default
        value = data[key]
        if not isinstance(value, str):
            self.add(_join(path, key), "must be a string")
            return default
        return value

    def text_list(self, data: dict[str, Any], key: str, path: str) -> list[str]:
        value = data.get(key)
        if value is None:
            return []
        if not isinstance(value, list):
            self.add(_join(path, key), "must be a list of strings")
            return []
        out = []
        for i, item in enumerate(value):
            if isinstance(item, str):
                out.append(item)
            else:
                self.add(_join(path, key, i), "must be a string")
        return out

    def text_map(self, data: dict[str, Any], key: str, path: str) -> dict[str, str]:
        value = data.get(key)
        if value is None:
            return {}
        if not isinstance(value, dict):
            self.add(_join(path, key), "must be an object mapping old names to new ones")
            return {}
        out = {}
        for old, new in value.items():
            if isinstance(new, str):
                out[str(old)] = new
            else:
                self.add(_join(path, key, old), "must be a string")
        return out


def _join(*parts: object) -> str:
    return ".".join(str(p) for p in parts if p != "")


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def parse_clone_spec(data: object) -> CloneSpec:
    """Turn a JSON-shaped dict into a CloneSpec, or raise SpecError listing every problem found."""
    problems = _Problems()
    root = problems.obj(data, "", {"target", "categories", "notes"})
    if root is None:
        raise SpecError(problems.lines)

    target = _parse_target(problems, root.get("target"))
    notes = problems.text(root, "notes", "")

    categories: list[CategorySpec] = []
    raw_categories = root.get("categories")
    if not isinstance(raw_categories, list):
        problems.add("categories", "must be a list" if "categories" in root else "is required")
    elif not raw_categories:
        problems.add("categories", "needs at least one category")
    else:
        for i, raw in enumerate(raw_categories):
            parsed = _parse_category(problems, raw, f"categories.{i}")
            if parsed is not None:
                categories.append(parsed)

    if problems.lines or target is None:
        raise SpecError(problems.lines)
    return CloneSpec(target=target, categories=categories, notes=notes)


def _parse_target(problems: _Problems, data: object) -> TargetAssembly | None:
    if data is None:
        problems.add("target", "is required")
        return None
    raw = problems.obj(data, "target", {"mode", "title", "number_to_select", "question"})
    if raw is None:
        return None
    mode = problems.text(raw, "mode", "target", default="new_assembly")
    if mode not in TARGET_MODES:
        problems.add("target.mode", f"must be one of {list(TARGET_MODES)}")
    title = problems.text(raw, "title", "target", required=True)
    if "title" in raw and isinstance(raw["title"], str) and not title.strip():
        problems.add("target.title", "must not be empty")
    question = problems.text(raw, "question", "target")
    seats = raw.get("number_to_select")
    number_to_select = 0
    if seats is None:
        problems.add("target.number_to_select", "is required")
    elif not isinstance(seats, int) or isinstance(seats, bool):
        problems.add("target.number_to_select", "must be a whole number")
    elif seats <= 0:
        problems.add("target.number_to_select", "must be greater than 0")
    else:
        number_to_select = seats
    return TargetAssembly(title=title, number_to_select=number_to_select, question=question, mode=mode)


def _parse_category(problems: _Problems, data: object, path: str) -> CategorySpec | None:
    raw = problems.obj(data, path, {"from", "new", "rename_category", "drop_values", "rename_values", "comment"})
    if raw is None:
        return None
    before = len(problems.lines)
    has_from = raw.get("from") is not None
    has_new = raw.get("new") is not None
    if has_from == has_new:
        problems.add(path, "a category is either copied ('from') or created ('new'), exactly one")

    source = _parse_source(problems, raw["from"], f"{path}.from") if has_from else None
    new = _parse_new(problems, raw["new"], f"{path}.new") if has_new else None
    rename_category = problems.text(raw, "rename_category", path)
    drop_values = problems.text_list(raw, "drop_values", path)
    rename_values = problems.text_map(raw, "rename_values", path)
    comment = problems.text(raw, "comment", path) if raw.get("comment") is not None else None

    if has_new and (drop_values or rename_values):
        problems.add(path, "drop_values/rename_values apply to copied categories only")
    both = {v.lower() for v in drop_values} & {k.lower() for k in rename_values}
    if both:
        problems.add(path, f"values both dropped and renamed: {sorted(both)}")

    if len(problems.lines) > before:
        return None
    return CategorySpec(
        from_=source,
        new=new,
        rename_category=rename_category,
        drop_values=drop_values,
        rename_values=rename_values,
        comment=comment,
    )


def _parse_source(problems: _Problems, data: object, path: str) -> SourceRef | None:
    raw = problems.obj(data, path, {"assembly_id", "category"})
    if raw is None:
        return None
    return SourceRef(
        assembly_id=problems.text(raw, "assembly_id", path, required=True),
        category=problems.text(raw, "category", path, required=True),
    )


def _parse_new(problems: _Problems, data: object, path: str) -> NewCategory | None:
    raw = problems.obj(data, path, {"name", "values", "comment", "source_url"})
    if raw is None:
        return None
    name = problems.text(raw, "name", path, required=True)
    values: list[ValueSpec] = []
    raw_values = raw.get("values")
    if not isinstance(raw_values, list):
        problems.add(f"{path}.values", "must be a list" if "values" in raw else "is required")
    elif not raw_values:
        problems.add(f"{path}.values", "needs at least one value")
    else:
        for i, raw_value in enumerate(raw_values):
            value = _parse_value(problems, raw_value, f"{path}.values.{i}")
            if value is not None:
                values.append(value)

    if values and len(values) == len(raw_values or []):
        total = sum(v.percentage for v in values)
        if abs(total - 100) > NEW_CATEGORY_TOLERANCE:
            problems.add(path, f"percentages of new category '{name}' sum to {total:g}, not 100")
        names = [v.value.strip().lower() for v in values]
        if len(set(names)) != len(names):
            problems.add(path, f"new category '{name}' repeats a value")

    return NewCategory(
        name=name,
        values=values,
        comment=problems.text(raw, "comment", path),
        source_url=problems.text(raw, "source_url", path),
    )


def _parse_value(problems: _Problems, data: object, path: str) -> ValueSpec | None:
    raw = problems.obj(data, path, {"value", "percentage", "comment"})
    if raw is None:
        return None
    before = len(problems.lines)
    value = problems.text(raw, "value", path, required=True)
    raw_percentage = raw.get("percentage")
    percentage = 0.0
    if raw_percentage is None:
        problems.add(f"{path}.percentage", "is required")
    elif not _is_number(raw_percentage):
        problems.add(f"{path}.percentage", "must be a number")
    elif not 0 <= raw_percentage <= 100:
        problems.add(f"{path}.percentage", "must be between 0 and 100")
    else:
        percentage = float(raw_percentage)
    comment = problems.text(raw, "comment", path)
    if len(problems.lines) > before:
        return None
    return ValueSpec(value=value, percentage=percentage, comment=comment)


def clone_spec_to_dict(spec: CloneSpec) -> dict[str, Any]:
    """The spec in its JSON shape, with every default filled in - what the client should keep."""
    return {
        "target": {
            "mode": spec.target.mode,
            "title": spec.target.title,
            "number_to_select": spec.target.number_to_select,
            "question": spec.target.question,
        },
        "categories": [_category_to_dict(c) for c in spec.categories],
        "notes": spec.notes,
    }


def _category_to_dict(category: CategorySpec) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if category.from_ is not None:
        out["from"] = {"assembly_id": category.from_.assembly_id, "category": category.from_.category}
        out["drop_values"] = list(category.drop_values)
        out["rename_values"] = dict(category.rename_values)
    if category.new is not None:
        out["new"] = {
            "name": category.new.name,
            "values": [
                {"value": v.value, "percentage": v.percentage, "comment": v.comment} for v in category.new.values
            ],
            "comment": category.new.comment,
            "source_url": category.new.source_url,
        }
    out["rename_category"] = category.rename_category
    out["comment"] = category.comment
    return out


# ---- the JSON schema a tool client sees ----

_STRING = {"type": "string"}

_VALUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "value": _STRING,
        "percentage": {"type": "number", "minimum": 0, "maximum": 100},
        "comment": _STRING,
    },
    "required": ["value", "percentage"],
    "additionalProperties": False,
}

CLONE_SPEC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "target": {
            "type": "object",
            "description": "The new project the targets are for.",
            "properties": {
                "mode": {"type": "string", "enum": list(TARGET_MODES)},
                "title": {"type": "string", "minLength": 1},
                "number_to_select": {"type": "integer", "exclusiveMinimum": 0},
                "question": _STRING,
            },
            "required": ["title", "number_to_select"],
            "additionalProperties": False,
        },
        "categories": {
            "type": "array",
            "minItems": 1,
            "description": "One entry per target: either 'from' (copy) or 'new' (create), never both.",
            "items": {
                "type": "object",
                "properties": {
                    "from": {
                        "type": "object",
                        "description": "Copy a category from a project the acting user may view.",
                        "properties": {
                            "assembly_id": {"type": "string", "description": "A project id from list_assemblies"},
                            "category": {"type": "string", "description": "Category name, case-insensitive"},
                        },
                        "required": ["assembly_id", "category"],
                        "additionalProperties": False,
                    },
                    "new": {
                        "type": "object",
                        "description": "Create a category from numbers the organiser gave. Percentages sum to 100.",
                        "properties": {
                            "name": _STRING,
                            "values": {"type": "array", "minItems": 1, "items": _VALUE_SCHEMA},
                            "comment": _STRING,
                            "source_url": _STRING,
                        },
                        "required": ["name", "values"],
                        "additionalProperties": False,
                    },
                    "rename_category": _STRING,
                    "drop_values": {"type": "array", "items": _STRING, "description": "Copied categories only"},
                    "rename_values": {
                        "type": "object",
                        "additionalProperties": _STRING,
                        "description": "Old value name to new one. Copied categories only.",
                    },
                    "comment": _STRING,
                },
                "additionalProperties": False,
            },
        },
        "notes": _STRING,
    },
    "required": ["target", "categories"],
    "additionalProperties": False,
}

#: A valid spec. The ids are placeholders for ids read with list_assemblies.
CLONE_SPEC_EXAMPLE: dict[str, Any] = {
    "target": {"mode": "new_assembly", "title": "Riverside 2027", "number_to_select": 60},
    "categories": [
        {"from": {"assembly_id": "00000000-0000-0000-0000-000000000001", "category": "Gender"}},
        {
            "from": {"assembly_id": "00000000-0000-0000-0000-000000000001", "category": "Age"},
            "drop_values": ["16-17"],
            "rename_values": {"65+": "65 and over"},
        },
        {
            "from": {"assembly_id": "00000000-0000-0000-0000-000000000002", "category": "District"},
            "drop_values": ["Hillside"],
            "comment": "Hillside is outside the new area.",
        },
        {
            "new": {
                "name": "Housing tenure",
                "values": [
                    {"value": "Owner", "percentage": 62},
                    {"value": "Renter", "percentage": 38},
                ],
            }
        },
    ],
    "notes": "16-17 dropped: the new assembly is 18+.",
}
