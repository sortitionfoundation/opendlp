"""ABOUTME: Service for building the selection summary report from a SelectionRunRecord
ABOUTME: Computes target / pool / selected breakdowns per target category"""

import csv
from dataclasses import dataclass, field
from io import StringIO
from typing import TYPE_CHECKING, Any

from opendlp.domain.activity_events import ExportedData
from opendlp.domain.respondents import Respondent, normalise_field_name
from opendlp.domain.targets import percentage_of, percentages_from_minmax
from opendlp.domain.value_objects import RespondentStatus
from opendlp.service_layer.export_activity import record_export
from opendlp.translations import gettext as _

if TYPE_CHECKING:
    import uuid

    from opendlp.adapters.url_generator import URLGenerator
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


class SelectionReportError(Exception):
    """Raised when a selection summary report cannot be built."""


@dataclass
class CategoryReportRow:
    value: str
    target_min: int
    target_max: int
    target_pct: float
    pool_count: int
    pool_pct: float
    selected_count: int
    selected_pct: float


@dataclass
class CategoryReport:
    name: str
    rows: list[CategoryReportRow] = field(default_factory=list)


@dataclass
class SelectionReport:
    assembly_title: str
    selection_url: str
    number_selected: int
    pool_size: int
    deleted_count: int
    categories: list[CategoryReport] = field(default_factory=list)


def _target_pct(value_snapshot: dict[str, Any], fallback: float) -> float:
    """The target percentage the run was configured with.

    Prefers the recorded percentage; falls back to the share the value's min/max
    band implies within its category, for runs recorded before percentages
    existed and for values that never had one.
    """
    stored = value_snapshot.get("percentage_target")
    if stored is not None:
        return round(float(stored), 1)
    return fallback


def _attribute_value(respondent: Respondent, category_name: str) -> str:
    target_key = normalise_field_name(category_name)
    for key, value in respondent.attributes.items():
        if normalise_field_name(key) == target_key:
            return str(value) if value is not None else ""
    return ""


def _build_category_report(
    category: dict[str, Any],
    pool_respondents: list[Respondent],
    selected_respondents: list[Respondent],
) -> CategoryReport:
    name = category["name"]
    known_values = {v["value"] for v in category["values"]}
    pool_counts: dict[str, int] = dict.fromkeys(known_values, 0)
    selected_counts: dict[str, int] = dict.fromkeys(known_values, 0)

    for resp in pool_respondents:
        if resp.selection_status == RespondentStatus.DELETED:
            continue
        value = _attribute_value(resp, name)
        if value not in known_values:
            raise SelectionReportError(
                f"Respondent {resp.external_id} has value '{value}' for "
                f"category '{name}' which is not in the recorded targets",
            )
        pool_counts[value] += 1

    for resp in selected_respondents:
        if resp.selection_status == RespondentStatus.DELETED:
            continue
        value = _attribute_value(resp, name)
        if value not in known_values:
            raise SelectionReportError(
                f"Selected respondent {resp.external_id} has value '{value}' "
                f"for category '{name}' which is not in the recorded targets",
            )
        selected_counts[value] += 1

    pool_total = sum(pool_counts.values())
    selected_total = sum(selected_counts.values())

    fallback_pcts = percentages_from_minmax([(v["min"], v["max"]) for v in category["values"]])
    rows = [
        CategoryReportRow(
            value=v["value"],
            target_min=v["min"],
            target_max=v["max"],
            target_pct=_target_pct(v, fallback),
            pool_count=pool_counts[v["value"]],
            pool_pct=percentage_of(pool_counts[v["value"]], pool_total),
            selected_count=selected_counts[v["value"]],
            selected_pct=percentage_of(selected_counts[v["value"]], selected_total),
        )
        for v, fallback in zip(category["values"], fallback_pcts, strict=True)
    ]
    return CategoryReport(name=name, rows=rows)


