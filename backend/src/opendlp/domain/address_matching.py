"""ABOUTME: The address matcher - compares a typed address with the addresses invitations were sent to
ABOUTME: Pure functions over plain data: no database, no Flask, and no input makes them raise

The verdict comes from `check_address`, which is only ever given the invited
addresses at the respondent's own postcode: a different postcode is never
matched automatically. `suggest_addresses` ranks addresses from any set, for a
person reviewing a CHECK, and never produces a verdict.

The rule that carries the weight is that the number tokens ("42B", "2/1") must
be the same, in the same order. Text similarity cannot tell 42 from 42B or 15
from 51, and the people the check exists to catch are often next door. Once the
numbers agree the words need only be roughly alike. The matcher says OK only
when it is sure and CHECK otherwise; it never says BAD.
"""

import re
import unicodedata
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum
from itertools import pairwise
from types import MappingProxyType

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckReason, postcode_key

# An address longer than this is not an address. The limits keep the cost of
# scoring bounded whatever is typed into the form.
MAX_ADDRESS_CHARS = 500
MAX_TOKENS = 60

DEFAULT_ABBREVIATIONS: Mapping[str, str] = MappingProxyType({
    "ST": "STREET",
    "STR": "STREET",
    "RD": "ROAD",
    "AVE": "AVENUE",
    "AV": "AVENUE",
    "LN": "LANE",
    "DR": "DRIVE",
    "CL": "CLOSE",
    "CT": "COURT",
    "CRES": "CRESCENT",
    "CR": "CRESCENT",
    "PL": "PLACE",
    "SQ": "SQUARE",
    "TER": "TERRACE",
    "TCE": "TERRACE",
    "GDNS": "GARDENS",
    "GR": "GROVE",
    "GRV": "GROVE",
    "PK": "PARK",
    "PDE": "PARADE",
    "HWY": "HIGHWAY",
    "BLVD": "BOULEVARD",
    "APT": "FLAT",
    "APARTMENT": "FLAT",
    "N": "NORTH",
    "S": "SOUTH",
    "E": "EAST",
    "W": "WEST",
    "U": "UTCA",
})

# Words that say little about which address it is: street types, compass words
# and the words that introduce a flat. They are left out of the word score
# unless they are all there is.
DEFAULT_LOW_WEIGHT_WORDS: frozenset[str] = frozenset({
    "STREET",
    "ROAD",
    "AVENUE",
    "LANE",
    "DRIVE",
    "CLOSE",
    "COURT",
    "CRESCENT",
    "PLACE",
    "SQUARE",
    "TERRACE",
    "GARDENS",
    "GROVE",
    "PARK",
    "PARADE",
    "HIGHWAY",
    "BOULEVARD",
    "WAY",
    "UTCA",
    "NORTH",
    "SOUTH",
    "EAST",
    "WEST",
    "FLAT",
    "UNIT",
    "THE",
    "NO",
    "NUMBER",
})

_JOINERS = "/-"
_WORD_START = 3
_SEPARATORS = re.compile(r"[^\w/\-]+", re.UNICODE)
_JOINER_SPLIT = re.compile(r"[/\-]")
_DIGITS_AND_LETTER = re.compile(r"^(\d+)[^\W\d_]?$", re.UNICODE)


class NumberRule(Enum):
    """When two addresses have "the same numbers". EXACT is the rule in use; the others are for measuring."""

    EXACT = "exact"
    ANY_ORDER = "any_order"
    SPLIT_ANY_ORDER = "split_any_order"


@dataclass(frozen=True)
class MatchRules:
    word_threshold: int = 80
    no_number_threshold: int = 95
    number_rule: NumberRule = NumberRule.EXACT
    abbreviations: Mapping[str, str] = DEFAULT_ABBREVIATIONS
    low_weight_words: frozenset[str] = DEFAULT_LOW_WEIGHT_WORDS


DEFAULT_RULES = MatchRules()


@dataclass(frozen=True)
class EnteredAddress:
    """What a respondent typed: the postcode, and the address lines in the settings' order."""

    postcode: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class ListedAddress:
    """One invited address, as the matcher needs it."""

    invited_address_id: uuid.UUID
    postcode: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class ParsedAddress:
    """An address split into number tokens (anything with a digit) and word tokens, in order."""

    numbers: tuple[str, ...]
    words: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not self.numbers and not self.words


