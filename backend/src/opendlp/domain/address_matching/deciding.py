"""ABOUTME: Gives the verdict on a typed address, OK or CHECK, and ranks the listed addresses like it
ABOUTME: Scores each listed address with the rules, then decides from the scores
"""

import uuid
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckReason, postcode_key
from opendlp.domain.address_matching.reading import (
    DEFAULT_RULES,
    EnteredAddress,
    ListedAddress,
    MatchRules,
    ParsedAddress,
    number_parts,
    parse_address,
    without_postcode,
)
from opendlp.domain.address_matching.rules import (
    has_the_street_line,
    nothing_conflicts,
    numbers_agree,
    shares_word_start,
    typed_word_starts,
    without_unknown_ending,
    word_score,
    word_starts,
)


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

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[_Listed]:
        return iter(self._items)


def _read_listed(listed: ListedAddress, rules: MatchRules) -> _Listed:
    key = postcode_key(listed.postcode)
    parsed = parse_address(without_postcode(listed.lines, key), rules)
    return _Listed(listed, parsed, frozenset(number_parts(parsed.numbers)), key)


@dataclass(frozen=True)
class SearchKeys:
    """What an address is looked up by when its postcode cannot be: the pieces of its numbers, and how its words start.

    `suggest_addresses` only offers a listed address that shares a number
    piece with the one typed or, when no number was typed, a word start. So a
    store that keeps a listed address's keys can find the few worth offering
    without reading the whole list.
    """

    number_parts: frozenset[str]
    word_starts: frozenset[str]


def listed_search_keys(postcode: str, lines: Iterable[str], rules: MatchRules = DEFAULT_RULES) -> SearchKeys:
    """The keys to store for a listed address. Every word's start, as which words matter depends on what is typed."""
    parsed = parse_address(without_postcode(tuple(lines), postcode_key(postcode)), rules)
    return SearchKeys(frozenset(number_parts(parsed.numbers)), frozenset(word_starts(parsed.words)))


def entered_search_keys(entered: EnteredAddress, rules: MatchRules = DEFAULT_RULES) -> SearchKeys:
    """The keys to look a typed address up by: its number pieces and, to use when it has none, its word starts."""
    prepared = _prepare(entered, rules)
    return SearchKeys(prepared.number_parts, frozenset(typed_word_starts(prepared.parsed, rules)))


def _read_all(addresses: Iterable[ListedAddress] | PreparedAddresses, rules: MatchRules) -> Iterable[_Listed]:
    if isinstance(addresses, PreparedAddresses) and addresses.rules == rules:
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
    key = postcode_key(entered.postcode)
    parsed = parse_address(without_postcode(entered.lines, key), rules)
    return _Entered(parsed, frozenset(number_parts(parsed.numbers)), key)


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
    numbers_match = numbers_agree(entered.parsed, item.parsed)
    shares_number = not entered.number_parts.isdisjoint(item.number_parts)
    if worth_suggesting_only:
        if entered.parsed.numbers and not (numbers_match or shares_number):
            return None
        if not entered.parsed.numbers and not shares_word_start(entered.parsed, item.parsed, rules):
            return None
    compare_words = numbers_match or not words_only_if_numbers_match
    typed = entered.parsed
    if compare_words:
        typed = without_unknown_ending(typed, item.parsed)
    return _Scored(
        listed=item.listed,
        parsed=item.parsed,
        numbers_match=numbers_match,
        shares_number=shares_number,
        score=word_score(typed, item.parsed, rules) if compare_words else 0,
        same_postcode=entered.postcode_key == item.postcode_key,
    )


def _ranked(scored: list[_Scored]) -> list[_Scored]:
    return sorted(scored, key=_Scored.sort_key, reverse=True)


def _is_same_address(parsed: ParsedAddress, item: _Scored, rules: MatchRules) -> bool:
    if has_the_street_line(parsed, item.parsed, rules):
        return True
    return item.numbers_match and item.score >= rules.word_threshold and nothing_conflicts(parsed, item.parsed, rules)


def _decide_with_numbers(
    parsed: ParsedAddress, scored: list[_Scored], rules: MatchRules
) -> tuple[AddressCheckReason, _Scored | None]:
    same_numbers = [item for item in scored if item.numbers_match]
    fits = [item for item in scored if _is_same_address(parsed, item, rules)]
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


def _decide_without_numbers(
    parsed: ParsedAddress, scored: list[_Scored], rules: MatchRules
) -> tuple[AddressCheckReason, _Scored | None]:
    fits = [
        item
        for item in scored
        if item.numbers_match
        and item.score >= rules.no_number_threshold
        and nothing_conflicts(parsed, item.parsed, rules)
    ]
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
    all_scored = (_score(prepared, item, rules, words_only_if_numbers_match=skip_words) for item in to_score)
    scored = [item for item in all_scored if item is not None]
    if parsed.numbers:
        reason, match = _decide_with_numbers(parsed, scored, rules)
    else:
        reason, match = _decide_without_numbers(parsed, scored, rules)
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
