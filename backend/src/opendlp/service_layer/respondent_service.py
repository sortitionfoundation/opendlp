"""ABOUTME: Respondent management service layer for participant pool operations
ABOUTME: Provides functions for respondent creation, CSV import, and validation"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

from opendlp.domain import activity_events
from opendlp.domain.activity_log import changed_values
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.respondents import _UNSET as _RESPONDENT_UNSET
from opendlp.domain.respondents import (
    INTERNAL_IMPORT_SKIP_COLUMNS,
    Respondent,
    normalise_field_name,
    pop_normalised,
)
from opendlp.domain.users import User
from opendlp.domain.value_objects import (
    ALLOWED_SELECTION_STATUS_TRANSITIONS,
    SELECTED_RESPONDENT_STATUSES,
    RespondentAction,
    RespondentSourceType,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.service_layer.address_check_service import (
    address_answers,
    apply_address_check,
    apply_address_check_to_new,
    load_address_check_context,
)
from opendlp.service_layer.derivation_service import (
    apply_derivations,
    load_mapping_lookups,
    load_mapping_lookups_for_batch,
)
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    RespondentNotFoundError,
    UserNotFoundError,
)
from opendlp.service_layer.permissions import (
    check_project_permission,
    require_project_permission_for,
)
from opendlp.service_layer.respondent_field_schema_service import (
    check_id_column_in_headers,
    respondent_header_check,
    update_schema_from_headers,
)
from opendlp.service_layer.selection_history import SelectionRound, name_history, round_name_for, selection_rounds
from opendlp.service_layer.tabular_data import PROBLEM_EMPTY, TableProblem, TabularDataError, clean_table, rows_from_csv
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.service_layer.writing_guard import refuse_if_writing_run_unfinished
from opendlp.translations import gettext as _


def create_respondent(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    external_id: str,
    attributes: dict[str, Any],
    **kwargs: Any,
) -> Respondent:
    """Create a new respondent for an assembly.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.ADD_RESPONDENTS)

    # Check for duplicate
    existing = uow.respondents.get_by_external_id(assembly_id, external_id)
    if existing:
        raise ValueError(f"Respondent with external_id '{external_id}' already exists")

    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=external_id,
        attributes=attributes,
        source_type=RespondentSourceType.MANUAL_ENTRY,
        **kwargs,
    )
    respondent.add_comment(
        text="Created via manual entry",
        author_id=user_id,
        action=RespondentAction.CREATE,
    )

    field_definitions = uow.respondent_field_definitions.list_by_assembly(assembly_id)
    apply_derivations(respondent, field_definitions, load_mapping_lookups(uow, field_definitions))
    apply_address_check(respondent, load_address_check_context(uow, assembly_id, for_write=True))

    uow.respondents.add(respondent)
    uow.record(activity_events.RespondentCreated(assembly_id, respondent_id=respondent.id))
    return respondent.create_detached_copy()


def _assembly_to_import_into(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, replace_existing: bool
) -> Assembly:
    """The assembly respondents are being imported into, once the user may add them.

    Replacing deletes every respondent already there first, so it also asks
    DELETE_RESPONDENTS.
    """
    user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.ADD_RESPONDENTS)
    if replace_existing:
        check_project_permission(user, assembly, ProjectPermission.DELETE_RESPONDENTS)
    return cast("Assembly", assembly)


