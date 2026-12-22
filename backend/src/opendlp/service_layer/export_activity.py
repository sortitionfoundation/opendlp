"""ABOUTME: Records in the activity log that data was exported from a project
ABOUTME: Shared by every CSV download and Google Sheets export"""

import re
from typing import TYPE_CHECKING

from opendlp.adapters.tabular_export import AbstractGSheetExportTarget, AbstractTabularExportTarget
from opendlp.domain.activity_events import DataExported, ExportDestination, ExportedData

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence

    from opendlp.domain.value_objects import RespondentStatus
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


def spreadsheet_id_of(url: str) -> str:
    """The id in a Google Sheet's URL, or "" if there is none."""
    match = re.search(r"/spreadsheets/d/([\w-]+)", url)
    return match.group(1) if match else ""


def record_export(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    what: ExportedData,
    target: AbstractTabularExportTarget | None = None,
    *,
    count: int | None = None,
    statuses: Sequence[RespondentStatus] = (),
    run_id: uuid.UUID | None = None,
) -> None:
    """Record an export once it has been written. Without a ``target``, it was a CSV download.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    to_gsheet = isinstance(target, AbstractGSheetExportTarget)
    uow.record(
        DataExported(
            assembly_id,
            what=what,
            destination=ExportDestination.GSHEET if to_gsheet else ExportDestination.CSV,
            count=count,
            statuses=tuple(statuses),
            run_id=run_id,
            spreadsheet_id=spreadsheet_id_of(target.result_url)
            if isinstance(target, AbstractGSheetExportTarget)
            else "",
        )
    )
