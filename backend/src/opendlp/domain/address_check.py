"""ABOUTME: Value objects for the address check - the calculated value, the reason and their friends
ABOUTME: Plain enums and dataclasses with no database or Flask dependency"""

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from opendlp.domain.respondent_derivation import normalise_lookup_key
from opendlp.translations import lazy_gettext as _l

MAX_INVITE_ROWS = 200_000
MAX_INVITE_CELL_LENGTH = 255
MAX_INVITE_LINES = 12
# As long as the columns that store a postcode and its key.
MAX_INVITE_POSTCODE_LENGTH = 32

# What the first cell of a heading row looks like once lower-cased and stripped
# of everything but letters and digits. No real postcode is one of these.
_POSTCODE_HEADINGS = frozenset({
    "postcode",
    "postcodes",
    "postalcode",
    "postalcodes",
    "zip",
    "zipcode",
    "zipcodes",
    "ziproyalmail",
    "eircode",
    "plz",
})
_NOT_ALPHANUMERIC = re.compile(r"[^a-z0-9]")


class AddressCheckCalc(Enum):
    """What the matcher said about a respondent's address. It never says BAD."""

    NOT_CHECKED = ""
    OK = "OK"
    CHECK = "CHECK"


class AddressCheckReason(Enum):
    """Why the matcher said CHECK. NONE when it said OK, or has not run."""

    NONE = ""
    NO_ADDRESS = "no_address"
    POSTCODE_NOT_ON_LIST = "postcode_not_on_list"
    NO_NUMBER_MATCH = "no_number_match"
    FLAT_DIFFERS = "flat_differs"
    PART_MISSING = "part_missing"
    WORDS_DIFFER = "words_differ"
    SEVERAL_MATCH = "several_match"


class AddressCheckDecision(Enum):
    """What a person decided about a respondent's address. NONE until someone has."""

    NONE = ""
    OK = "OK"
    BAD = "BAD"


class AddressCheckState(Enum):
    """The value that counts: the decision if there is one, otherwise the calculated value."""

    NOT_CHECKED = ""
    OK = "OK"
    CHECK = "CHECK"
    BAD = "BAD"

    @property
    def is_waiting(self) -> bool:
        """Neither accepted nor rejected: out of the pool until a person has looked."""
        return self in (AddressCheckState.CHECK, AddressCheckState.NOT_CHECKED)


address_check_state_labels = {
    AddressCheckState.NOT_CHECKED: _l("Not checked"),
    AddressCheckState.OK: _l("OK"),
    AddressCheckState.CHECK: _l("Check"),
    AddressCheckState.BAD: _l("Bad"),
}

address_check_calc_labels = {
    AddressCheckCalc.NOT_CHECKED: _l("Not checked"),
    AddressCheckCalc.OK: _l("OK"),
    AddressCheckCalc.CHECK: _l("Check"),
}

address_check_decision_labels = {
    AddressCheckDecision.NONE: _l("No decision"),
    AddressCheckDecision.OK: _l("OK"),
    AddressCheckDecision.BAD: _l("Bad"),
}

address_check_reason_labels = {
    AddressCheckReason.NONE: _l("No reason"),
    AddressCheckReason.NO_ADDRESS: _l("No address was entered"),
    AddressCheckReason.POSTCODE_NOT_ON_LIST: _l("The postcode is not on the list of invited addresses"),
    AddressCheckReason.NO_NUMBER_MATCH: _l("No invited address at this postcode has the same number"),
    AddressCheckReason.FLAT_DIFFERS: _l("Some of the numbers match an invited address, but not all of them"),
    AddressCheckReason.PART_MISSING: _l("Part of the address is missing"),
    AddressCheckReason.WORDS_DIFFER: _l("No invited address at this postcode is close enough to this one"),
    AddressCheckReason.SEVERAL_MATCH: _l("More than one invited address matches"),
}


def effective_address_check(calc: AddressCheckCalc, decision: AddressCheckDecision) -> AddressCheckState:
    return AddressCheckState(decision.value if decision is not AddressCheckDecision.NONE else calc.value)


def postcode_key(postcode: str) -> str:
    """The key the invited addresses are narrowed by. The one function to change when a country is added."""
    return normalise_lookup_key(postcode)


def address_lines_key(lines: Sequence[str]) -> tuple[str, ...]:
    """The lines of an address with case and spacing taken out, for telling whether two rows are the same."""
    return tuple(" ".join(line.split()).upper() for line in lines if line.strip())


@dataclass(frozen=True)
class InviteRow:
    """One address from an invite file: the postcode, then the address lines in order."""

    postcode: str
    lines: tuple[str, ...]

    @property
    def match_key(self) -> tuple[str, tuple[str, ...]]:
        return (postcode_key(self.postcode), address_lines_key(self.lines))


@dataclass
class InviteTable:
    """What reading an invite file gave: the rows to store, and counts of everything left out.

    Row numbers are 1-based, as a spreadsheet shows them. `refused_rows`,
    `long_postcode_rows` and `too_many_rows` mean the file should not be stored
    at all.
    """

    rows: list[InviteRow] = field(default_factory=list)
    heading_skipped: bool = False
    duplicates: int = 0
    rows_without_lines: int = 0
    rows_without_postcode: int = 0
    refused_rows: list[int] = field(default_factory=list)
    long_postcode_rows: list[int] = field(default_factory=list)
    too_many_rows: bool = False

    @property
    def distinct_postcodes(self) -> int:
        return len({postcode_key(row.postcode) for row in self.rows if row.postcode})


