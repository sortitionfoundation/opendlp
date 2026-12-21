"""ABOUTME: Reads an address into numbers, words and flat labels, ready to be compared
ABOUTME: Holds the word lists, the thresholds and the types the rest of the matcher works on
"""

import re
import unicodedata
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, takewhile
from types import MappingProxyType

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
FLAT_WORDS = frozenset({"FLAT", "UNIT", "APARTMENT", "APT"})
# Words that a letter can follow to say which home it is: "FLAT E", "ROOM E", "BLOCK E".
_LETTER_FOLLOWS = FLAT_WORDS | {"ROOM", "STUDIO", "SUITE", "BLOCK"}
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
    "UPSTAIRS",
    "DOWNSTAIRS",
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
HOME_WORDS = FLAT_WORDS | {"FLATS", "UNITS", "APARTMENTS", "ROOM", "STUDIO", "SUITE", "MAISONETTE"}
_FLAT_LINE_WORDS = (
    FLAT_WORDS | _FLAT_POSITIONS | _ALWAYS_A_FLAT.keys() | {"FLATS", "UNITS", "APARTMENTS", "FLOOR", "AND", "TO"}
)

_MAX_POSTCODE_KEY = 10
_JOINERS = "/-"
_SEPARATORS = re.compile(r"[^\w/\-]+", re.UNICODE)
_JOINER_SPLIT = re.compile(r"[/\-]")
_LEADING_ZEROS = re.compile(r"(?<![\w.])0+(?=[1-9])", re.ASCII)
_DIGITS_AND_LETTER = re.compile(r"^(\d+)[^\W\d_]?$", re.UNICODE)


@dataclass(frozen=True)
class MatchRules:
    """The thresholds and word lists, which can be changed without touching the rules that read them.

    `word_threshold` is the word score needed when a number was typed, and
    `no_number_threshold` when none was.
    """

    word_threshold: int = 80
    no_number_threshold: int = 95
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
class NumberInPlace:
    """A number, the word straight after it (empty if there is none), and whether it is labelled as a flat."""

    number: str
    next_word: str
    is_flat: bool


@dataclass(frozen=True)
class ParsedAddress:
    """An address split into number tokens (anything with a digit) and word tokens, in order.

    `flat_ids` is the letters and floors that say which flat it is, and
    `has_bare_flat` is for a line that is only "FLAT", when nothing says which.
    `line_words` and `line_numbers` are the words and numbers again, line by line.
    """

    numbers: tuple[str, ...]
    words: tuple[str, ...]
    flat_ids: frozenset[str] = field(default=frozenset(), compare=False)
    line_words: tuple[tuple[str, ...], ...] = field(default=(), compare=False)
    line_numbers: tuple[tuple[str, ...], ...] = field(default=(), compare=False)
    places: tuple[NumberInPlace, ...] = field(default=(), compare=False)
    has_bare_flat: bool = field(default=False, compare=False)

    @property
    def is_empty(self) -> bool:
        return not self.numbers and not self.words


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
    if token.isalpha():
        return False
    return token.isdigit() or any(char.isdigit() for char in token)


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
    return index > 0 and len(token) == 1 and token.isalpha() and tokens[index - 1] in _LETTER_FOLLOWS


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
        if word in FLAT_WORDS:
            found.update(_positions_after(tokens, index))
        if word in FLAT_WORDS or word == "FLOOR":
            found.update(_positions_before(tokens, index))
    return frozenset(found)


def _read_tokens(lines: Iterable[str]) -> list[str]:
    return _expand_floors(_glue_lone_letters(_tokens(lines)))


def _words(tokens: Sequence[str], rules: MatchRules) -> tuple[str, ...]:
    """The word tokens, abbreviations expanded - but not the E of "FLAT E"."""
    return tuple(
        token if _is_flat_letter(tokens, index) else rules.abbreviations.get(token, token)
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
    has_label = any(token in _FLAT_LINE_WORDS and token.rstrip("S") in FLAT_WORDS for token in tokens)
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


def _tidied(lines: Iterable[str]) -> list[str]:
    """The lines with "02" as "2", split at commas, and less any that an export repeats."""
    return _without_repeats(_parts(_LEADING_ZEROS.sub("", str(line)) for line in lines))


def _places(tokens: Sequence[str], rules: MatchRules) -> tuple[NumberInPlace, ...]:
    places = []
    for index, token in enumerate(tokens):
        if not _has_digit(token):
            continue
        before = [word for word in tokens[max(0, index - 2) : index] if word not in {"NO", "NUMBER"}][-1:]
        after = [word for word in tokens[index + 1 : index + 3] if word != "THE"][:1]
        word = after[0] if after and not _has_digit(after[0]) and after[0] not in HOME_WORDS else ""
        is_flat = bool(before) and before[0] in HOME_WORDS
        places.append(NumberInPlace(token, rules.abbreviations.get(word, word), is_flat))
    return tuple(places)


def without_postcode(lines: Iterable[str], key: str) -> list[str]:
    """The lines less the postcode written in them as well, which would look like a house number.

    One that is only digits, as in "NSW 2480", goes only from the end of a line
    after the first: anywhere else it could be a house number.
    """
    lines = [str(line) for line in lines]
    if not _has_digit(key) or len(key) > _MAX_POSTCODE_KEY:
        return lines
    pattern = r"\b" + r"\s*".join(map(re.escape, key)) + r"\b"
    if any(char.isalpha() for char in key):
        return [re.sub(pattern, " ", line, flags=re.IGNORECASE) for line in lines]
    return [*lines[:1], *(re.sub(pattern + r"\s*$", "", line) for line in lines[1:])]


def parse_address(lines: Iterable[str], rules: MatchRules = DEFAULT_RULES) -> ParsedAddress:
    lines = _tidied(lines)
    line_tokens = [_read_tokens([line]) for line in lines]
    tokens = list(chain.from_iterable(line_tokens))[:MAX_TOKENS]
    flat_ids = _flat_ids(tokens)
    return ParsedAddress(
        numbers=tuple(token for token in tokens if _has_digit(token)),
        words=_words(tokens, rules),
        flat_ids=flat_ids,
        line_words=tuple(_words(line, rules) for line in line_tokens),
        line_numbers=tuple(tuple(token for token in line if _has_digit(token)) for line in line_tokens),
        places=_places(tokens, rules),
        has_bare_flat=not flat_ids and any(len(line) == 1 and line[0] in FLAT_WORDS for line in line_tokens),
    )


def number_parts(numbers: Sequence[str]) -> set[str]:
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