def build_selection_report(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    task_id: uuid.UUID,
    url_generator: URLGenerator,
) -> SelectionReport:
    record = uow.selection_run_records.get_by_task_id(task_id)
    if record is None:
        raise SelectionReportError(f"Selection run {task_id} not found")
    if not record.targets_used:
        raise SelectionReportError("This run has no target snapshot recorded — cannot build summary report")

    assembly = uow.assemblies.get(assembly_id)
    if assembly is None:
        raise SelectionReportError(f"Assembly {assembly_id} not found")

    selected_ext_ids: list[str] = list(record.selected_ids[0]) if record.selected_ids else []
    remaining_ext_ids: list[str] = list(record.remaining_ids) if record.remaining_ids else []
    pool_ext_ids = selected_ext_ids + remaining_ext_ids

    respondents_by_id: dict[str, Respondent] = {
        r.external_id: r for r in uow.respondents.get_by_assembly_id(assembly_id, include_deleted=True)
    }

    pool_respondents = [respondents_by_id[ext_id] for ext_id in pool_ext_ids if ext_id in respondents_by_id]
    selected_respondents = [respondents_by_id[ext_id] for ext_id in selected_ext_ids if ext_id in respondents_by_id]

    deleted_count = sum(1 for r in pool_respondents if r.selection_status == RespondentStatus.DELETED)

    categories = [_build_category_report(cat, pool_respondents, selected_respondents) for cat in record.targets_used]

    selection_url = url_generator.generate_url(
        "selection.view_assembly_selection_with_run",
        _external=True,
        assembly_id=assembly_id,
        run_id=task_id,
    )

    return SelectionReport(
        assembly_title=assembly.title,
        selection_url=selection_url,
        number_selected=len(selected_ext_ids),
        pool_size=len(pool_ext_ids),
        deleted_count=deleted_count,
        categories=categories,
    )


_BOM = "﻿"


def _format_pct(value: float) -> str:
    return f"{value:.1f}"


def _format_target_count(target_min: int, target_max: int) -> str:
    midpoint = (target_min + target_max) / 2
    if midpoint.is_integer():
        return str(int(midpoint))
    return f"{midpoint:g}"


def selection_report_to_csv(report: SelectionReport) -> str:
    output = StringIO()
    writer = csv.writer(output, lineterminator="\n")

    writer.writerow([_("Project"), report.assembly_title])
    writer.writerow([_("Selection URL"), report.selection_url])
    writer.writerow([_("Number selected"), report.number_selected])
    writer.writerow([_("Number of people available to select from"), report.pool_size])
    writer.writerow([_("Number of people who have had their details deleted"), report.deleted_count])
    writer.writerow([_("Note: counts are affected by edits and deletions after the selection was run.")])
    writer.writerow([])

    for category in report.categories:
        writer.writerow(
            [
                category.name,
                _("Target"),
                "",
                "",
                "",
                _("All respondents"),
                "",
                _("Selected"),
                "",
            ],
        )
        writer.writerow(
            [
                "",
                _("%"),
                _("#"),
                _("Min"),
                _("Max"),
                _("%"),
                _("#"),
                _("%"),
                _("#"),
            ],
        )
        for row in category.rows:
            writer.writerow(
                [
                    row.value,
                    _format_pct(row.target_pct),
                    _format_target_count(row.target_min, row.target_max),
                    row.target_min,
                    row.target_max,
                    _format_pct(row.pool_pct),
                    row.pool_count,
                    _format_pct(row.selected_pct),
                    row.selected_count,
                ],
            )
        writer.writerow([])

    return _BOM + output.getvalue()


def export_selection_report(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, task_id: uuid.UUID, url_generator: URLGenerator
) -> str:
    """The run's report as a CSV, for someone to download.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    report = build_selection_report(uow, assembly_id, task_id, url_generator)
    record_export(uow, assembly_id, ExportedData.SELECTION_REPORT, run_id=task_id)
    return selection_report_to_csv(report)
