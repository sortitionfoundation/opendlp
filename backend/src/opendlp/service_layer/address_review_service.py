"""ABOUTME: Reviewing the respondents whose address the matcher could not settle: the queue, one review, the decision
ABOUTME: A person's decision of OK or BAD outranks the matcher's value, and every one is recorded as a comment"""

import uuid
from dataclasses import dataclass, field

import structlog

from opendlp.domain import activity_events
from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
    InvitedAddress,
    postcode_key,
)
from opendlp.domain.address_matching import Candidate, MatchRules, entered_search_keys, suggest_addresses
from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import RespondentStatus
from opendlp.service_layer.address_check_service import (
    AddressCheckContext,
    AddressCheckError,
    apply_address_check,
    as_listed,
    check_entered_address,
    entered_address,
    load_address_check_context,
)
from opendlp.service_layer.exceptions import RespondentNotFoundError
from opendlp.service_layer.permissions import require_project_permission_for
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import lazy_gettext as _l

logger = structlog.get_logger(__name__)

# A postcode can hold a thousand addresses; a person can use the best few.
CANDIDATE_LIMIT = 20
SUGGESTION_LIMIT = 10
# How many addresses sharing a number or a word start with the one typed are
# read from other postcodes, for the matcher to pick the suggestions from.
SUGGESTION_SEARCH_LIMIT = 1000
REVIEW_QUEUE_PAGE = 50


@dataclass(frozen=True)
class ReviewQueueEntry:
    """One respondent in the review queue, or one sharing an invited address with the respondent under review."""

    respondent_id: uuid.UUID
    external_id: str
    display_name: str
    state: AddressCheckState
    reason: AddressCheckReason


@dataclass(frozen=True)
class ReviewQueue:
    """One page of the review queue, and how many are waiting in all."""

    entries: list[ReviewQueueEntry]
    total: int


@dataclass(frozen=True)
class AddressReview:
    """Everything a person needs to decide about one respondent's address.

    ``candidates`` are the invited addresses at the postcode typed, best first,
    and only the best few of a long list.
    ``suggestions`` are from other postcodes, as the postcode may be the mistake.
    There are none when the matcher says OK, or when an address at the postcode
    typed has both the numbers and the words.
    """

    respondent_id: uuid.UUID
    external_id: str
    display_name: str
    postcode: str
    lines: tuple[str, ...]
    state: AddressCheckState
    calc: AddressCheckCalc
    decision: AddressCheckDecision
    reason: AddressCheckReason
    candidates: list[Candidate] = field(default_factory=list)
    suggestions: list[Candidate] = field(default_factory=list)
    matched: InvitedAddress | None = None
    also_matched: list[ReviewQueueEntry] = field(default_factory=list)


def _entry(respondent: Respondent, assembly: Assembly) -> ReviewQueueEntry:
    return ReviewQueueEntry(
        respondent_id=respondent.id,
        external_id=respondent.external_id,
        display_name=respondent.display_name(assembly.name_fields),
        state=respondent.address_check,
        reason=respondent.address_check_reason,
    )


