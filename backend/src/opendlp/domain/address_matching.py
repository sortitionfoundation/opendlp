"""ABOUTME: The address matcher - compares a typed address with the addresses invitations were sent to
ABOUTME: Pure functions over plain data: no database, no Flask, and no input makes them raise

The verdict comes from `check_address`, which is only ever given the invited
addresses at the respondent's own postcode: a different postcode is never
matched automatically. `suggest_addresses` ranks addresses from any set, for a
person reviewing a CHECK, and never produces a verdict.

The rule that carries the weight is that the number tokens ("42B", "2/1") must
be the same, in the same order. Text similarity cannot tell 42 from 42B or 15
from 51, and the people the check exists to catch are often next door. Once the
numbers agree the words need only be roughly alike, but flat letters, floors and
street types must not conflict. The matcher says OK only
when it is sure and CHECK otherwise; it never says BAD.
"""

import re
import unicodedata
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from enum import Enum
from itertools import chain, pairwise, takewhile
from types import MappingProxyType

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckReason, postcode_key

# An address longer than this is not an address. The limits keep the cost of
# scoring bounded whatever is typed into the form.
MAX_ADDRESS_CHARS = 500
MAX_TOKENS = 60

DEFAULT_ABBREVIATIONS: Mapping[str, str] = MappingProxyType({
    "ST": "STREET",
    "STR": "STREET",
    "SAINT": "STREET",  # so that it agrees with "ST", whichever of the two that means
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

STREET_TYPES: frozenset[str] = frozenset({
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
})
COMPASS_WORDS: frozenset[str] = frozenset({"NORTH", "SOUTH", "EAST", "WEST"})

# Read before abbreviations are expanded, so both forms are here.
_FLAT_WORDS = frozenset({"FLAT", "UNIT", "APARTMENT", "APT"})
# Words that say which flat it is when they stand next to FLAT or FLOOR.
_FLAT_POSITIONS = frozenset({
    "BASEMENT",
    "GROUND",
    "FIRST",
    "SECOND",
    "THIRD",
    "FOURTH",
    "FIFTH",
    "TOP",
    "UPPER",
    "LOWER",
    "FRONT",
    "REAR",
    "BACK",
    "LEFT",
    "RIGHT",
    "MIDDLE",
    "ATTIC",
    "GARDEN",
})
# Words that say which home it is wherever they stand.
_ALWAYS_A_FLAT = MappingProxyType({
    "BASEMENT": "BASEMENT",
    "ANNEXE": "ANNEXE",
    "ANNEX": "ANNEXE",
    "ATTIC": "ATTIC",
    "PENTHOUSE": "PENTHOUSE",
})
_FLOOR_ABBREVIATIONS = MappingProxyType({"GFF": "GROUND", "FFF": "FIRST", "SFF": "SECOND", "TFF": "TOP"})

# Words for part of a building that can have an address of its own.
_HOME_WORDS = _FLAT_WORDS | {"FLATS", "UNITS", "APARTMENTS", "ROOM", "STUDIO", "SUITE", "MAISONETTE"}
# A number after one of these says where the home is, so it cannot be left out.
_NUMBER_NEEDED_AFTER = _HOME_WORDS | {"BLOCK", "FLOOR", "LEVEL", "PHASE", "PLOT", "TOWER", "WING", "OF", "NO", "NUMBER"}
_FLAT_LINE_WORDS = (
    _FLAT_WORDS | _FLAT_POSITIONS | _ALWAYS_A_FLAT.keys() | {"FLATS", "UNITS", "APARTMENTS", "FLOOR", "AND", "TO"}
)

# Two words less alike than this are different words.
_ROUGHLY_ALIKE = 0.6

_JOINERS = "/-"
_WORD_START = 3
_SEPARATORS = re.compile(r"[^\w/\-]+", re.UNICODE)
_JOINER_SPLIT = re.compile(r"[/\-]")
_LEADING_ZEROS = re.compile(r"(?<![\w.])0+(?=[1-9])", re.ASCII)
_ROOM_LABEL = re.compile(r"\bROOM(?= +(?:\d|[A-Z]\b))", re.ASCII)
_NAME_THEN_NUMBER = re.compile(r"^(?P<name>.*\b(?P<last>[A-Z.']{2,})) +\d+[A-Z]?(?:-\d+[A-Z]?)?$", re.ASCII)
_NUMBER_AND_LETTER = re.compile(r"^\d+[A-Z]$", re.ASCII)
_RANGE_THEN_STREET = re.compile(r"^\d+[A-Z]?-\d+[A-Z]? +(?P<street>.+)$", re.ASCII)
_DIGITS_AND_LETTER = re.compile(r"^(\d+)[^\W\d_]?$", re.UNICODE)


class NumberRule(Enum):
    """When two addresses have "the same numbers". EXACT is the rule in use; the others are for measuring.

    LABELLED_FLAT lets the flat come before or after the house number, when
    both addresses say which number is the flat: "12 ELM ROAD, FLAT 2" is
    "FLAT 2, 12 ELM ROAD" but not "FLAT 12, 2 ELM ROAD". Otherwise it is EXACT.

    NEXT_WORD lets two numbers come in either order when something says which
    is which: the same word follows one of them in both addresses ("12 ELM"),
    or both label it as the flat.
    """

    EXACT = "exact"
    ANY_ORDER = "any_order"
    SPLIT_ANY_ORDER = "split_any_order"
    LABELLED_FLAT = "labelled_flat"
    NEXT_WORD = "next_word"


class FlatRule(Enum):
    """What to do with flat letters and floors ("Flat E", "First Floor Flat"). MUST_BE_THE_SAME is the rule in use."""

    IGNORE = "ignore"
    MUST_NOT_CONFLICT = "must_not_conflict"
    MUST_BE_THE_SAME = "must_be_the_same"


@dataclass(frozen=True)
class MatchRules:
    """Every threshold, word list and optional rule.

    `least_like_word` is how like a listed word every typed word must be, from
    0 (no rule) to 1. `house_name_needed` asks for the listed first line when
    no number is typed. `ignore_unknown_ending` leaves out closing lines, such
    as a county, that match nothing listed.

    The rest are for addresses written out by an export, or typed loosely:

    - `drop_repeated_parts`: "FLAT 6, FLAT 1-7, ELM COURT, ELM COURT" is "FLAT 6, ELM COURT"
    - `ignore_leading_zeros`: "02" is "2", but "0/1" stays as it is
    - `room_is_flat`: "ROOM 8" is "FLAT 8", unless the address has both
    - `building_numbers_optional`: the 2-4 of "FLAT 1, ELM COURT 2-4, OAK ROAD"
      and the 13B-13C of "13C, 13B-13C OAK ROAD" may be left out
    - `first_line_is_enough`: with no flat or room in either address, the words
      after a first line that agrees are not compared
    - `flat_labels_must_agree`: "3 OAK ROAD" is not "FLAT 3, ELM HOUSE, OAK ROAD",
      and "12 OAK ROAD" is not "FLAT, 12 OAK ROAD"
    """

    word_threshold: int = 80
    no_number_threshold: int = 95
    number_rule: NumberRule = NumberRule.EXACT
    abbreviations: Mapping[str, str] = DEFAULT_ABBREVIATIONS
    low_weight_words: frozenset[str] = DEFAULT_LOW_WEIGHT_WORDS
    flat_rule: FlatRule = FlatRule.MUST_BE_THE_SAME
    house_name_needed: bool = True
    ignore_unknown_ending: bool = True
    least_like_word: float = _ROUGHLY_ALIKE
    street_types_must_agree: bool = True
    drop_repeated_parts: bool = False
    ignore_leading_zeros: bool = False
    room_is_flat: bool = False
    building_numbers_optional: bool = False
    first_line_is_enough: bool = False
    flat_labels_must_agree: bool = False


DEFAULT_RULES = MatchRules()
DEFAULT_OPTION = 4

# Sets of rules to choose between. 0 to 4 go from loosest to strictest, each
# adding to the one before. 5 accepts more ways of writing the same address than
# 4, and tells a flat from a house better. DEFAULT_OPTION is the one in use.
_OPTION_3 = replace(DEFAULT_RULES, street_types_must_agree=False)
_OPTION_2 = replace(_OPTION_3, flat_rule=FlatRule.MUST_NOT_CONFLICT)
_OPTION_1 = replace(_OPTION_2, least_like_word=0.0)
_OPTION_0 = replace(
    _OPTION_1,
    abbreviations=MappingProxyType({word: full for word, full in DEFAULT_ABBREVIATIONS.items() if word != "SAINT"}),
    flat_rule=FlatRule.IGNORE,
    house_name_needed=False,
    ignore_unknown_ending=False,
)
MATCH_OPTIONS: Mapping[int, MatchRules] = MappingProxyType({
    0: _OPTION_0,
    1: _OPTION_1,
    2: _OPTION_2,
    3: _OPTION_3,
    4: DEFAULT_RULES,
    5: replace(
        DEFAULT_RULES,
        number_rule=NumberRule.NEXT_WORD,
        drop_repeated_parts=True,
        ignore_leading_zeros=True,
        room_is_flat=True,
        building_numbers_optional=True,
        first_line_is_enough=True,
        flat_labels_must_agree=True,
    ),
})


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
class NumberInPlace:
    """A number, the word straight after it (empty if there is none), and whether it is labelled as a flat."""

    number: str
    next_word: str
    is_flat: bool


@dataclass(frozen=True)
class ParsedAddress:
    """An address split into number tokens (anything with a digit) and word tokens, in order.

    `flat_number` is the number straight after FLAT, UNIT or APARTMENT.
    `has_bare_flat` is for a line that is only "FLAT", when nothing says which. `flat_ids`, `line_words`
    (the words again, line by line), `first_line_numbers` and `places` are only
    filled in when a rule reads them.
    """

    numbers: tuple[str, ...]
    words: tuple[str, ...]
    flat_number: str = field(default="", compare=False)
    flat_ids: frozenset[str] = field(default=frozenset(), compare=False)
    line_words: tuple[tuple[str, ...], ...] = field(default=(), compare=False)
    first_line_numbers: tuple[str, ...] = field(default=(), compare=False)
    places: tuple[NumberInPlace, ...] = field(default=(), compare=False)
    has_bare_flat: bool = field(default=False, compare=False)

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


def _expand_floors(tokens: list[str]) -> list[str]:
    expanded: list[str] = []
    for token in tokens:
        floor = _FLOOR_ABBREVIATIONS.get(token)
        expanded.extend([floor, "FLOOR", "FLAT"] if floor else [token])
    return expanded


def _is_flat_letter(tokens: Sequence[str], index: int) -> bool:
    token = tokens[index]
    return index > 0 and len(token) == 1 and token.isalpha() and tokens[index - 1] in _FLAT_WORDS


def _positions_after(tokens: Sequence[str], index: int) -> list[str]:
    """ "FLAT, GROUND FLOOR" gives GROUND; "FLAT, GARDEN ROAD" gives nothing, because that is a street."""
    run = list(takewhile(_FLAT_POSITIONS.__contains__, tokens[index + 1 :]))
    following = tokens[index + 1 + len(run) :][:1]
    return [] if following and following[0] in STREET_TYPES else run


def _positions_before(tokens: Sequence[str], index: int) -> list[str]:
    run = takewhile(lambda word: word in _FLAT_POSITIONS or word == "FLOOR", reversed(tokens[:index]))
    return [word for word in run if word != "FLOOR"]


def _flat_ids(tokens: Sequence[str]) -> frozenset[str]:
    """What says which flat it is: the letter in "FLAT E", the floor in "FIRST FLOOR FLAT"."""
    found = {_ALWAYS_A_FLAT[word] for word in tokens if word in _ALWAYS_A_FLAT}
    for index, word in enumerate(tokens):
        if _is_flat_letter(tokens, index):
            found.add(word)
        if word in _FLAT_WORDS:
            found.update(_positions_after(tokens, index))
        if word in _FLAT_WORDS or word == "FLOOR":
            found.update(_positions_before(tokens, index))
    return frozenset(found)


def _flat_number(tokens: Sequence[str]) -> str:
    """The 2 of "FLAT 2, 12 ELM ROAD", or of "12 ELM ROAD, FLAT NO 2". Empty if no number has the label."""
    for index, token in enumerate(tokens):
        if token in _FLAT_WORDS:
            following = [word for word in tokens[index + 1 : index + 3] if word not in {"NO", "NUMBER"}][:1]
            if following and _has_digit(following[0]):
                return following[0]
    return ""


def _read_tokens(lines: Iterable[str], rules: MatchRules) -> list[str]:
    tokens = _glue_lone_letters(_tokens(lines))
    return tokens if rules.flat_rule is FlatRule.IGNORE else _expand_floors(tokens)


def _words(tokens: Sequence[str], rules: MatchRules) -> tuple[str, ...]:
    """The word tokens, abbreviations expanded - but not the E of "FLAT E", when flats are compared."""
    keep_letters = rules.flat_rule is not FlatRule.IGNORE
    return tuple(
        token if keep_letters and _is_flat_letter(tokens, index) else rules.abbreviations.get(token, token)
        for index, token in enumerate(tokens)
        if not _has_digit(token)
    )


def _parts(lines: Iterable[str]) -> list[str]:
    """The lines in upper case, split at commas as well, so that an address typed on one line reads the same."""
    text = "\n".join(str(line) for line in lines)[:MAX_ADDRESS_CHARS]
    text = unicodedata.normalize("NFKC", text).upper()
    return [part.strip() for part in re.split(r"[,\n]", text) if part.strip()]


def _is_flat_line(tokens: Sequence[str]) -> bool:
    """Whether a line only says which flat: "FLAT 1-7", "GARDEN FLAT", but not "FLAT 18 ELM COURT"."""
    has_label = any(token in _FLAT_LINE_WORDS and token.rstrip("S") in _FLAT_WORDS for token in tokens)
    return has_label and all(token in _FLAT_LINE_WORDS or len(token) == 1 or token[0].isdigit() for token in tokens)


def _without_repeats(parts: list[str]) -> list[str]:
    """Less any flat line after a first line that is one, and any line that starts a later line. The first stays.

    Exports of addresses in shared buildings give the home and then the
    building it is in, which repeats the name and lists all the flats.
    """
    tokens = [_tokens([part]) for part in parts]
    flat_first = bool(tokens) and _is_flat_line(tokens[0])
    kept = [index for index in range(len(parts)) if index == 0 or not (flat_first and _is_flat_line(tokens[index]))]
    return [
        parts[index]
        for position, index in enumerate(kept)
        if index == 0 or not any(tokens[later][: len(tokens[index])] == tokens[index] for later in kept[position + 1 :])
    ]


def _room_as_flat(parts: list[str]) -> list[str]:
    if any(not _FLAT_WORDS.isdisjoint(_tokens([part])) for part in parts):
        return parts
    return [_ROOM_LABEL.sub("FLAT", part) for part in parts]


def _tidied(lines: Iterable[str], rules: MatchRules) -> tuple[str, ...]:
    """The lines as the rules that rewrite an address leave them."""
    lines = tuple(lines)
    if rules.ignore_leading_zeros:
        lines = tuple(_LEADING_ZEROS.sub("", str(line)) for line in lines)
    if not (rules.drop_repeated_parts or rules.room_is_flat or rules.building_numbers_optional):
        return lines
    parts = _parts(lines)
    if rules.room_is_flat:
        parts = _room_as_flat(parts)
    if rules.drop_repeated_parts:
        parts = _without_repeats(parts)
    return tuple(parts)


def _names_a_street(part: str, rules: MatchRules) -> bool:
    return any(rules.abbreviations.get(token, token) in STREET_TYPES for token in _tokens([part]))


def _without_building_number(parts: tuple[str, ...], rules: MatchRules) -> tuple[str, ...]:
    """ "FLAT 1, ELM COURT 2-4, OAK ROAD" less the 2-4.

    Only when a street follows. Otherwise the line may be the street itself,
    in a country that writes the house number after it.
    """
    for index, part in enumerate(parts):
        found = _NAME_THEN_NUMBER.match(part)
        if not found or found["last"] in _NUMBER_NEEDED_AFTER:
            continue
        others = (*parts[:index], *parts[index + 1 :])
        if index and any(_names_a_street(later, rules) for later in parts[index + 1 :]) and _has_digit("".join(others)):
            return (*parts[:index], found["name"], *parts[index + 1 :])
    return parts


def _without_range_before_street(parts: tuple[str, ...]) -> tuple[str, ...]:
    """ "13C, 13B-13C OAK ROAD" as "13C, OAK ROAD"."""
    if len(parts) > 1 and _NUMBER_AND_LETTER.match(parts[0]):
        found = _RANGE_THEN_STREET.match(parts[1])
        if found:
            return (parts[0], found["street"], *parts[2:])
    return parts


def _places(tokens: Sequence[str], rules: MatchRules) -> tuple[NumberInPlace, ...]:
    places = []
    for index, token in enumerate(tokens):
        if not _has_digit(token):
            continue
        before = [word for word in tokens[max(0, index - 2) : index] if word not in {"NO", "NUMBER"}][-1:]
        after = [word for word in tokens[index + 1 : index + 3] if word != "THE"][:1]
        word = after[0] if after and not _has_digit(after[0]) and after[0] not in _HOME_WORDS else ""
        is_flat = bool(before) and before[0] in _HOME_WORDS
        places.append(NumberInPlace(token, rules.abbreviations.get(word, word), is_flat))
    return tuple(places)


def parse_address(lines: Iterable[str], rules: MatchRules = DEFAULT_RULES) -> ParsedAddress:
    return _parse_tidied(_tidied(lines, rules), rules)


def _parse_tidied(lines: tuple[str, ...], rules: MatchRules) -> ParsedAddress:
    tokens = _read_tokens(lines, rules)
    line_tokens: list[list[str]] = []
    if rules.house_name_needed or rules.ignore_unknown_ending or rules.first_line_is_enough:
        line_tokens = [_read_tokens([line], rules) for line in lines if str(line).strip()]
    flat_ids = frozenset() if rules.flat_rule is FlatRule.IGNORE else _flat_ids(tokens)
    needs_places = rules.flat_labels_must_agree or rules.number_rule is NumberRule.NEXT_WORD
    return ParsedAddress(
        numbers=tuple(token for token in tokens if _has_digit(token)),
        words=_words(tokens, rules),
        flat_number=_flat_number(tokens),
        flat_ids=flat_ids,
        line_words=tuple(_words(line, rules) for line in line_tokens),
        first_line_numbers=tuple(token for token in chain.from_iterable(line_tokens[:1]) if _has_digit(token)),
        places=_places(tokens, rules) if needs_places else (),
        has_bare_flat=not flat_ids and any(len(line) == 1 and line[0] in _FLAT_WORDS for line in line_tokens),
    )


def _readings(lines: Iterable[str], rules: MatchRules) -> tuple[ParsedAddress, ...]:
    """A listed address as written, then with each number that may be left out gone."""
    parts = _tidied(lines, rules)
    ways = [parts]
    if rules.building_numbers_optional:
        ways += [_without_building_number(parts, rules), _without_range_before_street(parts)]
    return tuple(_parse_tidied(way, rules) for way in dict.fromkeys(ways))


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


def _without_unknown_ending(entered: ParsedAddress, listed: ParsedAddress) -> ParsedAddress:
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
    return replace(entered, words=words, line_words=tuple(kept))


def _is_unknown_line(line: Sequence[str], targets: set[str]) -> bool:
    if not (STREET_TYPES | _FLAT_WORDS).isdisjoint(line):
        return False
    return all(_best_likeness(word, targets) < _ROUGHLY_ALIKE for word in line)


def _flats_agree(entered: ParsedAddress, listed: ParsedAddress, rule: FlatRule) -> bool:
    typed, given = entered.flat_ids, listed.flat_ids
    if rule is FlatRule.MUST_BE_THE_SAME:
        return typed == given
    return typed <= given or given <= typed


def _street_types_agree(entered: ParsedAddress, listed: ParsedAddress) -> bool:
    """No conflict of street type or of compass word. One that either address leaves out is not a conflict."""
    for kind in (STREET_TYPES, COMPASS_WORDS):
        typed, given = kind.intersection(entered.words), kind.intersection(listed.words)
        if typed and given and not typed <= given:
            return False
    return True


def _has_house_name(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """Whether every word of the listed first line was typed, alone or run together with a neighbour."""
    if not listed.line_words:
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
    entered_words, listed_words = _words_to_compare(entered, listed, rules)
    targets = _targets(listed_words)
    return not targets or all(_best_likeness(word, targets) >= rules.least_like_word for word in entered_words)


def _flat_labels_agree(entered: ParsedAddress, listed: ParsedAddress) -> bool:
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


def _first_lines_agree(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """Whether the first lines are the same house on the same street, in addresses with no flat or room."""
    if not (entered.line_words and listed.line_words and entered.first_line_numbers):
        return False
    if entered.first_line_numbers != listed.first_line_numbers:
        return False
    if entered.flat_ids or listed.flat_ids or not _HOME_WORDS.isdisjoint((*entered.words, *listed.words)):
        return False
    typed, given = (replace(parsed, words=parsed.line_words[0]) for parsed in (entered, listed))
    if not (typed.words and given.words):
        return False
    if any(kind.intersection(typed.words) != kind.intersection(given.words) for kind in (STREET_TYPES, COMPASS_WORDS)):
        return False
    return all(
        word_score(one, other, rules) >= rules.word_threshold and _every_word_is_listed(one, other, rules)
        for one, other in ((typed, given), (given, typed))
    )


def _passes_optional_rules(entered: ParsedAddress, listed: ParsedAddress, rules: MatchRules) -> bool:
    """The rules a word score cannot express, each of which `MatchRules` can turn off."""
    if rules.ignore_unknown_ending:
        entered = _without_unknown_ending(entered, listed)
    if rules.flat_rule is not FlatRule.IGNORE and not _flats_agree(entered, listed, rules.flat_rule):
        return False
    if rules.street_types_must_agree and not _street_types_agree(entered, listed):
        return False
    if rules.flat_labels_must_agree and not _flat_labels_agree(entered, listed):
        return False
    if rules.house_name_needed and not entered.numbers and not _has_house_name(entered, listed, rules):
        return False
    return not rules.least_like_word or _every_word_is_listed(entered, listed, rules)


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
    """For the rules that need only the numbers. The others also need to know which number is which."""
    if rule is NumberRule.EXACT:
        return tuple(a) == tuple(b)
    if rule is NumberRule.ANY_ORDER:
        return sorted(a) == sorted(b)
    return sorted(part for token in a for part in _JOINER_SPLIT.split(token) if part) == sorted(
        part for token in b for part in _JOINER_SPLIT.split(token) if part
    )


def _numbers_match(entered: ParsedAddress, listed: ParsedAddress, rule: NumberRule) -> bool:
    if rule is NumberRule.NEXT_WORD:
        return entered.numbers == listed.numbers or _same_two_numbers(entered.places, listed.places)
    if rule is not NumberRule.LABELLED_FLAT:
        return same_numbers(entered.numbers, listed.numbers, rule)
    if not (entered.flat_number and listed.flat_number):
        return entered.numbers == listed.numbers
    return entered.flat_number == listed.flat_number and _other_numbers(entered) == _other_numbers(listed)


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


def _other_numbers(parsed: ParsedAddress) -> list[str]:
    others = list(parsed.numbers)
    if parsed.flat_number in others:
        others.remove(parsed.flat_number)
    return others


def _is_subsequence(short: Sequence[str], long: Sequence[str]) -> bool:
    remaining = iter(long)
    return all(token in remaining for token in short)


@dataclass(frozen=True)
class _Listed:
    """A listed address. `readings` starts with `parsed`, and holds the other ways it may be written."""

    listed: ListedAddress
    parsed: ParsedAddress
    number_parts: frozenset[str]
    postcode_key: str
    readings: tuple[ParsedAddress, ...]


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
    readings = _readings(listed.lines, rules)
    parsed = readings[0]
    return _Listed(listed, parsed, frozenset(_number_parts(parsed.numbers)), postcode_key(listed.postcode), readings)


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
    entered_words, listed_words = _words_to_compare(entered, listed, rules)
    starts = {word[:_WORD_START] for word in listed_words}
    return any(word[:_WORD_START] in starts for word in entered_words)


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
    matching = (reading for reading in item.readings if _numbers_match(entered.parsed, reading, rules.number_rule))
    same_numbers = next(matching, None)
    numbers_match = same_numbers is not None
    listed = same_numbers or item.parsed
    shares_number = not entered.number_parts.isdisjoint(item.number_parts)
    if worth_suggesting_only:
        if entered.parsed.numbers and not (numbers_match or shares_number):
            return None
        if not entered.parsed.numbers and not _shares_word_start(entered.parsed, item.parsed, rules):
            return None
    compare_words = numbers_match or not words_only_if_numbers_match
    typed = entered.parsed
    if compare_words and rules.ignore_unknown_ending:
        typed = _without_unknown_ending(typed, listed)
    return _Scored(
        listed=item.listed,
        parsed=listed,
        numbers_match=numbers_match,
        shares_number=shares_number,
        score=word_score(typed, listed, rules) if compare_words else 0,
        same_postcode=entered.postcode_key == item.postcode_key,
    )


def _ranked(scored: list[_Scored]) -> list[_Scored]:
    return sorted(scored, key=_Scored.sort_key, reverse=True)


def _is_same_address(parsed: ParsedAddress, item: _Scored, rules: MatchRules) -> bool:
    """Whether the words agree too, once the numbers do."""
    if rules.first_line_is_enough and _first_lines_agree(parsed, item.parsed, rules):
        return True
    return item.score >= rules.word_threshold and _passes_optional_rules(parsed, item.parsed, rules)


def _decide_with_numbers(
    parsed: ParsedAddress, scored: list[_Scored], rules: MatchRules
) -> tuple[AddressCheckReason, _Scored | None]:
    same_numbers = [item for item in scored if item.numbers_match]
    fits = [item for item in same_numbers if _is_same_address(parsed, item, rules)]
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
        and _passes_optional_rules(parsed, item.parsed, rules)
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
    if skip_words and rules.number_rule is NumberRule.EXACT and isinstance(to_score, PreparedAddresses):
        # When any address has the numbers typed, the verdict reads only those addresses.
        to_score = to_score.with_exactly(parsed.numbers) or to_score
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