def is_postcode_heading(cell: str) -> bool:
    return _NOT_ALPHANUMERIC.sub("", cell.lower()) in _POSTCODE_HEADINGS


def _invite_row(cells: list[str]) -> InviteRow:
    postcode = cells[0]
    lines = [cell for cell in cells[1:] if cell]
    if postcode and lines and postcode_key(lines[-1]) == postcode_key(postcode):
        lines.pop()
    return InviteRow(postcode=postcode, lines=tuple(lines))


def read_invite_table(raw_rows: Sequence[Sequence[str]], max_rows: int = MAX_INVITE_ROWS) -> InviteTable:
    """Read the rows of an invite file: postcode in the first column, address lines after it, no heading.

    A first row that is plainly a heading is skipped, blank rows before it not
    counted. A repeated postcode at the end of a row is dropped. Rows that are
    the same address are kept once.
    """
    table = InviteTable()
    seen: set[tuple[str, tuple[str, ...]]] = set()
    is_first = True
    for row_number, raw in enumerate(raw_rows, start=1):
        cells = [str(cell).strip() for cell in raw]
        if not any(cells):
            continue
        if is_first and is_postcode_heading(cells[0]):
            table.heading_skipped = True
            is_first = False
            continue
        is_first = False
        if len(cells[0]) > MAX_INVITE_POSTCODE_LENGTH:
            table.long_postcode_rows.append(row_number)
            continue
        too_many_lines = sum(1 for cell in cells[1:] if cell) > MAX_INVITE_LINES
        if too_many_lines or any(len(cell) > MAX_INVITE_CELL_LENGTH for cell in cells):
            table.refused_rows.append(row_number)
            continue
        row = _invite_row(cells)
        if not row.lines:
            table.rows_without_lines += 1
            continue
        if row.match_key in seen:
            table.duplicates += 1
            continue
        seen.add(row.match_key)
        if not row.postcode:
            table.rows_without_postcode += 1
        table.rows.append(row)
        if len(table.rows) > max_rows:
            table.too_many_rows = True
            table.rows.pop()
            break
    return table


@dataclass
class InvitedAddress:
    """One address an invitation was sent to, as supplied. Personal data: never logged.

    `number_parts` and `word_starts` are the matcher's search keys for the
    address, kept so that addresses like a typed one can be found at other
    postcodes without reading the whole list.
    """

    assembly_id: uuid.UUID
    postcode: str
    lines: list[str]
    postcode_key: str = ""
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    number_parts: list[str] = field(default_factory=list)
    word_starts: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Imported here because the matcher imports this module.
        from opendlp.domain.address_matching import listed_search_keys  # noqa: PLC0415

        self.postcode = self.postcode.strip()
        self.lines = [line.strip() for line in self.lines if line.strip()]
        self.postcode_key = postcode_key(self.postcode)
        keys = listed_search_keys(self.postcode, self.lines)
        self.number_parts = sorted(keys.number_parts)
        self.word_starts = sorted(keys.word_starts)

    @classmethod
    def from_row(cls, assembly_id: uuid.UUID, row: InviteRow) -> InvitedAddress:
        return cls(assembly_id=assembly_id, postcode=row.postcode, lines=list(row.lines))

    @property
    def match_key(self) -> tuple[str, tuple[str, ...]]:
        return (self.postcode_key, address_lines_key(self.lines))

    def as_row(self) -> list[str]:
        """The address in the upload format: the postcode, then the lines."""
        return [self.postcode, *self.lines]


@dataclass
class AddressCheckSettings:
    """A project's address check: whether it is on, and which questions hold the address."""

    assembly_id: uuid.UUID
    enabled: bool = False
    postcode_field_key: str = ""
    address_line_field_keys: list[str] = field(default_factory=list)
    address_check_settings_id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def is_configured(self) -> bool:
        return bool(self.postcode_field_key and self.address_line_field_keys)

    def field_keys(self) -> list[str]:
        """Every question the check reads, the postcode first."""
        keys = [self.postcode_field_key] if self.postcode_field_key else []
        return [*keys, *self.address_line_field_keys]

    def set_questions(self, postcode_field_key: str, address_line_field_keys: Sequence[str]) -> None:
        self.postcode_field_key = postcode_field_key
        self.address_line_field_keys = list(address_line_field_keys)
        self.updated_at = datetime.now(UTC)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.updated_at = datetime.now(UTC)

    def entered_values(self, attributes: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
        """The postcode and address lines a respondent gave, read as text from their answers."""
        return (
            _as_text(attributes.get(self.postcode_field_key)),
            tuple(_as_text(attributes.get(key)) for key in self.address_line_field_keys),
        )

    def create_detached_copy(self) -> AddressCheckSettings:
        return AddressCheckSettings(**asdict(self))


def _as_text(value: Any) -> str:
    return "" if value is None else str(value).strip()