def _context_or_refuse(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> AddressCheckContext:
    context = load_address_check_context(uow, assembly_id)
    if context is None:
        raise AddressCheckError(_l("The address check is switched off for this project"))
    return context


def _respondent_to_review(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, respondent_id: uuid.UUID, *, to_change: bool = False
) -> Respondent:
    """The respondent, if they are this project's and have an address to check.

    `to_change` holds them and the invited addresses until the change is
    committed, so two reviewers, or a reviewer and a recheck, take turns.
    """
    if to_change:
        uow.lock_invited_addresses(assembly_id, shared=True)
    respondent = uow.respondents.get_for_update(respondent_id) if to_change else uow.respondents.get(respondent_id)
    if not respondent or respondent.assembly_id != assembly_id:
        raise RespondentNotFoundError(f"Respondent {respondent_id} not found in assembly {assembly_id}")
    assert isinstance(respondent, Respondent)
    if respondent.selection_status == RespondentStatus.DELETED:
        raise AddressCheckError(_l("This respondent's details have been deleted, so there is no address to check"))
    return respondent


def address_review_queue(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    *,
    limit: int = REVIEW_QUEUE_PAGE,
    offset: int = 0,
) -> ReviewQueue:
    """One page of the respondents waiting for a person to look at their address, in the order to review them.

    Empty while the project's check is off.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.REVIEW_ADDRESS_CHECK)
    if assembly.address_check is None or not assembly.address_check.enabled:
        return ReviewQueue(entries=[], total=0)
    waiting = uow.respondents.get_waiting_for_address_check(assembly_id, limit=limit, offset=offset)
    return ReviewQueue(
        entries=[_entry(respondent, assembly) for respondent in waiting],
        total=uow.respondents.count_waiting_for_address_check(assembly_id),
    )


def _found_at_the_postcode(candidates: list[Candidate], rules: MatchRules) -> bool:
    """Whether one has the numbers and the words. Number 12 on another street is not enough."""
    return any(found.numbers_match and found.word_score >= rules.word_threshold for found in candidates)


def get_address_review(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, respondent_id: uuid.UUID
) -> AddressReview:
    """What a reviewer sees for one respondent: what they typed, and the invited addresses it might be.

    Only reads: the matcher runs to rank the candidates, and nothing is stored.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.REVIEW_ADDRESS_CHECK)
    context = _context_or_refuse(uow, assembly_id)
    respondent = _respondent_to_review(uow, assembly_id, respondent_id)

    entered = entered_address(respondent, context.settings)
    result = check_entered_address(entered, context, rank_candidates=True)
    candidates = list(result.candidates[:CANDIDATE_LIMIT])
    suggestions: list[Candidate] = []
    if result.calc is not AddressCheckCalc.OK and not _found_at_the_postcode(candidates, context.rules):
        keys = entered_search_keys(entered, context.rules)
        elsewhere = uow.invited_addresses.get_sharing_search_keys(
            assembly_id,
            number_parts=keys.number_parts,
            word_starts=keys.word_starts,
            away_from_postcode_key=postcode_key(entered.postcode),
            limit=SUGGESTION_SEARCH_LIMIT,
        )
        suggestions = suggest_addresses(
            entered, [as_listed(address) for address in elsewhere], context.rules, limit=SUGGESTION_LIMIT
        )

    matched: InvitedAddress | None = None
    also_matched: list[ReviewQueueEntry] = []
    if respondent.address_check_matched_id is not None:
        matched = uow.invited_addresses.get(respondent.address_check_matched_id)
        also_matched = [
            _entry(other, assembly)
            for other in uow.respondents.get_by_matched_address(assembly_id, respondent.address_check_matched_id)
            if other.id != respondent.id
        ]

    return AddressReview(
        respondent_id=respondent.id,
        external_id=respondent.external_id,
        display_name=respondent.display_name(assembly.name_fields),
        postcode=entered.postcode,
        lines=tuple(line for line in entered.lines if line),
        state=respondent.address_check,
        calc=respondent.address_check_calc,
        decision=respondent.address_check_decision,
        reason=respondent.address_check_reason,
        candidates=candidates,
        suggestions=suggestions,
        matched=matched,
        also_matched=also_matched,
    )


def decide_address_check(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
    decision: AddressCheckDecision,
    matched_id: uuid.UUID | None = None,
    note: str = "",
) -> None:
    """Record a person's decision that a respondent's address is OK or BAD. The note is optional.

    An OK may name the invited address it is, which must be one of this project's.
    One that names none keeps the address the respondent was already matched to.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.REVIEW_ADDRESS_CHECK)
    _context_or_refuse(uow, assembly_id)
    respondent = _respondent_to_review(uow, assembly_id, respondent_id, to_change=True)
    if decision is AddressCheckDecision.NONE:
        raise AddressCheckError(_l("Choose OK or Bad"))
    if decision is AddressCheckDecision.OK and matched_id is not None:
        address = uow.invited_addresses.get(matched_id)
        if address is None or address.assembly_id != assembly_id:
            raise AddressCheckError(_l("That address is not one of this project's invited addresses"))

    respondent.decide_address_check(decision, user_id, matched_id=matched_id, note=note.strip())
    uow.record(activity_events.AddressCheckDecided(assembly_id, respondent_id=respondent_id, decision=decision))
    logger.info(
        "address check decided",
        assembly_id=str(assembly_id),
        respondent_id=str(respondent_id),
        user_id=str(user_id),
        decision=decision.value,
    )


def clear_address_check_decision(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
    note: str = "",
) -> None:
    """Undo a person's decision, so that the matcher's own value counts again.

    The matcher runs again, which puts back the address it matched, if any.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.REVIEW_ADDRESS_CHECK)
    context = _context_or_refuse(uow, assembly_id)
    respondent = _respondent_to_review(uow, assembly_id, respondent_id, to_change=True)
    if respondent.address_check_decision is AddressCheckDecision.NONE:
        return
    respondent.clear_address_check_decision(user_id, note=note.strip())
    apply_address_check(respondent, context)
    uow.record(activity_events.AddressCheckDecisionCleared(assembly_id, respondent_id=respondent_id))
    logger.info(
        "address check decision cleared",
        assembly_id=str(assembly_id),
        respondent_id=str(respondent_id),
        user_id=str(user_id),
    )
