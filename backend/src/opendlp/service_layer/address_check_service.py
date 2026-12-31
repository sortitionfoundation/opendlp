"""ABOUTME: The address check's settings and switch, and applying the check to one respondent or the whole pool
ABOUTME: The matcher itself is pure domain code; this is everything around it that touches the database"""

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

import structlog

from opendlp.domain import activity_events, events
from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckSettings,
    AddressCheckState,
    InvitedAddress,
    postcode_key,
)
from opendlp.domain.address_matching import (
    DEFAULT_RULES,
    EnteredAddress,
    ListedAddress,
    MatchResult,
    MatchRules,
    PreparedAddresses,
    check_address,
)
from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.respondent_field_schema import BOOL_TYPES
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import DataSource, RespondentStatus, SelectionRunStatus
from opendlp.service_layer.exceptions import AssemblyNotFoundError, CuratedMessage, ServiceLayerError
from opendlp.service_layer.permissions import require_project_permission_for
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import lazy_gettext as _l

logger = structlog.get_logger(__name__)

# Comment text is stored in English, like the status comments on a respondent.
CLEARED_BY_EDIT = "the address was edited"
CLEARED_BY_LIST = "the address now matches the invited list"


class AddressCheckError(CuratedMessage, ServiceLayerError):
    """Raised when the address check cannot be set up or switched as asked. The message is for the organiser."""


@dataclass(frozen=True)
class AddressCheckOverview:
    """What the settings screens show about a project's address check."""

    enabled: bool
    configured: bool
    address_count: int
    postcode_field_key: str
    address_line_field_keys: list[str]
    counts: dict[AddressCheckState, int] = field(default_factory=dict)


@dataclass(frozen=True)
class RecheckReport:
    """What rechecking the whole pool did, in the numbers an organiser needs to act on."""

    total: int = 0
    ok: int = 0
    check: int = 0
    changed: int = 0
    newly_check: int = 0
    bad_decisions_cleared: int = 0
    completed_selection_runs: int = 0


def recheck_counts(report: RecheckReport | None) -> dict[str, int] | None:
    """What the activity log says about a recheck, or None when there was none."""
    if report is None:
        return None
    return {
        "ok": report.ok,
        "check": report.check,
        "changed": report.changed,
        "bad_decisions_cleared": report.bad_decisions_cleared,
    }


@dataclass(frozen=True)
class AddressCheckContext:
    """Everything needed to check one respondent's address without another trip through the settings."""

    settings: AddressCheckSettings
    candidates_for: Callable[[str], PreparedAddresses]
    rules: MatchRules = DEFAULT_RULES