@dataclass(frozen=True)
class Candidate:
    invited_address_id: uuid.UUID
    postcode: str
    lines: tuple[str, ...]
    word_score: int
    numbers_match: bool
    same_postcode: bool


@dataclass(frozen=True)
class MatchResult:
    calc: AddressCheckCalc
    reason: AddressCheckReason
    matched_id: uuid.UUID | None
    candidates: tuple[Candidate, ...]


def _tokens(lines: Iterable[str]) -> list[str]:
    text = " ".join(str(line) for line in lines)[:MAX_ADDRESS_CHARS]
    text = unicodedata.normalize("NFKC", text).upper().replace("'", "").replace("’", "")
    tokens: list[str] = []
    for raw in _SEPARATORS.split(text.replace("_", " ")):
        token = raw.strip(_JOINERS)
        if _has_digit(token):
            tokens.append(token)
        else:
            tokens.extend(part for part in _JOINER_SPLIT.split(token) if part)
    return tokens[:MAX_TOKENS]


def _has_digit(token: str) -> bool:
    return any(char.isdigit() for char in token)


def _glue_lone_letters(tokens: list[str]) -> list[str]:
    """Join "42 B" into "42B": a single letter straight after a plain number is part of the number."""
    glued: list[str] = []
    for token in tokens:
        if glued and len(token) == 1 and token.isalpha() and glued[-1].isdigit():
            glued[-1] += token
        else:
            glued.append(token)
    return glued


def parse_address(lines: Iterable[str], rules: MatchRules = DEFAULT_RULES) -> ParsedAddress:
    numbers: list[str] = []
    words: list[str] = []
    for token in _glue_lone_letters(_tokens(lines)):
        if _has_digit(token):
            numbers.append(token)
        else:
            words.append(rules.abbreviations.get(token, token))
    return ParsedAddress(numbers=tuple(numbers), words=tuple(words))


def _significant_words(words: Sequence[str], rules: MatchRules) -> list[str]:
    significant = [word for word in words if word not in rules.low_weight_words]
    return significant or list(words)


def _similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def word_score(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules = DEFAULT_RULES) -> int:
    """How much of what was typed is found in the listed address, 0 to 100.

    Each typed word is scored against its best match among the listed words,
    and against each pair of neighbouring listed words run together, so that
    "Meadowview" finds "MEADOW VIEW". Words the respondent left out cost
    nothing. With no words typed there is nothing to disagree with: 100.
    """
    entered_words = _significant_words(entered.words, rules)
    if not entered_words:
        return 100
    listed_words = _significant_words(listed.words, rules)
    if not listed_words:
        return 0
    targets = set(listed_words) | {a + b for a, b in pairwise(listed_words)}
    total = sum(max(_similarity(word, target) for target in targets) for word in entered_words)
    return round(100 * total / len(entered_words))


def _number_parts(numbers: Sequence[str]) -> set[str]:
    """The pieces of the number tokens, for asking whether two addresses share a street number.

    "50/3" gives 50 and 3; "42B" gives 42B and 42. Used only to choose a reason
    and to rank candidates - never to say OK.
    """
    parts: set[str] = set()
    for token in numbers:
        for part in _JOINER_SPLIT.split(token):
            if not part:
                continue
            parts.add(part)
            plain = _DIGITS_AND_LETTER.match(part)
            if plain:
                parts.add(plain.group(1))
    return parts


def same_numbers(a: Sequence[str], b: Sequence[str], rule: NumberRule) -> bool:
    if rule is NumberRule.EXACT:
        return tuple(a) == tuple(b)
    if rule is NumberRule.ANY_ORDER:
        return sorted(a) == sorted(b)
    return sorted(part for token in a for part in _JOINER_SPLIT.split(token) if part) == sorted(
        part for token in b for part in _JOINER_SPLIT.split(token) if part
    )


def _is_subsequence(short: Sequence[str], long: Sequence[str]) -> bool:
    remaining = iter(long)
    return all(token in remaining for token in short)


@dataclass(frozen=True)
class _Listed:
    listed: ListedAddress
    parsed: ParsedAddress
    number_parts: frozenset[str]
    postcode_key: str