def import_respondents_from_csv(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    csv_content: str,
    replace_existing: bool = False,
    id_column: str | None = None,
    filename: str = "",
) -> tuple[list[Respondent], list[str], str]:
    """
    Import respondents from CSV.

    CSV format: id_column is required, all other columns become attributes.
    If id_column is not provided, the first column in the CSV is used.
    The filename, if provided, is recorded in the CREATE comment each row gets.
    Returns: (list of created respondents, list of error messages, resolved id_column name)

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Check who is asking before examining the file, so someone without access
    # learns nothing about it from the problems it has.
    assembly = _assembly_to_import_into(uow, user_id, assembly_id, replace_existing)
    previous_id_column = assembly.csv.csv_id_column if assembly.csv is not None else None
    table = clean_table(
        rows_from_csv(csv_content), header_checks=[respondent_header_check(id_column, previous_id_column)]
    )
    return import_respondents_from_rows(
        uow,
        user_id,
        assembly_id,
        table.headers,
        table.as_dicts(),
        replace_existing=replace_existing,
        id_column=id_column,
        filename=filename,
        row_numbers=table.row_numbers,
    )


def import_respondents_from_rows(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    headers: list[str],
    rows: list[dict[str, str]],
    replace_existing: bool = False,
    id_column: str | None = None,
    filename: str = "",
    row_numbers: Sequence[int] = (),
) -> tuple[list[Respondent], list[str], str]:
    """Import respondents from already-parsed tabular rows.

    Shared core behind CSV import (and, in future, Google Sheets import).
    ``headers`` is the ordered column list; ``rows`` maps each header to its
    value. The id_column becomes external_id; all other columns become
    attributes. If id_column is not provided, the first column is used.
    ``row_numbers`` gives the spreadsheet row of each entry in ``rows``, for the
    per-row warnings; without it, rows are assumed to follow the header directly.

    The rows must already have been through ``tabular_data`` cleaning with
    ``respondent_header_check``, as ``import_respondents_from_csv`` does: a
    future Sheets or xlsx import should read its source into a list of rows and
    do the same, rather than hand this function a sheet's own row dicts.
    Returns: (list of created respondents, list of error messages, resolved id_column name)

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly = _assembly_to_import_into(uow, user_id, assembly_id, replace_existing)

    if not headers:
        raise TabularDataError([TableProblem(kind=PROBLEM_EMPTY, message=_("The file is empty or has no header row."))])

    # Auto-detect id_column from first column if not provided
    if id_column is None:
        id_column = headers[0]

    previous_id_column = assembly.csv.csv_id_column if assembly.csv is not None else None
    check_id_column_in_headers(id_column, headers, previous_id_column=previous_id_column)

    errors: list[str] = []

    # Internal export-only columns are recognised and skipped so that a
    # previously-exported file re-imports cleanly (they would otherwise
    # collide with reserved Respondent field names). Report each once.
    skip_normalised = {normalise_field_name(c) for c in INTERNAL_IMPORT_SKIP_COLUMNS}
    errors.extend(
        f"Ignored internal column not imported: {header}"
        for header in headers
        if header != id_column and normalise_field_name(header) in skip_normalised
    )

    # Replace existing if requested
    if replace_existing:
        uow.respondents.delete_all_for_assembly(assembly_id)

    # Load the schema and any large-mapping lookup tables once, outside the
    # row loop — a 5,000-row import must not become 5,000 extra queries.
    field_definitions = uow.respondent_field_definitions.list_by_assembly(assembly_id)
    derived_defs = [f for f in field_definitions if f.is_derived]
    lookups = {}
    if derived_defs:
        source_keys = {(f.derived_from or [""])[0] for f in derived_defs}
        source_values = {key: [row.get(key, "") for row in rows] for key in source_keys}
        lookups = load_mapping_lookups_for_batch(uow, field_definitions, source_values)

    # Create respondents
    respondents = []
    seen_ids = set()  # Track IDs within this import to catch duplicates
    # Without row numbers, the first data row is line 2 of the file, just
    # under the header.
    numbers = row_numbers or range(2, len(rows) + 2)
    for row_number, row in zip(numbers, rows, strict=True):
        external_id = row.get(id_column, "").strip()
        if not external_id:
            errors.append(f"Row {row_number}: skipped, empty {id_column}")
            continue

        # Check for duplicate in database
        existing = uow.respondents.get_by_external_id(assembly_id, external_id)
        if existing:
            errors.append(f"Row {row_number}: skipped duplicate {id_column}: {external_id}")
            continue

        # Check for duplicate within this import
        if external_id in seen_ids:
            errors.append(f"Row {row_number}: skipped duplicate {id_column}: {external_id}")
            continue
        seen_ids.add(external_id)

        respondent = respondent_from_row(assembly_id, user_id, row, external_id, id_column, filename)
        if derived_defs:
            outcome = apply_derivations(respondent, field_definitions, lookups)
            errors.extend(
                _("Row %(row)s: supplied '%(key)s' was replaced by its computed value", row=row_number, key=key)
                for key in outcome.overwrote_supplied
            )
        respondents.append(respondent)

    apply_address_check_to_new(uow, assembly_id, respondents)

    # Bulk add for performance
    uow.respondents.bulk_add(respondents)

    # Seed the field schema on first import; reconcile (add new keys,
    # preserve absent ones) on subsequent imports.
    update_schema_from_headers(uow, assembly_id, list(headers), id_column)
    uow.record(
        activity_events.RespondentsImported(
            assembly_id,
            added=len(respondents),
            skipped=len(rows) - len(respondents),
            replaced_existing=replace_existing,
            source=RespondentSourceType.CSV_IMPORT,
        )
    )

    return [r.create_detached_copy() for r in respondents], errors, id_column


