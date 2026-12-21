"""ABOUTME: The address matcher - compares a typed address with the addresses invitations were sent to
ABOUTME: Pure functions over plain data: no database, no Flask, and no input makes them raise

The verdict comes from `check_address`, which is only ever given the invited
addresses at the respondent's own postcode: a different postcode is never
matched automatically. `suggest_addresses` ranks addresses from any set, for a
person reviewing a CHECK, and never produces a verdict.

The rule that carries the weight is that the number tokens ("42B", "2/1") must
be the same. They must also be in the same order, unless the words beside them
show which is the flat and which the house. Text similarity cannot tell 42 from 42B or 15
from 51, and the people the check exists to catch are often next door. Once the
numbers agree the words need only be roughly alike, but flat letters, floors and
street types must not conflict. The matcher says OK only
when it is sure and CHECK otherwise; it never says BAD.
"""

from opendlp.domain.address_check import postcode_key
from opendlp.domain.address_matching.deciding import (
    Candidate,
    MatchResult,
    PreparedAddresses,
    SearchKeys,
    check_address,
    entered_search_keys,
    listed_search_keys,
    suggest_addresses,
)
from opendlp.domain.address_matching.reading import (
    COMPASS_WORDS,
    DEFAULT_ABBREVIATIONS,
    DEFAULT_LOW_WEIGHT_WORDS,
    DEFAULT_RULES,
    MAX_ADDRESS_CHARS,
    MAX_TOKENS,
    STREET_TYPES,
    EnteredAddress,
    ListedAddress,
    MatchRules,
    NumberInPlace,
    ParsedAddress,
    parse_address,
)
from opendlp.domain.address_matching.rules import word_score

__all__ = [
    "COMPASS_WORDS",
    "DEFAULT_ABBREVIATIONS",
    "DEFAULT_LOW_WEIGHT_WORDS",
    "DEFAULT_RULES",
    "MAX_ADDRESS_CHARS",
    "MAX_TOKENS",
    "STREET_TYPES",
    "Candidate",
    "EnteredAddress",
    "ListedAddress",
    "MatchResult",
    "MatchRules",
    "NumberInPlace",
    "ParsedAddress",
    "PreparedAddresses",
    "SearchKeys",
    "check_address",
    "entered_search_keys",
    "listed_search_keys",
    "parse_address",
    "postcode_key",
    "suggest_addresses",
    "word_score",
]