def _get_assembly(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> Assembly:
    assembly: Assembly | None = uow.assemblies.get(assembly_id)
    if assembly is None:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")
    return assembly


def _settings_to_change(assembly: Assembly) -> AddressCheckSettings:
    if assembly.address_check is None:
        assembly.address_check = AddressCheckSettings(assembly_id=assembly.id)
    return assembly.address_check


def address_check_is_on(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> bool:
    """Whether the project's address check is switched on. No permission is asked.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly: Assembly | None = uow.assemblies.get(assembly_id)
    return bool(assembly and assembly.address_check and assembly.address_check.enabled)


def questions_used_by_address_check(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> list[str]:
    """The keys of the questions the project's address check reads, whether or not it is on.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly: Assembly | None = uow.assemblies.get(assembly_id)
    if assembly is None or assembly.address_check is None:
        return []
    return assembly.address_check.field_keys()


def address_check_counts(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> dict[AddressCheckState, int]:
    """How many respondents in the pool hold each address check value, every value present.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    counts = uow.respondents.count_by_address_check(assembly_id, status=RespondentStatus.POOL)
    return {state: counts.get(state, 0) for state in AddressCheckState}


def address_check_run_settings(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, *, apply: bool
) -> dict[str, bool | int] | None:
    """What a selection run records about the address check, or None when the project's check is off.

    ``apply`` is False when the person starting the run chose to leave the
    check out of it. The counts are of the pool as the run starts.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if not address_check_is_on(uow, assembly_id):
        return None
    counts = address_check_counts(uow, assembly_id)
    return {
        "applied": apply,
        "ok": counts[AddressCheckState.OK],
        "waiting": counts[AddressCheckState.CHECK] + counts[AddressCheckState.NOT_CHECKED],
        "bad": counts[AddressCheckState.BAD],
    }


def get_address_check_overview(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> AddressCheckOverview:
    """The state of a project's address check, for the project details and the settings page.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    settings = assembly.address_check or AddressCheckSettings(assembly_id=assembly.id)
    return AddressCheckOverview(
        enabled=settings.enabled,
        configured=settings.is_configured(),
        address_count=uow.invited_addresses.count_for_assembly(assembly_id),
        postcode_field_key=settings.postcode_field_key,
        address_line_field_keys=list(settings.address_line_field_keys),
        counts=address_check_counts(uow, assembly_id),
    )


def _validate_questions(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, postcode_field_key: str, address_line_field_keys: Sequence[str]
) -> None:
    if not postcode_field_key:
        raise AddressCheckError(_l("Choose the question that holds the postcode"))
    if not address_line_field_keys:
        raise AddressCheckError(_l("Choose at least one question that holds a line of the address"))
    if postcode_field_key in address_line_field_keys:
        raise AddressCheckError(_l("The postcode question cannot also be a line of the address"))
    if len(set(address_line_field_keys)) != len(address_line_field_keys):
        raise AddressCheckError(_l("Each address question can only be chosen once"))
    fields = {f.field_key: f for f in uow.respondent_field_definitions.list_by_assembly(assembly_id)}
    for key in (postcode_field_key, *address_line_field_keys):
        definition = fields.get(key)
        if definition is None:
            raise AddressCheckError(_l("'%(key)s' is not one of this project's questions", key=key))
        if definition.is_derived:
            raise AddressCheckError(
                _l("'%(key)s' is worked out from other answers, so it cannot be part of the address", key=key)
            )
        if definition.effective_field_type in BOOL_TYPES:
            raise AddressCheckError(_l("'%(key)s' is a checkbox, so it cannot be part of the address", key=key))


def set_address_check_questions(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    postcode_field_key: str,
    address_line_field_keys: Sequence[str],
) -> RecheckReport | None:
    """Say which questions hold the postcode and the address lines.

    With the check on, everyone's address is read again through the new
    questions and rechecked; decisions are kept. Returns the recheck's report,
    or None when the check is off.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.MANAGE_ADDRESS_CHECK)
    postcode_field_key = postcode_field_key.strip()
    line_keys = [key.strip() for key in address_line_field_keys if key.strip()]
    _validate_questions(uow, assembly_id, postcode_field_key, line_keys)
    settings = _settings_to_change(assembly)
    before = settings.field_keys()
    settings.set_questions(postcode_field_key, line_keys)
    report = recheck_pool(uow, assembly_id, caused_by=user_id) if settings.enabled else None
    if settings.field_keys() != before:
        uow.record(
            activity_events.AddressCheckQuestionsChanged(
                assembly_id,
                postcode_field_key=postcode_field_key,
                address_line_field_keys=tuple(line_keys),
                recheck=recheck_counts(report),
            )
        )
    return report


def enable_address_check(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> RecheckReport:
    """Switch the check on and check everyone in the project against the invited addresses.

    Refused until the questions are chosen and there are invited addresses, and
    for a project whose respondents are in a Google Sheet.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.MANAGE_ADDRESS_CHECK)
    if assembly.data_source == DataSource.GSHEET:
        raise AddressCheckError(_l("The address check is not available for a project that uses Google Sheets"))
    settings = _settings_to_change(assembly)
    if not settings.is_configured():
        raise AddressCheckError(_l("Choose the postcode and address questions before switching the address check on"))
    if uow.invited_addresses.count_for_assembly(assembly_id) == 0:
        raise AddressCheckError(_l("Upload the invited addresses before switching the address check on"))
    was_on = settings.enabled
    settings.set_enabled(True)
    logger.info("address check switched on", assembly_id=str(assembly_id), user_id=str(user_id))
    report = recheck_pool(uow, assembly_id, caused_by=user_id)
    if not was_on:
        uow.record(activity_events.AddressCheckTurnedOn(assembly_id, recheck=recheck_counts(report)))
    return report


def disable_address_check(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> None:
    """Switch the check off. Everything stored is kept; it just stops counting.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.MANAGE_ADDRESS_CHECK)
    if assembly.address_check is not None and assembly.address_check.enabled:
        uow.record(activity_events.AddressCheckTurnedOff(assembly_id))
    switch_off_address_check(uow, assembly)
    logger.info("address check switched off", assembly_id=str(assembly_id), user_id=str(user_id))


def switch_off_address_check(uow: AbstractUnitOfWork, assembly: Assembly) -> None:
    """Switch the check off without asking a permission, for a caller that has asked its own.

    Who is available for selection changes, so the respondents are recorded as changed.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if assembly.address_check is None or not assembly.address_check.enabled:
        return
    assembly.address_check.set_enabled(False)
    uow.record(events.RespondentsChanged(assembly.id))


def as_listed(address: InvitedAddress) -> ListedAddress:
    return ListedAddress(invited_address_id=address.id, postcode=address.postcode, lines=tuple(address.lines))


def _settings_if_on(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> AddressCheckSettings | None:
    assembly: Assembly | None = uow.assemblies.get(assembly_id)
    if assembly is None or assembly.address_check is None or not assembly.address_check.enabled:
        return None
    return assembly.address_check


def load_address_check_context(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, *, for_write: bool = False
) -> AddressCheckContext | None:
    """The context for checking one respondent, or None when the project's check is off.

    Each postcode looked up is one indexed query, remembered for the life of the context.

    `for_write` is for a caller that will store the result. It waits for any
    change to the invited addresses to finish, and holds them as they are until
    the caller's change is committed, so the result cannot name an address
    that is being deleted.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    settings = _settings_if_on(uow, assembly_id)
    if settings is None:
        return None
    if for_write:
        uow.lock_invited_addresses(assembly_id, shared=True)
    found: dict[str, PreparedAddresses] = {}

    def candidates_for(key: str) -> PreparedAddresses:
        if key not in found:
            found[key] = PreparedAddresses(
                as_listed(a) for a in uow.invited_addresses.get_by_postcode_keys(assembly_id, [key])
            )
        return found[key]

    return AddressCheckContext(settings=settings, candidates_for=candidates_for)


def load_address_check_context_for_batch(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, postcodes: Iterable[str]
) -> AddressCheckContext | None:
    """The context for checking many respondents, or None when the project's check is off.

    One query fetches the invited addresses at every postcode in the batch.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    settings = _settings_if_on(uow, assembly_id)
    if settings is None:
        return None
    keys = {postcode_key(postcode) for postcode in postcodes}
    by_key: dict[str, list[ListedAddress]] = {}
    for address in uow.invited_addresses.get_by_postcode_keys(assembly_id, keys):
        by_key.setdefault(address.postcode_key, []).append(as_listed(address))
    prepared = {key: PreparedAddresses(listed) for key, listed in by_key.items()}
    nothing = PreparedAddresses(())
    return AddressCheckContext(settings=settings, candidates_for=lambda key: prepared.get(key, nothing))


def load_address_check_context_for_respondents(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, respondents: Sequence[Respondent]
) -> AddressCheckContext | None:
    """The batch context for these respondents, reading each one's postcode through the project's settings.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    settings = _settings_if_on(uow, assembly_id)
    if settings is None:
        return None
    return load_address_check_context_for_batch(
        uow, assembly_id, (settings.entered_values(r.attributes)[0] for r in respondents)
    )


def address_answers(respondent: Respondent, context: AddressCheckContext | None) -> tuple[str, tuple[str, ...]] | None:
    """The answers the check reads for this respondent, to compare before and after an edit. None while off."""
    if context is None:
        return None
    return context.settings.entered_values(respondent.attributes)


def entered_address(respondent: Respondent, settings: AddressCheckSettings) -> EnteredAddress:
    postcode, lines = settings.entered_values(respondent.attributes)
    return EnteredAddress(postcode=postcode, lines=lines)


def check_entered_address(
    entered: EnteredAddress, context: AddressCheckContext, *, rank_candidates: bool
) -> MatchResult:
    """The matcher's verdict on an address, from the invited addresses at its postcode. Stores nothing.

    With `rank_candidates` the result lists those addresses best first, for a person to look at.
    """
    return check_address(
        entered,
        context.candidates_for(postcode_key(entered.postcode)),
        context.rules,
        rank_candidates=rank_candidates,
    )


def _check(respondent: Respondent, context: AddressCheckContext) -> MatchResult:
    return check_entered_address(entered_address(respondent, context.settings), context, rank_candidates=False)


def apply_address_check(
    respondent: Respondent,
    context: AddressCheckContext | None,
    *,
    address_edited_by: uuid.UUID | None = None,
) -> bool:
    """Run the matcher for one respondent and store the result on them. Returns whether anything changed.

    Does nothing when `context` is None, which is how a project with the check
    off is passed. `address_edited_by` names the user whose edit changed the
    address: a decision made about the old address is then cleared, with a
    comment in their name. Otherwise a decision is left alone.
    """
    if context is None:
        return False
    return respondent.record_address_check(
        _check(respondent, context), clear_decision_by=address_edited_by, clear_reason=CLEARED_BY_EDIT
    )


def apply_address_check_to_new(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, respondents: Sequence[Respondent]
) -> None:
    """Check a batch of new respondents, as an import makes, with one query for their postcodes.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if _settings_if_on(uow, assembly_id) is not None:
        uow.lock_invited_addresses(assembly_id, shared=True)
    context = load_address_check_context_for_respondents(uow, assembly_id, respondents)
    for respondent in respondents:
        apply_address_check(respondent, context)


def recheck_pool(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, *, caused_by: uuid.UUID) -> RecheckReport:
    """Check every respondent of the project again. Does nothing, and reports nothing, when the check is off.

    Decisions are kept, with one exception: a decision of BAD is cleared when
    the matcher's verdict changes to OK in this recheck, with a comment in the
    name of `caused_by`. A BAD given to someone whose address matched all along
    is left alone. A calculated value changing writes no comment.

    The invited addresses are locked first, so that anyone registering or
    being edited meanwhile waits and is then checked against the new list.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if _settings_if_on(uow, assembly_id) is None:
        return RecheckReport()
    uow.lock_invited_addresses(assembly_id)
    respondents = uow.respondents.get_by_assembly_id(assembly_id)
    context = load_address_check_context_for_respondents(uow, assembly_id, respondents)
    if context is None:
        return RecheckReport()

    changed = newly_check = cleared = 0
    for respondent in respondents:
        before = respondent.address_check_calc
        result = _check(respondent, context)
        now_matches = result.calc is AddressCheckCalc.OK and before is not AddressCheckCalc.OK
        clear_bad = now_matches and respondent.address_check_decision is AddressCheckDecision.BAD
        if respondent.record_address_check(
            result, clear_decision_by=caused_by if clear_bad else None, clear_reason=CLEARED_BY_LIST
        ):
            changed += 1
        cleared += clear_bad
        newly_check += result.calc is AddressCheckCalc.CHECK and before is not AddressCheckCalc.CHECK

    uow.record(events.RespondentsChanged(assembly_id))
    completed_runs = sum(
        1
        for record in uow.selection_run_records.get_by_assembly_id(assembly_id)
        if record.status == SelectionRunStatus.COMPLETED
    )
    report = RecheckReport(
        total=len(respondents),
        ok=sum(1 for r in respondents if r.address_check_calc is AddressCheckCalc.OK),
        check=sum(1 for r in respondents if r.address_check_calc is AddressCheckCalc.CHECK),
        changed=changed,
        newly_check=newly_check,
        bad_decisions_cleared=cleared,
        completed_selection_runs=completed_runs,
    )
    logger.info(
        "address check pool rechecked",
        assembly_id=str(assembly_id),
        user_id=str(caused_by),
        total=report.total,
        ok=report.ok,
        check=report.check,
        changed=report.changed,
        bad_decisions_cleared=report.bad_decisions_cleared,
    )
    return report