def respondent_from_row(
    assembly_id: uuid.UUID,
    user_id: uuid.UUID,
    row: dict[str, str],
    external_id: str,
    id_column: str,
    filename: str = "",
) -> Respondent:
    """Build a single ``Respondent`` from one parsed import row.

    ``external_id`` is the already-stripped id value: the caller needs it for
    duplicate detection, so it is passed in rather than re-derived here. Every
    column except ``id_column`` becomes an attribute; the boolean flags and email
    are lifted out of the attributes, and internal export-only columns are
    discarded so they never land in ``attributes``. A CREATE comment recording
    the import (with the filename when known) is attached.
    """
    # All columns except id_column become attributes
    attributes = {k: v for k, v in row.items() if k != id_column}

    # Extract boolean flags if present (leave as None if not in CSV)
    consent_str = pop_normalised(attributes, "consent")
    consent = consent_str.lower() == "true" if consent_str else None

    eligible_str = pop_normalised(attributes, "eligible")
    eligible = eligible_str.lower() == "true" if eligible_str else None

    can_attend_str = pop_normalised(attributes, "can_attend")
    can_attend = can_attend_str.lower() == "true" if can_attend_str else None

    # stay_on_db is honoured when creating a fresh record (e.g. importing
    # from an internal system). A future update path must instead ignore
    # it, since bulk import must never silently flip an existing consent.
    stay_on_db_str = pop_normalised(attributes, "stay_on_db")
    stay_on_db = stay_on_db_str.lower() == "true" if stay_on_db_str else None

    email = pop_normalised(attributes, "email", "")

    # Discard internal export-only columns before constructing the
    # Respondent so they never land in attributes.
    for skip_column in INTERNAL_IMPORT_SKIP_COLUMNS:
        pop_normalised(attributes, skip_column)

    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=external_id,
        attributes=attributes,
        consent=consent,
        eligible=eligible,
        can_attend=can_attend,
        stay_on_db=stay_on_db,
        email=email,
        source_type=RespondentSourceType.CSV_IMPORT,
    )
    create_text = f"Created via CSV import ({filename})" if filename else "Created via CSV import"
    respondent.add_comment(
        text=create_text,
        author_id=user_id,
        action=RespondentAction.CREATE,
    )
    return respondent


def reset_selection_status(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
) -> int:
    """Reset all respondents for an assembly back to POOL status. Returns the number whose status changed.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.RUN_SELECTION)

    refuse_if_writing_run_unfinished(uow, assembly_id)

    # The comments on each reset respondent carry the id of the reset's history row.
    task_id = uuid.uuid4()
    count = uow.respondents.reset_all_to_pool(assembly_id, user_id, task_id)
    # The reset is synchronous, so its history row is complete the moment it is written.
    now = datetime.now(UTC)
    uow.selection_run_records.add(
        SelectionRunRecord(
            assembly_id=assembly_id,
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.RESET_TO_POOL,
            user_id=user_id,
            log_messages=[_("Reset %(count)s respondents to the pool", count=count)],
            created_at=now,
            completed_at=now,
        )
    )
    uow.record(activity_events.RespondentsReset(assembly_id, run_id=task_id, count=count))
    return count


def get_respondents_for_assembly(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    status: RespondentStatus | None = None,
    include_deleted: bool = False,
) -> list[Respondent]:
    """Get respondents for an assembly. DELETED excluded unless include_deleted=True.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_RESPONDENTS)

    respondents = uow.respondents.get_by_assembly_id(assembly_id, status=status, include_deleted=include_deleted)
    return [r.create_detached_copy() for r in respondents]


