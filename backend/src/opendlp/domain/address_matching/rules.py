"""ABOUTME: The questions asked of one typed address and one listed address
ABOUTME: How alike the words are, whether the numbers agree, and whether anything conflicts

In four parts. The first two measure: how alike the words are, and whether the
numbers are the same. The third holds the ways of writing an address that are
accepted as the same address. The fourth is the guards: `GUARDS` lists what a
word score cannot tell, and any one of them failing stops an OK.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import chain, pairwise

from opendlp.domain.address_matching.reading import (
    COMPASS_WORDS,
    DEFAULT_RULES,
    FLAT_WORDS,
    HOME_WORDS,
    STREET_TYPES,
    MatchRules,
    NumberInPlace,
    ParsedAddress,
)

# Two words less alike than this are different words.
_ROUGHLY_ALIKE = 0.6

_WORD_START = 3

# Words that label a number and say nothing about the street it is on.
_NUMBER_LABELS = HOME_WORDS | {"NO", "NUMBER"}


# How alike the words are


def _significant_words(words: Sequence[str], rules: MatchRules) -> list[str]:
    significant = [word for word in words if word not in rules.low_weight_words]
    return significant or list(words)


def _words_to_compare(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> tuple[list[str], list[str]]:
    """The words typed that matter, and the listed words to look for them in.

    For "4 CRESCENT ROAD" every word is a low weight one, so all the listed
    words are needed: the others would only be the town.
    """
    if rules.low_weight_words.issuperset(entered.words):
        return list(entered.words), list(listed.words)
    return _significant_words(entered.words, rules), _significant_words(listed.words, rules)


@lru_cache(maxsize=65536)
def _similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _targets(words: Sequence[str]) -> set[str]:
    """The words, and each pair of neighbours run together."""
    return set(words) | {a + b for a, b in pairwise(words)}


def _best_likeness(word: str, targets: Iterable[str]) -> float:
    return max((_similarity(word, target) for target in targets), default=0.0)


def word_score(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules = DEFAULT_RULES) -> int:
    """How much of what was typed is found in the listed address, 0 to 100.

    Each typed word is scored against its best match among the listed words,
    and against each pair of neighbouring listed words run together, so that
    "Meadowview" finds "MEADOW VIEW". Words the respondent left out cost
    nothing. With no words typed there is nothing to disagree with: 100.
    """
    entered_words, listed_words = _words_to_compare(entered, listed, rules)
    if not entered_words:
        return 100
    if not listed_words:
        return 0
    targets = _targets(listed_words)
    total = sum(_best_likeness(word, targets) for word in entered_words)
    return round(100 * total / len(entered_words))


def word_starts(words: Iterable[str]) -> set[str]:
    return {word[:_WORD_START] for word in words}


def typed_word_starts(entered: ParsedAddress, rules: MatchRules) -> set[str]:
    """The starts of the words typed that matter: one of them must start a listed word."""
    return word_starts(_significant_words(entered.words, rules))


def shares_word_start(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    entered_words, listed_words = _words_to_compare(entered, listed, rules)
    return not word_starts(entered_words).isdisjoint(word_starts(listed_words))


# Whether the numbers are the same


def numbers_agree(entered: ParsedAddress, listed: ParsedAddress) -> bool:
    return entered.numbers == listed.numbers or _same_two_numbers(entered.places, listed.places)


def _same_two_numbers(entered: Sequence[NumberInPlace], listed: Sequence[NumberInPlace]) -> bool:
    """Whether the same two numbers, in the other order, are shown to be the same flat and house."""
    given = {place.number: place for place in listed}
    if not (len(entered) == len(listed) == len(given) == 2) or {place.number for place in entered} != given.keys():
        return False
    settled = False
    for typed in entered:
        place = given[typed.number]
        if typed.is_flat and place.is_flat:
            settled = True
        elif typed.next_word and place.next_word:
            if _similarity(typed.next_word, place.next_word) < _ROUGHLY_ALIKE:
                return False
            settled = True
    return settled


# Ways of writing an address that are accepted


def without_unknown_ending(entered: ParsedAddress, listed: ParsedAddress) -> ParsedAddress:
    """What was typed, less any closing lines that name no street or flat and match nothing listed.

    The first line always stays.
    """
    if tuple(chain.from_iterable(entered.line_words)) != entered.words:
        return entered
    targets = _targets(listed.words)
    kept = list(entered.line_words)
    while len(kept) > 1 and _is_unknown_line(kept[-1], targets):
        kept.pop()
    words = tuple(chain.from_iterable(kept))
    if targets.isdisjoint(words):
        return entered
    return replace(entered, words=words, line_words=tuple(kept), line_numbers=entered.line_numbers[: len(kept)])


def _is_unknown_line(line: Sequence[str], targets: set[str]) -> bool:
    if not (STREET_TYPES | FLAT_WORDS).isdisjoint(line):
        return False
    return all(_best_likeness(word, targets) < _ROUGHLY_ALIKE for word in line)


def has_the_street_line(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """Whether some typed line is the listed first line: the same house on the same street.

    Not for an address with a flat or room, whose first line may not name the
    street. The other typed lines may hold anything but another number: a
    house name, a district, or the address again.
    """
    if not (listed.line_numbers and listed.line_numbers[0] and listed.line_words[0]):
        return False
    number = listed.line_numbers[0]
    if number not in entered.line_numbers or not set(number).issuperset(entered.numbers):
        return False
    if entered.flat_ids or listed.flat_ids or not HOME_WORDS.isdisjoint((*entered.words, *listed.words)):
        return False
    return any(
        numbers == number and _same_words(words, listed.line_words[0], rules)
        for numbers, words in zip(entered.line_numbers, entered.line_words, strict=True)
    )


def _same_words(typed: tuple[str, ...], given: tuple[str, ...], rules: MatchRules) -> bool:
    """Whether each line has all the words of the other, roughly, and the same street type and compass words."""
    if any(kind.intersection(typed) != kind.intersection(given) for kind in (STREET_TYPES, COMPASS_WORDS)):
        return False
    one, other = ParsedAddress((), typed), ParsedAddress((), given)
    return bool(typed) and all(
        word_score(a, b, rules) >= rules.word_threshold and _every_word_is_listed(a, b, rules)
        for a, b in ((one, other), (other, one))
    )


# The guards: what must not conflict


def _same_flat(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """The letters and floors that say which flat it is are the same: "FLAT E" is not "FLAT A"."""
    return entered.flat_ids == listed.flat_ids


def _street_types_agree(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """No conflict of street type or of compass word. One that either address leaves out is not a conflict."""
    for kind in (STREET_TYPES, COMPASS_WORDS):
        typed, given = kind.intersection(entered.words), kind.intersection(listed.words)
        if typed and given and not typed <= given:
            return False
    return True


def _flat_labels_agree(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """Whether no number is a flat in one address and a house, or another flat, in the other."""
    if entered.has_bare_flat != listed.has_bare_flat:
        return False
    typed, given = ({place.number for place in parsed.places if place.is_flat} for parsed in (entered, listed))
    if typed and given and typed != given:
        return False
    return not any(_is_a_house_not_the_flat(place, listed.places) for place in entered.places)


def _is_a_house_not_the_flat(typed: NumberInPlace, listed: Iterable[NumberInPlace]) -> bool:
    """ "3 OAK ROAD" against "FLAT 3, ELM HOUSE, OAK ROAD": the number has no label and goes with another word."""
    if typed.is_flat or not typed.next_word:
        return False
    same_number = [place for place in listed if place.number == typed.number]
    return bool(same_number) and all(
        place.is_flat and place.next_word and _similarity(typed.next_word, place.next_word) < _ROUGHLY_ALIKE
        for place in same_number
    )


def _names_the_house(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """With no number typed, whether every word of the listed first line was typed, alone or run together."""
    if entered.numbers or not listed.line_words:
        return True
    targets = _targets(entered.words)
    name = _significant_words(listed.line_words[0], rules)
    joined = ["", *(a + b for a, b in pairwise(name)), ""]
    return all(
        _best_likeness(word, targets) >= _ROUGHLY_ALIKE
        or _best_likeness(joined[index], targets) >= _ROUGHLY_ALIKE
        or _best_likeness(joined[index + 1], targets) >= _ROUGHLY_ALIKE
        for index, word in enumerate(name)
    )


def _every_word_is_listed(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """Whether each word typed that matters is roughly like some listed word: "ELMS" is not in "OAK COTTAGE"."""
    entered_words, listed_words = _words_to_compare(entered, listed, rules)
    targets = _targets(listed_words)
    return not targets or all(_best_likeness(word, targets) >= _ROUGHLY_ALIKE for word in entered_words)


def _number_lines_are_listed(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """Whether each typed line with a number has, taken alone, words like the listed address.

    "5 WEST STREET, LITTLETON" is not "5 HIGH STREET, LITTLETON": the town on
    another line cannot make up for a street that is different.
    """
    for numbers, words in zip(entered.line_numbers, entered.line_words, strict=False):
        street = tuple(word for word in words if word not in _NUMBER_LABELS)
        if numbers and street and word_score(ParsedAddress((), street), listed, rules) < rules.word_threshold:
            return False
    return True


Guard = Callable[[ParsedAddress, ParsedAddress, MatchRules], bool]

GUARDS: tuple[Guard, ...] = (
    _same_flat,
    _street_types_agree,
    _flat_labels_agree,
    _names_the_house,
    _every_word_is_listed,
    _number_lines_are_listed,
)


def nothing_conflicts(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """What a word score cannot tell: another flat, street type or house name, or one word that is wholly different."""
    entered = without_unknown_ending(entered, listed)
    return all(guard(entered, listed, rules) for guard in GUARDS)
