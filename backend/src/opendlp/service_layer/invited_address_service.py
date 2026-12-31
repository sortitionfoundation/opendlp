"""ABOUTME: Uploading, downloading and deleting the list of addresses a project's invitations were sent to
ABOUTME: The file is parsed in memory and only its rows are stored; nothing here logs an address or a postcode"""

import uuid
from dataclasses import dataclass, field

import structlog

from opendlp.domain.activity_events import ExportedData, InvitedAddressesDeleted, InvitedAddressesReplaced
from opendlp.domain.address_check import (
    MAX_INVITE_CELL_LENGTH,
    MAX_INVITE_LINES,
    MAX_INVITE_POSTCODE_LENGTH,
    MAX_INVITE_ROWS,
    InvitedAddress,
    InviteRow,
    InviteTable,
    read_invite_table,
)
from opendlp.domain.permissions import ProjectPermission
from opendlp.service_layer.address_check_service import (
    RecheckReport,
    recheck_counts,
    recheck_pool,
    switch_off_address_check,
)
from opendlp.service_layer.export_activity import record_export
from opendlp.service_layer.permissions import require_project_permission_for
from opendlp.service_layer.tabular_data import PROBLEM_EMPTY, TableProblem, TabularDataError, rows_from_csv
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import gettext as _

logger = structlog.get_logger(__name__)

PROBLEM_ROW_TOO_LONG = "invite_row_too_long"
PROBLEM_TOO_MANY_ROWS = "invite_too_many_rows"
PREVIEW_ROWS = 5


@dataclass(frozen=True)
class InviteUploadReport:
    """What an upload of invited addresses stores, and what it leaves out. Counts only."""

    stored: int
    added: int
    removed: int
    unchanged: int
    heading_skipped: bool = False
    duplicates: int = 0
    rows_without_lines: int = 0
    rows_without_postcode: int = 0
    distinct_postcodes: int = 0


@dataclass(frozen=True)
class InviteUploadPreview:
    """What an upload would do, with the first few rows as they would be stored."""

    report: InviteUploadReport
    sample_rows: list[list[str]] = field(default_factory=list)


@dataclass(frozen=True)
class InviteUploadResult:
    """What an upload did. `recheck` is None when the check is off, so nobody was rechecked."""

    report: InviteUploadReport
    recheck: RecheckReport | None = None


def parse_invited_addresses(csv_content: str, max_rows: int = MAX_INVITE_ROWS) -> InviteTable:
    """Read an invite file: postcode in the first column, the address lines after it, no heading.

    Raises ``TabularDataError`` if the file cannot be read, holds no address,
    has a row that is too long or too wide, or has more than `max_rows` rows.
    """
    table = read_invite_table(rows_from_csv(csv_content), max_rows)
    problems = [
        TableProblem(
            kind=PROBLEM_ROW_TOO_LONG,
            message=_(
                "Row %(row)d cannot be used: a cell is longer than %(length)d characters, "
                "or the address has more than %(lines)d lines.",
                row=row,
                length=MAX_INVITE_CELL_LENGTH,
                lines=MAX_INVITE_LINES,
            ),
            row=row,
        )
        for row in table.refused_rows
    ]
    problems.extend(
        TableProblem(
            kind=PROBLEM_ROW_TOO_LONG,
            message=_(
                "Row %(row)d cannot be used: its first cell is longer than %(length)d characters. "
                "The postcode goes in the first column.",
                row=row,
                length=MAX_INVITE_POSTCODE_LENGTH,
            ),
            row=row,
        )
        for row in table.long_postcode_rows
    )
    if table.too_many_rows:
        problems.append(
            TableProblem(
                kind=PROBLEM_TOO_MANY_ROWS,
                message=_("The file has too many addresses. The limit is %(limit)d.", limit=max_rows),
            )
        )
    if not problems and not table.rows:
        problems.append(TableProblem(kind=PROBLEM_EMPTY, message=_("The file has no addresses in it.")))
    if problems:
        raise TabularDataError(problems)
    return table


@dataclass(frozen=True)
class _Difference:
    to_add: list[InviteRow]
    to_remove: list[uuid.UUID]
    unchanged: int