class PreparedAddresses:
    """Listed addresses read once, for checking many respondents against the same ones.

    Reading an address into numbers and words is most of the cost of a check,
    and a whole-pool recheck asks about the same postcode's addresses again and
    again. `check_address` and `suggest_addresses` take one of these wherever
    they take a plain sequence of addresses.
    """

    def __init__(self, addresses: Iterable[ListedAddress], rules: MatchRules = DEFAULT_RULES) -> None:
        self.rules = rules
        self._items = [_read_listed(listed, rules) for listed in addresses]
        self._by_numbers: dict[tuple[str, ...], list[_Listed]] = {}
        for item in self._items:
            self._by_numbers.setdefault(item.parsed.numbers, []).append(item)

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[_Listed]:
        return iter(self._items)

    def with_exactly(self, numbers: tuple[str, ...]) -> list[_Listed]:
        """The addresses whose numbers are these, in this order."""
        return self._by_numbers.get(numbers, [])


def _read_listed(listed: ListedAddress, rules: MatchRules) -> _Listed:
    parsed = parse_address(listed.lines, rules)
    return _Listed(listed, parsed, frozenset(_number_parts(parsed.numbers)), postcode_key(listed.postcode))


def _read_all(addresses: Iterable[ListedAddress] | PreparedAddresses, rules: MatchRules) -> Iterable[_Listed]:
    if isinstance(addresses, PreparedAddresses) and addresses.rules is rules:
        return addresses
    plain = (item.listed for item in addresses) if isinstance(addresses, PreparedAddresses) else addresses
    return (_read_listed(listed, rules) for listed in plain)


@dataclass(frozen=True)
class _Scored:
    listed: ListedAddress
    parsed: ParsedAddress
    numbers_match: bool
    shares_number: bool
    score: int
    same_postcode: bool

    def sort_key(self) -> tuple[bool, bool, bool, int]:
        return (self.numbers_match, self.shares_number, self.same_postcode, self.score)

    def candidate(self) -> Candidate:
        return Candidate(
            invited_address_id=self.listed.invited_address_id,
            postcode=self.listed.postcode,
            lines=self.listed.lines,
            word_score=self.score,
            numbers_match=self.numbers_match,
            same_postcode=self.same_postcode,
        )


@dataclass(frozen=True)
class _Entered:
    parsed: ParsedAddress
    number_parts: frozenset[str]
    postcode_key: str


def _prepare(entered: EnteredAddress, rules: MatchRules) -> _Entered:
    parsed = parse_address(entered.lines, rules)
    return _Entered(parsed, frozenset(_number_parts(parsed.numbers)), postcode_key(entered.postcode))