def get_respondents_for_assembly_paginated(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    page: int = 1,
    per_page: int = 50,
    status: RespondentStatus | None = None,
    selection_run_id: uuid.UUID | None = None,
) -> tuple[list[Respondent], int]:
    """Get paginated respondents for an assembly. Returns (respondents, total_count).

    With no ``status``, DELETED respondents are left out: their details are gone,
    so they are reached only by filtering to DELETED explicitly. A
    ``selection_run_id`` keeps only the respondents that run selected.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_RESPONDENTS)

    respondents, total_count = uow.respondents.get_by_assembly_id_paginated(
        assembly_id,
        page=page,
        per_page=per_page,
        status=status,
        eligible_only=False,
        selection_run_id=selection_run_id,
    )
    return [r.create_detached_copy() for r in respondents], total_count


def count_held_respondents(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> int:
    """Count respondents for an assembly who currently hold a place: selected or confirmed.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    status_counts = uow.respondents.count_by_status(assembly_id)
    return sum(status_counts.get(status, 0) for status in SELECTED_RESPONDENT_STATUSES)


def get_selection_rounds(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> list[SelectionRound]:
    """The selection runs an assembly's respondents are selected in, oldest first, named and counted.

    No permission check: the caller has already made one.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    counts = uow.respondents.count_by_selection_run(assembly_id)
    if not counts:
        return []
    return selection_rounds(uow.selection_run_records.get_history_summaries(assembly_id), counts)


def get_selection_run_names(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Every run of an assembly by its name in the history ("Replacement selection (round 2)"), keyed by run id.

    The names the Respondents tab, its round filter and the selection page use. A page that names several runs
    (a respondent's activity) builds this once. No permission check: the caller has already made one.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return name_history(uow.selection_run_records.get_history_summaries(assembly_id)).names


def get_selection_round_name(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, run_id: uuid.UUID | None) -> str | None:
    """The name of the selection run that picked a respondent, as the Respondents tab's round filter names it.

    None when there is no run: the respondent is in the pool, or was moved out of it by hand. No permission
    check: the caller has already made one.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if run_id is None:
        return None
    return round_name_for(get_selection_run_names(uow, assembly_id), run_id)


def get_respondent_attribute_columns(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
) -> list[str]:
    """Get sorted list of available respondent attribute column names for an assembly.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return uow.respondents.get_attribute_columns(assembly_id)


def get_respondent_attribute_value_counts(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    attribute_name: str,
) -> dict[str, int]:
    """Get counts of each distinct value for a given attribute across respondents in an assembly.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return uow.respondents.get_attribute_value_counts(assembly_id, attribute_name)


def get_selected_respondent_attribute_value_counts(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    attribute_name: str,
) -> dict[str, int]:
    """Get counts of each distinct value for a given attribute across selected/confirmed respondents.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return uow.respondents.get_selected_attribute_value_counts(assembly_id, attribute_name)


def delete_respondent(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
    comment: str,
) -> None:
    """Blank personal data on a respondent (GDPR right to be forgotten).

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.DELETE_RESPONDENTS)

    respondent = uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)

    respondent.delete_personal_data(author_id=user_id, comment=comment)
    uow.record(activity_events.RespondentDeleted(assembly_id, respondent_id=respondent_id))