def _difference(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, table: InviteTable) -> _Difference:
    """Compare the file with the stored list, so that an address in both keeps its id.

    Respondents point at the address they were matched to. Wiping the list and
    loading it again would cut every one of those links. An address stored
    more than once is kept once.
    """
    existing: dict[tuple[str, tuple[str, ...]], InvitedAddress] = {}
    surplus: list[uuid.UUID] = []
    for address in uow.invited_addresses.list_for_assembly(assembly_id):
        if address.match_key in existing:
            surplus.append(address.id)
        else:
            existing[address.match_key] = address
    wanted = {row.match_key: row for row in table.rows}
    return _Difference(
        to_add=[row for key, row in wanted.items() if key not in existing],
        to_remove=[address.id for key, address in existing.items() if key not in wanted] + surplus,
        unchanged=sum(1 for key in wanted if key in existing),
    )


def _report(table: InviteTable, difference: _Difference) -> InviteUploadReport:
    return InviteUploadReport(
        stored=len(table.rows),
        added=len(difference.to_add),
        removed=len(difference.to_remove),
        unchanged=difference.unchanged,
        heading_skipped=table.heading_skipped,
        duplicates=table.duplicates,
        rows_without_lines=table.rows_without_lines,
        rows_without_postcode=table.rows_without_postcode,
        distinct_postcodes=table.distinct_postcodes,
    )


def preview_invited_addresses(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, csv_content: str
) -> InviteUploadPreview:
    """Say what uploading this file would do, without storing anything.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.MANAGE_ADDRESS_CHECK)
    table = parse_invited_addresses(csv_content)
    report = _report(table, _difference(uow, assembly_id, table))
    return InviteUploadPreview(
        report=report, sample_rows=[[row.postcode, *row.lines] for row in table.rows[:PREVIEW_ROWS]]
    )


def replace_invited_addresses(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, csv_content: str
) -> InviteUploadResult:
    """Make the project's invited addresses the ones in this file, and recheck everyone if the check is on.

    The file is the whole list. Addresses already stored keep their ids; those
    not in the file are deleted; new ones are added. The file itself is parsed
    in memory and never stored.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.MANAGE_ADDRESS_CHECK)
    table = parse_invited_addresses(csv_content)
    uow.lock_invited_addresses(assembly_id)
    difference = _difference(uow, assembly_id, table)
    uow.invited_addresses.delete_many(difference.to_remove)
    uow.invited_addresses.bulk_add([InvitedAddress.from_row(assembly_id, row) for row in difference.to_add])
    report = _report(table, difference)
    logger.info(
        "invited addresses replaced",
        assembly_id=str(assembly_id),
        user_id=str(user_id),
        stored=report.stored,
        added=report.added,
        removed=report.removed,
    )
    is_on = assembly.address_check is not None and assembly.address_check.enabled
    recheck = recheck_pool(uow, assembly_id, caused_by=user_id) if is_on else None
    uow.record(
        InvitedAddressesReplaced(
            assembly_id,
            count=report.stored,
            added=report.added,
            removed=report.removed,
            recheck=recheck_counts(recheck),
        )
    )
    return InviteUploadResult(report=report, recheck=recheck)


def invited_addresses_table(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> list[list[str]]:
    """The project's invited addresses in the upload format, ordered by postcode and then by address.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EXPORT_INVITED_ADDRESSES)
    addresses = sorted(
        uow.invited_addresses.list_for_assembly(assembly_id), key=lambda a: (a.postcode_key, a.match_key[1])
    )
    logger.info("invited addresses exported", assembly_id=str(assembly_id), user_id=str(user_id), count=len(addresses))
    record_export(uow, assembly_id, ExportedData.INVITED_ADDRESSES, count=len(addresses))
    return [address.as_row() for address in addresses]


def delete_invited_addresses(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> int:
    """Delete every invited address of the project and switch the check off. Returns how many were deleted.

    What was calculated and decided about each respondent is kept; only the
    link to the address they were matched to goes, with the address.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(
        uow, user_id, assembly_id, ProjectPermission.DELETE_INVITED_ADDRESSES
    )
    uow.lock_invited_addresses(assembly_id)
    deleted = uow.invited_addresses.delete_all_for_assembly(assembly_id)
    switch_off_address_check(uow, assembly)
    if deleted:
        uow.record(InvitedAddressesDeleted(assembly_id, count=deleted))
    logger.info("invited addresses deleted", assembly_id=str(assembly_id), user_id=str(user_id), count=deleted)
    return deleted
