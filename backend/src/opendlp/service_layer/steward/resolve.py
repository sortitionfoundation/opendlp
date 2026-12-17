"""ABOUTME: Resolves a CloneSpec against its source projects into concrete target categories
ABOUTME: Percentages come from the sources, min/max from Open DLP's own maths; also the review diff and save payload"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from opendlp.domain.targets import TargetCategory, min_max_for_percentage, percentages_from_minmax
from opendlp.service_layer.steward.clone_spec import CategorySpec, CloneSpec, SpecError
from opendlp.service_layer.target_service import TargetCategoryEdit, TargetValueEdit

#: Reads one project's target categories as the acting user, refusing what they may not view.
ReadTargets = Callable[[uuid.UUID], list[TargetCategory]]


@dataclass
class ResolvedValue:
    value: str
    percentage: float
    min: int
    max: int
    comment: str = ""
    note: str = ""  # what changed, for the diff


@dataclass
class ResolvedCategory:
    name: str
    values: list[ResolvedValue]
    comment: str = ""
    source_url: str = ""
    origin: str = ""  # "copied from assembly <id> / '<category>'" or "new"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "origin": self.origin,
            "notes": list(self.notes),
            "comment": self.comment,
            "source_url": self.source_url,
            "values": [asdict(v) for v in self.values],
        }


def _source_percentages(category: TargetCategory) -> list[float]:
    stated = [v.percentage_target for v in category.values]
    if all(p is not None for p in stated):
        return [float(p) for p in stated if p is not None]
    return percentages_from_minmax([(v.min, v.max) for v in category.values])


def _fail(message: str) -> SpecError:
    return SpecError([message])


def _resolve_copy(spec: CategorySpec, read_targets: ReadTargets, n: int) -> ResolvedCategory:
    assert spec.from_ is not None
    try:
        assembly_id = uuid.UUID(spec.from_.assembly_id)
    except ValueError as exc:
        raise _fail(f"'{spec.from_.assembly_id}' is not an assembly id") from exc
    categories = read_targets(assembly_id)
    wanted = spec.from_.category.strip().lower()
    match = next((c for c in categories if c.name.lower() == wanted), None)
    if match is None:
        have = ", ".join(c.name for c in categories) or "none"
        raise _fail(f"assembly {assembly_id} has no target '{spec.from_.category}' (it has: {have})")

    pcts = _source_percentages(match)
    drop = {d.strip().lower() for d in spec.drop_values}
    rename = {k.strip().lower(): v for k, v in spec.rename_values.items()}
    known = {v.value.lower() for v in match.values}
    for name in sorted(drop | set(rename)):
        if name not in known:
            have = ", ".join(v.value for v in match.values)
            raise _fail(f"'{match.name}' has no value '{name}' to drop or rename (it has: {have})")

    kept = [(v, p) for v, p in zip(match.values, pcts, strict=True) if v.value.lower() not in drop]
    if not kept:
        raise _fail(f"every value of '{match.name}' was dropped")
    notes: list[str] = []
    dropped_pct = sum(p for v, p in zip(match.values, pcts, strict=True) if v.value.lower() in drop)
    scale = 1.0
    kept_total = sum(p for _, p in kept)
    if drop and kept_total > 0:
        scale = 100.0 / kept_total
        notes.append(f"dropped {sorted(drop)} ({dropped_pct:g}%); remaining values scaled x{scale:.3f}")

    values = []
    for v, p in kept:
        pct = round(p * scale, 1)
        lo, hi = min_max_for_percentage(pct, n)
        new_name = rename.get(v.value.lower(), v.value)
        note = ""
        if new_name != v.value:
            note = f"renamed from '{v.value}'"
        if (lo, hi) != (v.min, v.max):
            note = (note + "; " if note else "") + f"min/max {v.min}/{v.max} -> {lo}/{hi} for {n} seats"
        values.append(ResolvedValue(new_name, pct, lo, hi, v.comment, note))

    return ResolvedCategory(
        name=spec.rename_category.strip() or match.name,
        values=values,
        comment=spec.comment if spec.comment is not None else match.comment,
        source_url=match.source_url,
        origin=f"copied from assembly {assembly_id} / '{match.name}'",
        notes=notes,
    )


def _resolve_new(spec: CategorySpec, n: int) -> ResolvedCategory:
    assert spec.new is not None
    values = []
    for v in spec.new.values:
        lo, hi = min_max_for_percentage(v.percentage, n)
        values.append(ResolvedValue(v.value.strip(), v.percentage, lo, hi, v.comment, "new"))
    return ResolvedCategory(
        name=spec.rename_category.strip() or spec.new.name.strip(),
        values=values,
        comment=spec.new.comment,
        source_url=spec.new.source_url,
        origin="new",
    )


def resolve(spec: CloneSpec, read_targets: ReadTargets) -> list[ResolvedCategory]:
    """Turn a spec into concrete categories. Raises SpecError with a message the model can act on.

    A service error from `read_targets` (a project the user may not view, or that
    does not exist) is not caught here: the caller reports it.
    """
    n = spec.target.number_to_select
    out = [_resolve_copy(c, read_targets, n) if c.from_ else _resolve_new(c, n) for c in spec.categories]
    names = [c.name.lower() for c in out]
    dupes = sorted({x for x in names if names.count(x) > 1})
    if dupes:
        raise _fail(f"resulting assembly would have two targets named {dupes}; use rename_category")
    return out


def diff_text(spec: CloneSpec, resolved: list[ResolvedCategory]) -> str:
    """The table the organiser reviews before approving."""
    lines = [f"New assembly: {spec.target.title} - {spec.target.number_to_select} seats"]
    for c in resolved:
        lines.append(f"\n{c.name}  ({c.origin})")
        lines.extend(f"  ! {note}" for note in c.notes)
        for v in c.values:
            tail = f"   <- {v.note}" if v.note else ""
            lines.append(f"  {v.value:<28} {v.percentage:>5.1f}%   min {v.min:>3}  max {v.max:>3}{tail}")
    if spec.notes:
        lines.append(f"\nNotes: {spec.notes}")
    return "\n".join(lines)


def to_edits(resolved: list[ResolvedCategory]) -> list[TargetCategoryEdit]:
    """The `target_service.save_all_targets` payload for a resolved spec - for the apply step, not called yet."""
    return [
        TargetCategoryEdit(
            category_id=None,
            name=c.name,
            comment=c.comment,
            source_url=c.source_url,
            sort_order=i,
            form_id=f"c{i}",
            values=[
                TargetValueEdit(value=v.value, percentage=v.percentage, comment=v.comment, form_id=f"c{i}v{j}")
                for j, v in enumerate(c.values)
            ],
        )
        for i, c in enumerate(resolved)
    ]
