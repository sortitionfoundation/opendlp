"""ABOUTME: Respondent domain model for assembly participant pool management
ABOUTME: Contains Respondent class for tracking participants in the selection pool"""

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
    effective_address_check,
)
from opendlp.domain.address_matching import MatchResult
from opendlp.domain.value_objects import (
    ALLOWED_SELECTION_STATUS_TRANSITIONS,
    RespondentAction,
    RespondentSourceType,
    RespondentStatus,
)
from opendlp.translations import gettext as _

_UNSET: Any = object()


@dataclass(frozen=True)
class RespondentComment:
    """A timestamped note against a respondent, optionally tagged with an action."""

    text: str
    author_id: uuid.UUID
    created_at: datetime
    action: RespondentAction = RespondentAction.NONE
    # Set on SELECT comments so the activity view can link back to the run
    # that included this respondent, even after later status transitions
    # clear `Respondent.selection_run_id`. Set on RESET comments to the run
    # record of the reset.
    selection_run_id: uuid.UUID | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "author_id": str(self.author_id),
            "created_at": self.created_at.isoformat(),
            "action": self.action.value,
            "selection_run_id": str(self.selection_run_id) if self.selection_run_id else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RespondentComment:
        run_id_raw = data.get("selection_run_id")
        return cls(
            text=data["text"],
            author_id=uuid.UUID(data["author_id"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            action=RespondentAction(data.get("action", RespondentAction.NONE.value)),
            selection_run_id=uuid.UUID(run_id_raw) if run_id_raw else None,
        )


def normalise_field_name(key: str) -> str:
    """Normalise a field name for loose matching.

    Lowercases the key and strips everything that isn't ``a-z0-9``.
    Keys with no alphanumerics normalise to the empty string.
    """
    return re.sub(r"[^a-z0-9]", "", key.lower())


def matching_attribute_column(category_name: str, attribute_columns: list[str]) -> str:
    """The respondent attribute a target category is about, or "" if there is none.

    Matched loosely, so a "Age Range" category finds an ``age_range`` column. The
    targets page matches the same names case-insensitively but not loosely, so a
    category can have counts here and none there.
    """
    wanted = normalise_field_name(category_name)
    for column in attribute_columns:
        if normalise_field_name(column) == wanted:
            return column
    return ""


def pop_normalised(attrs: dict[str, Any], key: str, default: Any = None) -> Any:
    """Pop a key from dict using normalised matching.

    Matches keys like "canAttend", "can_attend", "CAN_ATTEND" to "can_attend".
    """
    key_normal = normalise_field_name(key)
    for k in list(attrs.keys()):
        if normalise_field_name(k) == key_normal:
            return attrs.pop(k)
    return default


# Top-level Respondent fields that must not be shadowed by an attribute key.
# Kept in sync with the Respondent constructor signature.
_RESERVED_FIELD_NAMES: frozenset[str] = frozenset(
    normalise_field_name(name)
    for name in (
        "id",
        "assembly_id",
        "external_id",
        "selection_status",
        "selection_run_id",
        "consent",
        "stay_on_db",
        "eligible",
        "can_attend",
        "email",
        "source_type",
        "registration_page_id",
        "created_at",
        "updated_at",
        "comments",
        "address_check",
        "address_check_calc",
        "address_check_reason",
        "address_check_decision",
        "address_check_matched_id",
    )
)


# Internal, export-only columns recognised and skipped on import. They mirror
# the extra columns build_respondent_table appends, so an exported file
# re-imports without colliding with reserved Respondent field names.
INTERNAL_IMPORT_SKIP_COLUMNS = (
    "selection_status",
    "selection_run_id",
    "selection_round",
    "source_type",
    "registration_page",
    "created_at",
    "updated_at",
    "view_url",
)

# Columns the import reads into a top-level Respondent field rather than an attribute.
IMPORT_LIFTED_COLUMNS = ("consent", "eligible", "can_attend", "stay_on_db", "email")

_IMPORT_HANDLED_FIELD_NAMES: frozenset[str] = frozenset(
    normalise_field_name(name) for name in (*INTERNAL_IMPORT_SKIP_COLUMNS, *IMPORT_LIFTED_COLUMNS)
)


def is_reserved_import_header(header: str) -> bool:
    """True if an imported non-ID column would collide with a reserved Respondent field.

    Columns the import lifts into a top-level field, or skips as export-only,
    are handled and so are not reported.
    """
    normalised = normalise_field_name(header)
    return normalised in _RESERVED_FIELD_NAMES and normalised not in _IMPORT_HANDLED_FIELD_NAMES


def is_reserved_question_key(key: str) -> bool:
    """True if a question with this key would collide with a reserved Respondent field.

    The questions that fill a top-level field, such as the email address, have
    that field's name as their key and are not reported.
    """
    lifted = {normalise_field_name(name) for name in IMPORT_LIFTED_COLUMNS}
    normalised = normalise_field_name(key)
    return normalised in _RESERVED_FIELD_NAMES and normalised not in lifted


def _state_name(state: AddressCheckState) -> str:
    """The word a comment uses for an address check value. Stored in English, like the status comments."""
    return state.value or "NOT CHECKED"


def validate_no_field_name_collisions(field_names: Iterable[str]) -> None:
    """Reject attribute field name sets that would collide after normalisation.

    Two keys that normalise to the same value are rejected. Keys that
    normalise to the empty string are rejected. Keys that normalise to
    the name of a reserved top-level Respondent field are rejected.
    """
    seen: dict[str, str] = {}
    for name in field_names:
        normalised = normalise_field_name(name)
        if not normalised:
            raise ValueError(f"Field name {name!r} normalises to an empty string")
        if normalised in _RESERVED_FIELD_NAMES:
            raise ValueError(f"Field name {name!r} collides with a reserved Respondent field ({normalised!r})")
        if normalised in seen:
            raise ValueError(f"Field names {seen[normalised]!r} and {name!r} both normalise to {normalised!r}")
        seen[normalised] = name


class Respondent:
    """Respondent domain model for participant tracking"""

    def __init__(
        self,
        assembly_id: uuid.UUID,
        external_id: str,
        selection_status: RespondentStatus = RespondentStatus.POOL,
        selection_run_id: uuid.UUID | None = None,
        consent: bool | None = None,
        stay_on_db: bool | None = None,
        eligible: bool | None = None,
        can_attend: bool | None = None,
        email: str = "",
        source_type: RespondentSourceType = RespondentSourceType.MANUAL_ENTRY,
        registration_page_id: uuid.UUID | None = None,
        attributes: dict[str, Any] | None = None,
        respondent_id: uuid.UUID | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        comments: list[RespondentComment] | None = None,
        address_check_calc: AddressCheckCalc = AddressCheckCalc.NOT_CHECKED,
        address_check_reason: AddressCheckReason = AddressCheckReason.NONE,
        address_check_decision: AddressCheckDecision = AddressCheckDecision.NONE,
        address_check_matched_id: uuid.UUID | None = None,
    ):
        if not external_id.strip():
            raise ValueError("external_id is required")

        self.id = respondent_id or uuid.uuid4()
        self.assembly_id = assembly_id
        self.external_id = external_id.strip()
        self.selection_status = selection_status
        self.selection_run_id = selection_run_id
        self.consent = consent
        self.stay_on_db = stay_on_db
        self.eligible = eligible
        self.can_attend = can_attend
        self.email = email.strip()
        self.source_type = source_type
        self.registration_page_id = registration_page_id
        self.attributes = attributes or {}
        validate_no_field_name_collisions(self.attributes.keys())
        self.created_at = created_at or datetime.now(UTC)
        self.updated_at = updated_at or datetime.now(UTC)
        self.comments: list[RespondentComment] = list(comments) if comments else []
        self.address_check_calc = address_check_calc
        self.address_check_reason = address_check_reason
        self.address_check_decision = address_check_decision
        self.address_check_matched_id = address_check_matched_id

    def mark_as_selected(self, selection_run_id: uuid.UUID) -> None:
        """Mark respondent as selected in a specific selection run"""
        self.selection_status = RespondentStatus.SELECTED
        self.selection_run_id = selection_run_id
        self.updated_at = datetime.now(UTC)

    def mark_as_confirmed(self) -> None:
        """Mark selected respondent as confirmed"""
        if self.selection_status != RespondentStatus.SELECTED:
            raise ValueError("Only selected respondents can be marked as confirmed")
        self.selection_status = RespondentStatus.CONFIRMED
        self.updated_at = datetime.now(UTC)

    def mark_as_withdrawn(self) -> None:
        """Mark respondent as withdrawn"""
        if self.selection_status not in (RespondentStatus.SELECTED, RespondentStatus.CONFIRMED):
            raise ValueError("Only selected or confirmed respondents can be withdrawn")
        self.selection_status = RespondentStatus.WITHDRAWN
        self.updated_at = datetime.now(UTC)

    def add_comment(
        self,
        text: str,
        author_id: uuid.UUID,
        action: RespondentAction = RespondentAction.NONE,
        selection_run_id: uuid.UUID | None = None,
    ) -> None:
        """Append a comment authored by the given user."""
        text = text.strip()
        if not text:
            raise ValueError("Comment text is required")
        new_comment = RespondentComment(
            text=text,
            author_id=author_id,
            created_at=datetime.now(UTC),
            action=action,
            selection_run_id=selection_run_id,
        )
        # Reassign rather than mutate in place so SQLAlchemy's JSON column
        # change-detection sees the new value.
        self.comments = [*self.comments, new_comment]
        self.updated_at = datetime.now(UTC)

    def _apply_flag_edits(
        self,
        email: str | None,
        eligible: bool | None,
        can_attend: bool | None,
        consent: bool | None,
        stay_on_db: bool | None,
    ) -> bool:
        changed = False
        if email is not _UNSET:
            new_email = (email or "").strip()
            if new_email != self.email:
                self.email = new_email
                changed = True
        flag_updates = (
            ("eligible", eligible),
            ("can_attend", can_attend),
            ("consent", consent),
            ("stay_on_db", stay_on_db),
        )
        for attr_name, new_value in flag_updates:
            if new_value is _UNSET:
                continue
            if getattr(self, attr_name) != new_value:
                setattr(self, attr_name, new_value)
                changed = True
        return changed

    def apply_edit(
        self,
        *,
        author_id: uuid.UUID,
        comment: str,
        email: str | None = _UNSET,
        eligible: bool | None = _UNSET,
        can_attend: bool | None = _UNSET,
        consent: bool | None = _UNSET,
        stay_on_db: bool | None = _UNSET,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """Apply an edit from the backoffice. `comment` is required.

        Sentinels on email/eligible/can_attend/consent/stay_on_db let callers
        distinguish "leave alone" from "set to None". Attributes, when passed,
        are merged into the existing dict.
        """
        comment = comment.strip()
        if not comment:
            raise ValueError("A comment is required on edit")
        if self.selection_status == RespondentStatus.DELETED:
            raise ValueError("Cannot edit a DELETED respondent")

        changed = self._apply_flag_edits(email, eligible, can_attend, consent, stay_on_db)
        if attributes:
            merged = {**self.attributes, **attributes}
            validate_no_field_name_collisions(merged.keys())
            if merged != self.attributes:
                self.attributes = merged
                changed = True

        if not changed:
            raise ValueError("No changes submitted")

        self.updated_at = datetime.now(UTC)
        self.add_comment(comment, author_id, action=RespondentAction.EDIT)

    def apply_status_transition(
        self,
        *,
        new_status: RespondentStatus,
        author_id: uuid.UUID,
        comment: str,
    ) -> None:
        """Transition selection_status via a backoffice action.

        Only moves listed in ALLOWED_SELECTION_STATUS_TRANSITIONS succeed.
        Records an EDIT comment prefixed with 'Status: OLD -> NEW. '.
        """
        comment = comment.strip()
        if not comment:
            raise ValueError("A comment is required when changing selection status")
        allowed = ALLOWED_SELECTION_STATUS_TRANSITIONS.get(self.selection_status, [])
        if new_status not in allowed:
            raise ValueError(f"Transition {self.selection_status.value} -> {new_status.value} is not allowed")
        old = self.selection_status
        self.selection_status = new_status
        if old == RespondentStatus.POOL or new_status == RespondentStatus.POOL:
            # Manual override out of POOL has no algorithmic run behind it;
            # moves back into POOL similarly belong to no run.
            self.selection_run_id = None
        self.updated_at = datetime.now(UTC)
        self.add_comment(
            f"Status: {old.value} → {new_status.value}. {comment}",
            author_id,
            action=RespondentAction.STATUS_CHANGE,
        )

    def delete_personal_data(self, author_id: uuid.UUID, comment: str) -> None:
        """Blank PII, flip status to DELETED, append the deletion comment."""
        comment = comment.strip()
        if not comment:
            raise ValueError("A comment is required when deleting personal data")
        self.selection_status = RespondentStatus.DELETED
        self.selection_run_id = None
        self.email = ""
        self.consent = None
        self.stay_on_db = None
        self.eligible = None
        self.can_attend = None
        self.attributes = dict.fromkeys(self.attributes, "")
        self.clear_address_check()
        self.add_comment(comment, author_id, action=RespondentAction.DELETE)

    def reset_to_pool(self, author_id: uuid.UUID, selection_run_id: uuid.UUID) -> None:
        """Reset respondent back to pool status, clearing any selection run association.

        Records a RESET comment carrying the id of the reset's run record. A
        respondent already in the pool is left untouched, with no comment.
        """
        if self.selection_status == RespondentStatus.POOL:
            return
        old = self.selection_status
        self.selection_status = RespondentStatus.POOL
        self.selection_run_id = None
        self.updated_at = datetime.now(UTC)
        self.add_comment(
            f"Status: {old.value} → {RespondentStatus.POOL.value}. Reset all to pool",
            author_id,
            action=RespondentAction.RESET,
            selection_run_id=selection_run_id,
        )

    def passes_selection_checks(self) -> bool:
        """The part of "available for selection" that is about the respondent and not their status.

        Only an explicit False rules someone out; None means not yet set.
        """
        return self.eligible is not False and self.can_attend is not False

    def is_available_for_selection(self, *, address_check: bool) -> bool:
        """Whether a selection may pick this respondent.

        ``address_check`` says whether the project's address check applies. If
        it does, only an address check of OK will do: someone waiting for a
        decision, refused, or never checked is not available.
        """
        if address_check and self.address_check is not AddressCheckState.OK:
            return False
        return self.selection_status == RespondentStatus.POOL and self.passes_selection_checks()

    @property
    def address_check(self) -> AddressCheckState:
        """The address check value that counts: the decision if there is one, otherwise the calculated value."""
        return effective_address_check(self.address_check_calc, self.address_check_decision)

    def _comment_on_address_check(self, old: AddressCheckState, author_id: uuid.UUID, text: str) -> None:
        change = f"Address check: {_state_name(old)} → {_state_name(self.address_check)}."
        self.add_comment(f"{change} {text}".strip(), author_id, action=RespondentAction.ADDRESS_CHECK)

    def record_address_check(
        self,
        result: MatchResult,
        clear_decision_by: uuid.UUID | None = None,
        clear_reason: str = "",
    ) -> bool:
        """Store what the matcher said. Returns whether anything changed.

        A decision is left alone, and so is the address a reviewer picked for
        it, unless `clear_decision_by` names the user whose action overrides
        it: then the decision is cleared with a comment in their name. A
        calculated value changing writes no comment - it is not a user's act.
        """
        before = (
            self.address_check_calc,
            self.address_check_reason,
            self.address_check_decision,
            self.address_check_matched_id,
        )
        old_state = self.address_check
        had_decision = self.address_check_decision is not AddressCheckDecision.NONE
        clearing = had_decision and clear_decision_by is not None
        self.address_check_calc = result.calc
        self.address_check_reason = result.reason
        if clearing:
            self.address_check_decision = AddressCheckDecision.NONE
        if clearing or not had_decision:
            self.address_check_matched_id = result.matched_id
        if clearing and clear_decision_by is not None:
            self._comment_on_address_check(old_state, clear_decision_by, f"Decision cleared: {clear_reason}".strip())
        changed = before != (
            self.address_check_calc,
            self.address_check_reason,
            self.address_check_decision,
            self.address_check_matched_id,
        )
        if changed:
            self.updated_at = datetime.now(UTC)
        return changed

    def decide_address_check(
        self,
        decision: AddressCheckDecision,
        author_id: uuid.UUID,
        matched_id: uuid.UUID | None = None,
        note: str = "",
    ) -> None:
        """Record a person's decision of OK or BAD, with a comment saying who and what changed.

        An OK may name the invited address it is, and keeps the one already
        matched if it names none. A BAD never has one.
        """
        if decision is AddressCheckDecision.NONE:
            raise ValueError("A decision must be OK or BAD; use clear_address_check_decision to remove one")
        old_state = self.address_check
        self.address_check_decision = decision
        if decision is AddressCheckDecision.BAD:
            self.address_check_matched_id = None
        elif matched_id is not None:
            self.address_check_matched_id = matched_id
        self._comment_on_address_check(old_state, author_id, note)

    def clear_address_check_decision(self, author_id: uuid.UUID, note: str = "") -> None:
        """Remove a person's decision, leaving the calculated value to count again."""
        if self.address_check_decision is AddressCheckDecision.NONE:
            return
        old_state = self.address_check
        self.address_check_decision = AddressCheckDecision.NONE
        self.address_check_matched_id = None
        self._comment_on_address_check(old_state, author_id, f"Decision cleared. {note}".strip())

    def clear_address_check(self) -> None:
        """Empty everything the address check stored. No comment."""
        self.address_check_calc = AddressCheckCalc.NOT_CHECKED
        self.address_check_reason = AddressCheckReason.NONE
        self.address_check_decision = AddressCheckDecision.NONE
        self.address_check_matched_id = None

    def get_attribute(self, key: str, default: Any = None) -> Any:
        """Safely get attribute value"""
        return self.attributes.get(key, default)

    def display_name(self, field_names: list[str]) -> str:
        """Build a human-readable name from the given attribute fields.

        Joins non-empty values from ``field_names`` with a single space.
        Falls back to the local-part of the email, then to ``external_id``.
        """
        if self.selection_status == RespondentStatus.DELETED:
            return _("Name deleted")
        parts = []
        for field in field_names:
            value = self.attributes.get(field)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                parts.append(text)
        if parts:
            return " ".join(parts)
        if self.email:
            return self.email.split("@", 1)[0]
        return self.external_id

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Respondent):
            return False
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)

    def create_detached_copy(self) -> Respondent:
        """Create a detached copy for use outside SQLAlchemy sessions."""
        return Respondent(
            assembly_id=self.assembly_id,
            external_id=self.external_id,
            selection_status=self.selection_status,
            selection_run_id=self.selection_run_id,
            consent=self.consent,
            stay_on_db=self.stay_on_db,
            eligible=self.eligible,
            can_attend=self.can_attend,
            email=self.email,
            source_type=self.source_type,
            registration_page_id=self.registration_page_id,
            attributes=self.attributes,
            respondent_id=self.id,
            created_at=self.created_at,
            updated_at=self.updated_at,
            comments=list(self.comments),
            address_check_calc=self.address_check_calc,
            address_check_reason=self.address_check_reason,
            address_check_decision=self.address_check_decision,
            address_check_matched_id=self.address_check_matched_id,
        )
