"""ABOUTME: Value objects for the address check - the calculated value, the reason and their friends
ABOUTME: Plain enums and dataclasses with no database or Flask dependency"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum

from opendlp.domain.respondent_derivation import normalise_lookup_key

MAX_INVITE_ROWS = 200_000
MAX_INVITE_CELL_LENGTH = 255
MAX_INVITE_LINES = 12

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

    Row numbers are 1-based, as a spreadsheet shows them. `refused_rows` and
    `too_many_rows` mean the file should not be stored at all.
    """

    rows: list[InviteRow] = field(default_factory=list)
    heading_skipped: bool = False
    duplicates: int = 0
    rows_without_lines: int = 0
    rows_without_postcode: int = 0
    refused_rows: list[int] = field(default_factory=list)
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


def read_invite_table(raw_rows: Sequence[Sequence[str]]) -> InviteTable:
    """Read the rows of an invite file: postcode in the first column, address lines after it, no heading.

    A first row that is plainly a heading is skipped. A repeated postcode at
    the end of a row is dropped. Rows that are the same address are kept once.
    """
    table = InviteTable()
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for row_number, raw in enumerate(raw_rows, start=1):
        cells = [str(cell).strip() for cell in raw]
        if not any(cells):
            continue
        if row_number == 1 and is_postcode_heading(cells[0]):
            table.heading_skipped = True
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
        if len(table.rows) > MAX_INVITE_ROWS:
            table.too_many_rows = True
            table.rows.pop()
            break
    return table
