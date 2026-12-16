"""ABOUTME: Value objects for the address check - the calculated value, the reason and their friends
ABOUTME: Plain enums and dataclasses with no database or Flask dependency"""

from enum import Enum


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