def update_respondent(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
    comment: str,
    *,
    email: str | None = _RESPONDENT_UNSET,
    eligible: bool | None = _RESPONDENT_UNSET,
    can_attend: bool | None = _RESPONDENT_UNSET,
    consent: bool | None = _RESPONDENT_UNSET,
    stay_on_db: bool | None = _RESPONDENT_UNSET,
    attributes: dict[str, Any] | None = None,
) -> None:
    """Apply a backoffice edit to a respondent. Requires `EDIT_RESPONDENTS`.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_RESPONDENTS)

    respondent = uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)

    address_check = load_address_check_context(uow, assembly_id, for_write=True)
    address_before = address_answers(respondent, address_check)
    before = _editable_values(respondent)

    respondent.apply_edit(
        author_id=user_id,
        comment=comment,
        email=email,
        eligible=eligible,
        can_attend=can_attend,
        consent=consent,
        stay_on_db=stay_on_db,
        attributes=attributes,
    )

    # A derived value already on the respondent was written by the system, not
    # supplied by anyone, so an edit recomputes from the source outright: a
    # source edited to something that cannot derive falls back rather than
    # keeping the stale bracket or region.
    field_definitions = uow.respondent_field_definitions.list_by_assembly(assembly_id)
    apply_derivations(
        respondent,
        field_definitions,
        load_mapping_lookups(uow, field_definitions),
        keep_supplied_on_fallback=False,
    )
    if address_answers(respondent, address_check) != address_before:
        apply_address_check(respondent, address_check, address_edited_by=user_id)
    edited = tuple(changed_values(before, _editable_values(respondent)))
    uow.record(activity_events.RespondentEdited(assembly_id, respondent_id=respondent_id, fields=edited))


def _editable_values(respondent: Respondent) -> dict[str, Any]:
    """Everything an edit can change, by field name."""
    return {
        **respondent.attributes,
        "email": respondent.email,
        "eligible": respondent.eligible,
        "can_attend": respondent.can_attend,
        "consent": respondent.consent,
        "stay_on_db": respondent.stay_on_db,
    }


def add_respondent_comment(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
    text: str,
) -> None:
    """Append a plain comment to a respondent.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.COMMENT_ON_RESPONDENTS)

    respondent = uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)

    respondent.add_comment(text=text, author_id=user_id)
    uow.record(activity_events.RespondentCommentAdded(assembly_id, respondent_id=respondent_id))


def get_respondent(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
) -> Respondent:
    """Get single respondent for an assembly.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_RESPONDENTS)

    respondent = uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)

    return respondent.create_detached_copy()


def get_respondent_with_comment_authors(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
) -> tuple[Respondent, dict[uuid.UUID, User]]:
    """Get a respondent plus the User behind each comment's author_id.

    Authors that no longer exist are omitted from the returned dict.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_RESPONDENTS)

    respondent = uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)

    author_ids = {c.author_id for c in respondent.comments}
    authors: dict[uuid.UUID, User] = {}
    for author_id in author_ids:
        author = uow.users.get(author_id)
        if author:
            authors[author_id] = author.create_detached_copy()

    return respondent.create_detached_copy(), authors


def _required_permission_for_transition(old: RespondentStatus, new: RespondentStatus) -> ProjectPermission:
    """Map a (from, to) transition to the permission that must authorise it.

    Any transition that touches POOL on either side is an organiser-level
    operation (moving someone into or out of the unselected pool). Transitions
    among SELECTED / CONFIRMED / WITHDRAWN remain available to confirmation
    callers as part of their day-to-day work.
    """
    if old == RespondentStatus.POOL or new == RespondentStatus.POOL:
        return ProjectPermission.RUN_SELECTION
    return ProjectPermission.RECORD_CONFIRMATIONS


def status_transitions_open_to(
    project_perms: frozenset[ProjectPermission], status: RespondentStatus
) -> list[RespondentStatus]:
    """The statuses a respondent may move to from `status`, for someone holding `project_perms`.

    The moves transition_respondent_status would allow them, so a page offers
    no move it would then refuse.
    """
    return [
        new_status
        for new_status in ALLOWED_SELECTION_STATUS_TRANSITIONS.get(status, [])
        if _required_permission_for_transition(status, new_status) in project_perms
    ]


def transition_respondent_status(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
    new_status: RespondentStatus,
    comment: str,
) -> None:
    """Apply a selection-status transition driven from the backoffice UI.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    respondent = uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)

    allowed = ALLOWED_SELECTION_STATUS_TRANSITIONS.get(respondent.selection_status, [])
    if new_status not in allowed:
        raise ValueError(f"Transition {respondent.selection_status.value} -> {new_status.value} is not allowed")

    check_project_permission(
        user, assembly, _required_permission_for_transition(respondent.selection_status, new_status)
    )

    old_status = respondent.selection_status
    respondent.apply_status_transition(
        new_status=new_status,
        author_id=user_id,
        comment=comment,
    )
    uow.record(
        activity_events.RespondentStatusChanged(
            assembly_id, respondent_id=respondent_id, old_status=old_status, status=new_status
        )
    )