def _shares_word_start(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    starts = {word[:_WORD_START] for word in _significant_words(listed.words, rules)}
    return any(word[:_WORD_START] in starts for word in _significant_words(entered.words, rules))


def _score(
    entered: _Entered,
    item: _Listed,
    rules: MatchRules,
    *,
    worth_suggesting_only: bool = False,
    words_only_if_numbers_match: bool = False,
) -> _Scored | None:
    """Score one listed address. With `worth_suggesting_only`, None for one too unlike to be worth scoring.

    Comparing the words is the slow part. `words_only_if_numbers_match` skips
    it, giving a score of 0, for an address whose numbers differ from those typed.
    """
    numbers_match = same_numbers(entered.parsed.numbers, item.parsed.numbers, rules.number_rule)
    shares_number = not entered.number_parts.isdisjoint(item.number_parts)
    if worth_suggesting_only:
        if entered.parsed.numbers and not (numbers_match or shares_number):
            return None
        if not entered.parsed.numbers and not _shares_word_start(entered.parsed, item.parsed, rules):
            return None
    compare_words = numbers_match or not words_only_if_numbers_match
    return _Scored(
        listed=item.listed,
        parsed=item.parsed,
        numbers_match=numbers_match,
        shares_number=shares_number,
        score=word_score(entered.parsed, item.parsed, rules) if compare_words else 0,
        same_postcode=entered.postcode_key == item.postcode_key,
    )


def _ranked(scored: list[_Scored]) -> list[_Scored]:
    return sorted(scored, key=_Scored.sort_key, reverse=True)


def _decide_with_numbers(
    parsed: ParsedAddress, scored: list[_Scored], rules: MatchRules
) -> tuple[AddressCheckReason, _Scored | None]:
    same_numbers = [item for item in scored if item.numbers_match]
    fits = [item for item in same_numbers if item.score >= rules.word_threshold]
    if len(fits) == 1:
        return AddressCheckReason.NONE, fits[0]
    if fits:
        return AddressCheckReason.SEVERAL_MATCH, None
    if same_numbers:
        return AddressCheckReason.WORDS_DIFFER, None
    if any(_is_subsequence(parsed.numbers, item.parsed.numbers) for item in scored):
        return AddressCheckReason.PART_MISSING, None
    if any(item.shares_number for item in scored):
        return AddressCheckReason.FLAT_DIFFERS, None
    return AddressCheckReason.NO_NUMBER_MATCH, None


def _decide_without_numbers(scored: list[_Scored], rules: MatchRules) -> tuple[AddressCheckReason, _Scored | None]:
    fits = [item for item in scored if item.numbers_match and item.score >= rules.no_number_threshold]
    if len(fits) == 1:
        return AddressCheckReason.NONE, fits[0]
    if fits:
        return AddressCheckReason.SEVERAL_MATCH, None
    if any(not item.numbers_match and item.score >= rules.word_threshold for item in scored):
        return AddressCheckReason.PART_MISSING, None
    return AddressCheckReason.WORDS_DIFFER, None


def check_address(
    entered: EnteredAddress,
    candidates: Sequence[ListedAddress] | PreparedAddresses,
    rules: MatchRules = DEFAULT_RULES,
    *,
    rank_candidates: bool = True,
) -> MatchResult:
    """The verdict: OK or CHECK, and why.

    `candidates` must be the invited addresses whose postcode key is the
    respondent's. None at all means the postcode is not on the list.

    The result lists every candidate, best first, for a person to look at.
    `rank_candidates=False` leaves that list empty and gives the same verdict
    faster, for checking a whole pool: with numbers typed, the words are then
    compared only for addresses with those numbers - the only ones the verdict
    reads a word score from.
    """
    prepared = _prepare(entered, rules)
    parsed = prepared.parsed
    if parsed.is_empty:
        return MatchResult(AddressCheckCalc.CHECK, AddressCheckReason.NO_ADDRESS, None, ())
    if not candidates:
        return MatchResult(AddressCheckCalc.CHECK, AddressCheckReason.POSTCODE_NOT_ON_LIST, None, ())

    skip_words = bool(parsed.numbers) and not rank_candidates
    to_score = _read_all(candidates, rules)
    if skip_words and rules.number_rule is NumberRule.EXACT and isinstance(to_score, PreparedAddresses):
        # When any address has the numbers typed, the verdict reads only those addresses.
        to_score = to_score.with_exactly(parsed.numbers) or to_score
    all_scored = (_score(prepared, item, rules, words_only_if_numbers_match=skip_words) for item in to_score)
    scored = [item for item in all_scored if item is not None]
    if parsed.numbers:
        reason, match = _decide_with_numbers(parsed, scored, rules)
    else:
        reason, match = _decide_without_numbers(scored, rules)
    ranked = tuple(item.candidate() for item in _ranked(scored)) if rank_candidates else ()
    if match is None:
        return MatchResult(AddressCheckCalc.CHECK, reason, None, ranked)
    return MatchResult(AddressCheckCalc.OK, AddressCheckReason.NONE, match.listed.invited_address_id, ranked)


def suggest_addresses(
    entered: EnteredAddress,
    addresses: Iterable[ListedAddress] | PreparedAddresses,
    rules: MatchRules = DEFAULT_RULES,
    limit: int = 10,
) -> list[Candidate]:
    """The listed addresses most like the one typed, best first, from any set of addresses.

    For a person reviewing a CHECK, when the postcode typed may be wrong. With
    numbers typed, only addresses sharing one of them are offered; with none,
    only addresses whose words are roughly alike and where some word starts
    the same way.
    """
    prepared = _prepare(entered, rules)
    if prepared.parsed.is_empty:
        return []
    has_numbers = bool(prepared.parsed.numbers)
    scored: list[_Scored] = []
    for listed in _read_all(addresses, rules):
        item = _score(prepared, listed, rules, worth_suggesting_only=True)
        if item is None or (not has_numbers and item.score < rules.word_threshold):
            continue
        scored.append(item)
    return [item.candidate() for item in _ranked(scored)[:limit]]
