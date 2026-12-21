"""ABOUTME: Unit tests for the address matcher - a table of cases per rule
ABOUTME: Every address here is made up"""

import uuid

import pytest

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckReason
from opendlp.domain.address_matching import (
    EnteredAddress,
    ListedAddress,
    MatchRules,
    PreparedAddresses,
    check_address,
    entered_search_keys,
    listed_search_keys,
    parse_address,
    postcode_key,
    suggest_addresses,
    word_score,
)
from opendlp.domain.address_matching.deciding import _read_all
from opendlp.domain.address_matching.rules import without_unknown_ending

OK = AddressCheckCalc.OK
CHECK = AddressCheckCalc.CHECK
POSTCODE = "AB1 2CD"


def listed(*lines: str, postcode: str = POSTCODE) -> ListedAddress:
    return ListedAddress(invited_address_id=uuid.uuid4(), postcode=postcode, lines=lines)


def entered(*lines: str, postcode: str = POSTCODE) -> EnteredAddress:
    return EnteredAddress(postcode=postcode, lines=lines)


def verdict(typed: str, *invited: str) -> tuple[AddressCheckCalc, AddressCheckReason]:
    result = check_address(entered(typed), [listed(line) for line in invited])
    return result.calc, result.reason


class TestPostcodeKey:
    @pytest.mark.parametrize("postcode", ["AB1 2CD", "ab12cd", " AB1  2CD ", "Ab1\t2cD"])
    def test_spacing_and_case_do_not_matter(self, postcode):
        assert postcode_key(postcode) == "AB12CD"

    def test_an_australian_postcode_is_left_alone(self):
        assert postcode_key("2000") == "2000"


class TestParseAddress:
    def test_splits_numbers_from_words(self):
        parsed = parse_address(["Flat 2", "12 Elm Road"])
        assert parsed.numbers == ("2", "12")
        assert parsed.words == ("FLAT", "ELM", "ROAD")

    def test_a_lone_letter_joins_the_number_before_it(self):
        assert parse_address(["42 b High St."]).numbers == ("42B",)

    def test_a_lone_letter_after_a_flat_token_is_not_joined(self):
        assert parse_address(["2/1 a Some Street"]).numbers == ("2/1",)

    def test_a_letter_starting_the_next_line_is_not_glued(self):
        """A comma or a new line between them means the letter belongs to what follows."""
        assert parse_address(["Unit 5", "A One Business Park"]).numbers == ("5",)
        assert parse_address(["Unit 5, A One Business Park"]).numbers == ("5",)

    def test_abbreviations_are_expanded(self):
        assert parse_address(["12 Elm Rd"]).words == ("ELM", "ROAD")

    def test_punctuation_and_case_are_dropped(self):
        assert parse_address(["st. mary's close,"]).words == ("STREET", "MARYS", "CLOSE")

    @pytest.mark.parametrize("token", ["2/1", "12-14", "1F2", "U5/12"])
    def test_flat_and_range_tokens_stay_whole(self, token):
        assert parse_address([f"{token} Some Street"]).numbers == (token,)

    def test_a_hyphenated_word_is_split(self):
        assert parse_address(["Stoke-on-Trent"]).words == ("STOKE", "ON", "TRENT")

    def test_an_empty_address_is_empty(self):
        assert parse_address(["", "  ", ".,;"]).is_empty


class TestWordScore:
    def test_words_left_out_cost_nothing(self):
        typed = parse_address(["12 Elm Road"])
        invited = parse_address(["12 ELM ROAD", "ANYTOWN", "COUNTYSHIRE"])
        assert word_score(typed, invited) == 100

    def test_a_different_street_scores_low(self):
        assert word_score(parse_address(["15 Albert Road"]), parse_address(["15 VICTORIA ROAD"])) < 50

    def test_street_types_are_ignored_when_there_is_a_street_name(self):
        assert word_score(parse_address(["42 Wallaby Way"]), parse_address(["42 WALLABY RD"])) == 100

    def test_street_types_count_when_they_are_all_there_is(self):
        assert word_score(parse_address(["5 The Avenue"]), parse_address(["5 THE CRESCENT"])) < 80

    def test_a_word_run_together_finds_its_two_halves(self):
        assert word_score(parse_address(["Meadowview"]), parse_address(["MEADOW VIEW COTTAGE"])) == 100

    def test_no_words_typed_scores_full(self):
        assert word_score(parse_address(["12"]), parse_address(["12 HIGH STREET"])) == 100


class TestVerdictFromTheSpike:
    """The pairs from the research's spike, each against a list of one."""

    @pytest.mark.parametrize(
        ("typed", "invited", "expected"),
        [
            ("42 b High St.", "42B HIGH STREET", (OK, AddressCheckReason.NONE)),
            ("42 High Street", "42B HIGH STREET", (CHECK, AddressCheckReason.FLAT_DIFFERS)),
            ("51 Victoria Road", "15 VICTORIA ROAD", (CHECK, AddressCheckReason.NO_NUMBER_MATCH)),
            (
                "Flat 3, Oak Mansions, 12 Elm Rd",
                "FLAT 2 OAK MANSIONS 12 ELM ROAD",
                (CHECK, AddressCheckReason.FLAT_DIFFERS),
            ),
            ("15 Victoia Rd", "15 VICTORIA ROAD", (OK, AddressCheckReason.NONE)),
            ("15 Albert Road", "15 VICTORIA ROAD", (CHECK, AddressCheckReason.WORDS_DIFFER)),
            ("Flat 2 Oak Mansions", "FLAT 2 OAK MANSIONS 12 ELM ROAD", (CHECK, AddressCheckReason.PART_MISSING)),
            ("Meadowview Cotage, Church Ln", "MEADOW VIEW COTTAGE CHURCH LANE", (OK, AddressCheckReason.NONE)),
            ("Rose Cottage, Church Lane", "MEADOW VIEW COTTAGE CHURCH LANE", (CHECK, AddressCheckReason.WORDS_DIFFER)),
            ("Fő u. 12", "FŐ UTCA 12", (OK, AddressCheckReason.NONE)),
            ("Hauptstr. 5a", "HAUPTSTRASSE 5A", (OK, AddressCheckReason.NONE)),
        ],
    )
    def test_pair(self, typed, invited, expected):
        assert verdict(typed, invited) == expected


class TestWhereTheSpreadsheetFormulaFails:
    def test_a_house_name_before_the_number_is_ok(self):
        assert verdict("Rose Cottage, 12 High Street", "ROSE COTTAGE 12 HIGH STREET")[0] == OK

    def test_42_b_is_not_42(self):
        """The UK formula reads "42 b" as "42": a false ok when only 42 was invited."""
        assert verdict("42 b High Street", "42 HIGH STREET") == (CHECK, AddressCheckReason.FLAT_DIFFERS)

    def test_a_typo_in_the_street_is_noticed_when_it_is_a_different_street(self):
        assert verdict("12 Low Street", "12 HIGH STREET") == (CHECK, AddressCheckReason.WORDS_DIFFER)

    def test_more_than_six_addresses_at_a_postcode(self):
        invited = [f"{number} LONG STREET" for number in range(1, 40)]
        assert verdict("39 Long Street", *invited)[0] == OK

    def test_a_number_after_the_street(self):
        assert verdict("Hauptstrasse 5", "HAUPTSTRASSE 5")[0] == OK

    def test_a_one_word_street_keeps_its_name(self):
        """The Australian formula reduced "42 Broadway" to "42"."""
        assert verdict("42 Broadway", "42 PARKWAY") == (CHECK, AddressCheckReason.WORDS_DIFFER)

    def test_a_compass_word_on_the_respondents_side(self):
        assert verdict("100 Example Rd North", "100 EXAMPLE RD NORTH, FAKETOWN")[0] == OK

    def test_the_same_street_in_another_suburb_is_not_a_candidate(self):
        """Only addresses at the respondent's postcode are ever given to the verdict."""
        result = check_address(entered("42 Wallaby Way", postcode="2000"), [])
        assert (result.calc, result.reason) == (CHECK, AddressCheckReason.POSTCODE_NOT_ON_LIST)


class TestNumbersMustBeTheSame:
    """The numbers must agree, in an order that shows which is the flat and which the house."""

    @pytest.mark.parametrize(
        ("typed", "invited"),
        [
            ("Flat 12, 2 Elm Road", "FLAT 2 12 ELM ROAD"),
            ("Unit 5 12 Sample St", "5/12 SAMPLE ST"),
            ("U5/12 Sample St", "5/12 SAMPLE ST"),
            ("2/1 50 Some Street", "1/2 50 SOME STREET"),
            ("1F2, 50 Some Street", "50/3 SOME STREET"),
            ("TFL 50 Some Street", "50/7 SOME STREET"),
            ("12-14 High Street", "12 HIGH STREET"),
        ],
    )
    def test_differently_written_numbers_are_check(self, typed, invited):
        result = check_address(entered(typed), [listed(invited)])
        assert (result.calc, result.reason) == (CHECK, AddressCheckReason.FLAT_DIFFERS)
        assert result.matched_id is None
        assert len(result.candidates) == 1

    @pytest.mark.parametrize(
        ("typed", "invited"),
        [
            ("2/1 50 Some Street", "2/1 50 SOME STREET"),
            ("1F2 50 Some St", "1F2, 50 SOME STREET"),
            ("5/12 Sample Street", "5/12 SAMPLE ST"),
            ("Flat 2, 12 Elm Road", "FLAT 2 OAK MANSIONS 12 ELM ROAD"),
            ("Flat 2, 12 Elm Road", "12 ELM ROAD FLAT 2"),
        ],
    )
    def test_the_same_numbers_are_ok(self, typed, invited):
        assert verdict(typed, invited)[0] == OK


class TestMissingParts:
    def test_numbers_that_are_some_of_a_candidates_are_part_missing(self):
        assert verdict("12 Elm Road", "FLAT 2 12 ELM ROAD") == (CHECK, AddressCheckReason.PART_MISSING)

    def test_only_a_number_is_ok_when_one_candidate_has_it(self):
        assert verdict("12", "12 HIGH STREET", "14 HIGH STREET")[0] == OK

    def test_only_a_number_is_check_when_two_candidates_have_it(self):
        assert verdict("12", "12 HIGH STREET", "12 LOW STREET") == (CHECK, AddressCheckReason.SEVERAL_MATCH)

    def test_a_building_the_list_does_not_have_is_check(self):
        """For a flat, a name typed before the street must be found in the invited address."""
        assert verdict("Flat 2, Elm House, 12 High Street", "FLAT 2, 12 HIGH STREET") == (
            CHECK,
            AddressCheckReason.WORDS_DIFFER,
        )


class TestNamedHouses:
    def test_an_exact_name_is_ok(self):
        assert verdict("Rose Cottage", "ROSE COTTAGE CHURCH LANE", "MEADOW VIEW CHURCH LANE")[0] == OK

    def test_a_near_name_is_check(self):
        assert verdict("Rose Cotage, Chapel Lane", "ROSE COTTAGE CHURCH LANE")[0] == CHECK

    def test_two_houses_that_both_fit_are_check(self):
        assert verdict("The Cottage", "THE COTTAGE CHURCH LANE", "THE COTTAGE MILL LANE") == (
            CHECK,
            AddressCheckReason.SEVERAL_MATCH,
        )

    def test_a_name_found_in_a_numbered_address_is_part_missing(self):
        assert verdict("Rose Cottage", "ROSE COTTAGE 12 HIGH STREET") == (CHECK, AddressCheckReason.PART_MISSING)

    def test_a_name_against_only_numbered_addresses_is_words_differ(self):
        assert verdict("Rose Cottage", "12 HIGH STREET") == (CHECK, AddressCheckReason.WORDS_DIFFER)


REASON_CASES = [
    ("", ["12 HIGH STREET"], AddressCheckReason.NO_ADDRESS),
    ("12 High Street", [], AddressCheckReason.POSTCODE_NOT_ON_LIST),
    ("13 High Street", ["12 HIGH STREET"], AddressCheckReason.NO_NUMBER_MATCH),
    ("12A High Street", ["12 HIGH STREET"], AddressCheckReason.FLAT_DIFFERS),
    ("12 High Street", ["FLAT 1 12 HIGH STREET"], AddressCheckReason.PART_MISSING),
    ("12 Mill Lane", ["12 HIGH STREET"], AddressCheckReason.WORDS_DIFFER),
    ("12 High", ["12 HIGH STREET", "12 HIGH ROAD"], AddressCheckReason.SEVERAL_MATCH),
]


class TestEachReason:
    """One case for every reason the matcher can give."""

    @pytest.mark.parametrize(("typed", "invited", "reason"), REASON_CASES)
    def test_reason(self, typed, invited, reason):
        result = check_address(entered(typed), [listed(line) for line in invited])
        assert (result.calc, result.reason) == (CHECK, reason)
        assert result.matched_id is None

    def test_ok_has_no_reason_and_names_the_address(self):
        target = listed("12 HIGH STREET")
        result = check_address(entered("12 High St"), [listed("14 HIGH STREET"), target])
        assert (result.calc, result.reason) == (OK, AddressCheckReason.NONE)
        assert result.matched_id == target.invited_address_id

    def test_every_reason_is_covered(self):
        covered = {reason for _typed, _invited, reason in REASON_CASES} | {AddressCheckReason.NONE}
        assert covered == set(AddressCheckReason)


class TestCandidates:
    def test_the_best_candidate_comes_first(self):
        same_street = listed("7B SOME STREET")
        result = check_address(
            entered("7 Some Street"), [listed("90 OTHER ROAD"), same_street, listed("8 SOME STREET")]
        )
        assert result.candidates[0].invited_address_id == same_street.invited_address_id
        assert len(result.candidates) == 3

    def test_a_postcode_alone_is_no_address(self):
        result = check_address(EnteredAddress(postcode=POSTCODE, lines=("", "")), [listed("12 HIGH STREET")])
        assert result.reason == AddressCheckReason.NO_ADDRESS
        assert result.candidates == ()

    def test_address_lines_can_be_split_anywhere(self):
        target = listed("FLAT 2", "OAK MANSIONS", "12 ELM ROAD", "ANYTOWN")
        result = check_address(entered("Flat 2 Oak Mansions", "12 Elm Rd"), [target])
        assert result.matched_id == target.invited_address_id


class TestTheMatcherIsTotal:
    """No input may raise: a registration must never fail because of the check."""

    HOSTILE = (
        "",
        " ",
        ".,;:!?/-",
        "////",
        "-",
        "x" * 10_000,
        "1 " * 5_000,
        "12 " + "é" * 3_000,
        "東京都千代田区1-1",
        "улица Ленина 5",
        "شارع 12",
        "\x00\x01\n\t",
        "'; DROP TABLE respondents; --",
        "🏠 12 🏠",
        "１２ Ｈｉｇｈ Ｓｔ",
    )

    @pytest.mark.parametrize("typed", HOSTILE)
    def test_check_address_never_raises_and_never_says_bad(self, typed):
        invited = [listed("12 HIGH STREET"), listed(typed), listed("")]
        result = check_address(EnteredAddress(postcode=typed, lines=(typed, typed)), invited)
        assert result.calc in (OK, CHECK)

    @pytest.mark.parametrize("typed", HOSTILE)
    def test_suggest_addresses_never_raises(self, typed):
        invited = [listed("12 HIGH STREET"), listed(typed), listed("")]
        assert isinstance(suggest_addresses(EnteredAddress(postcode=typed, lines=(typed,)), invited), list)

    def test_full_width_digits_are_read_as_digits(self):
        assert verdict("１２ Ｈｉｇｈ Ｓｔ", "12 HIGH STREET")[0] == OK

    def test_the_calculated_value_has_no_bad(self):
        assert {member.name for member in AddressCheckCalc} == {"NOT_CHECKED", "OK", "CHECK"}


class TestSearchKeys:
    """The keys a store finds addresses by, in place of reading the whole list to suggest from."""

    def test_a_listed_address_is_found_by_its_number_pieces_and_word_starts(self):
        keys = listed_search_keys("AB1 2CD", ["FLAT 2/1", "42B VICTORIA ROAD", "ANYTOWN AB1 2CD"])
        assert keys.number_parts == {"2", "1", "42B", "42"}
        assert keys.word_starts == {"FLA", "VIC", "ROA", "ANY"}

    def test_a_typed_address_is_looked_up_by_the_words_that_matter(self):
        keys = entered_search_keys(entered("Rose Cottage, Mill Lane"))
        assert keys.number_parts == frozenset()
        assert keys.word_starts == {"ROS", "COT", "MIL"}

    def test_an_address_of_only_common_words_is_looked_up_by_them_all(self):
        assert entered_search_keys(entered("Crescent Road")).word_starts == {"CRE", "ROA"}

    TYPED = (
        "15 Victoria Rd",
        "Flat 3, 15 Victoria Road",
        "15B Victoria Road",
        "1F2, 50 Some Street",
        "Rose Cottage, Mill Lane",
        "The Old Forge",
        "Crescent Road",
        "42",
        "Victoria",
    )
    LISTED = (
        ("15 VICTORIA ROAD",),
        ("FLAT 3", "15 VICTORIA ROAD"),
        ("15B VICTORIA ROAD",),
        ("51 VICTORIA ROAD",),
        ("50/2 SOME STREET",),
        ("ROSE COTTAGE", "MILL LANE"),
        ("ROSE VILLA", "HILL LANE"),
        ("THE OLD FORGE", "CHURCH STREET"),
        ("4 CRESCENT ROAD",),
        ("42 THE CRESCENT",),
        ("VICTORIA HOUSE", "1 STATION ROAD"),
    )

    @pytest.mark.parametrize("typed", TYPED)
    def test_looking_up_by_the_keys_loses_no_suggestion(self, typed):
        everything = [listed(*lines, postcode="ZZ9 9ZZ") for lines in self.LISTED]
        typed_keys = entered_search_keys(entered(typed))

        def found_by_keys(address: ListedAddress) -> bool:
            keys = listed_search_keys(address.postcode, address.lines)
            if typed_keys.number_parts:
                return not typed_keys.number_parts.isdisjoint(keys.number_parts)
            return not typed_keys.word_starts.isdisjoint(keys.word_starts)

        narrowed = [address for address in everything if found_by_keys(address)]
        assert suggest_addresses(entered(typed), narrowed) == suggest_addresses(entered(typed), everything)
        assert len(narrowed) < len(everything)


class TestSuggestAddresses:
    def test_finds_the_address_under_another_postcode(self):
        """A postcode typo: the verdict has no candidates, but the whole list has the address."""
        target = listed("15 VICTORIA ROAD", postcode="AB1 2CE")
        everything = [
            target,
            listed("15 ALBERT ROAD", postcode="ZZ9 9ZZ"),
            listed("16 VICTORIA ROAD", postcode="AB1 2CE"),
        ]
        suggestions = suggest_addresses(entered("15 Victoria Rd"), everything)
        assert suggestions[0].invited_address_id == target.invited_address_id
        assert suggestions[0].same_postcode is False
        assert suggestions[0].numbers_match is True

    def test_leaves_out_addresses_that_share_no_number(self):
        suggestions = suggest_addresses(
            entered("15 Victoria Rd"), [listed("16 VICTORIA ROAD"), listed("51 VICTORIA ROAD")]
        )
        assert suggestions == []

    def test_offers_every_flat_at_the_street_number(self):
        flats = [listed(f"50/{flat} SOME STREET") for flat in range(1, 9)]
        suggestions = suggest_addresses(entered("1F2, 50 Some Street"), [*flats, listed("52/1 SOME STREET")])
        assert len(suggestions) == 8

    def test_respects_the_limit(self):
        many = [listed(f"12 STREET{number}") for number in range(50)]
        assert len(suggest_addresses(entered("12 Street"), many, limit=5)) == 5

    def test_a_named_house_is_found_by_its_words(self):
        target = listed("ROSE COTTAGE CHURCH LANE", postcode="ZZ9 9ZZ")
        suggestions = suggest_addresses(entered("Rose Cottage"), [target, listed("MEADOW VIEW CHURCH LANE")])
        assert [s.invited_address_id for s in suggestions] == [target.invited_address_id]

    def test_same_postcode_ranks_above_another_postcode(self):
        here = listed("12 HIGH STREET")
        there = listed("12 HIGH STREET", postcode="ZZ9 9ZZ")
        suggestions = suggest_addresses(entered("12 High Street"), [there, here])
        assert suggestions[0].invited_address_id == here.invited_address_id

    def test_nothing_typed_suggests_nothing(self):
        assert suggest_addresses(entered(""), [listed("12 HIGH STREET")]) == []


class TestMatchRules:
    def test_a_looser_threshold_changes_the_verdict(self):
        invited = [listed("15 VICTORIA ROAD")]
        assert check_address(entered("15 Viktorya Road"), invited, MatchRules(word_threshold=95)).calc == CHECK
        assert check_address(entered("15 Viktorya Road"), invited, MatchRules(word_threshold=60)).calc == OK

    def test_the_matcher_works_without_an_abbreviation_table(self):
        rules = MatchRules(abbreviations={})
        assert check_address(entered("15 Victoria Road"), [listed("15 VICTORIA ROAD")], rules).calc == OK
        assert check_address(entered("15 Victoria Rd"), [listed("15 VICTORIA ROAD")], rules).calc == CHECK


class TestTheOrderOfTheNumbers:
    @pytest.mark.parametrize(
        ("typed", "invited", "expected"),
        [
            ("12 Elm Road, Flat 2", "FLAT 2 12 ELM ROAD", OK),
            ("12 Elm Road, Apartment No. 2", "FLAT 2 12 ELM ROAD", OK),
            ("Unit 2, 12 Elm Road", "12 ELM ROAD FLAT 2", OK),
            ("Flat 2, 12 Elm Road", "FLAT 2 12 ELM ROAD", OK),
            ("Flat 12, 2 Elm Road", "FLAT 2 12 ELM ROAD", CHECK),
            ("2 Elm Road, Flat 12", "FLAT 2 12 ELM ROAD", CHECK),
            ("12 Elm Road, 2", "FLAT 2 12 ELM ROAD", OK),
            ("12 Elm Road", "FLAT 2 12 ELM ROAD", CHECK),
            ("Flat 2, 14 Elm Road", "FLAT 2 12 ELM ROAD", CHECK),
            ("2 12 Elm Road", "FLAT 2 12 ELM ROAD", OK),
            ("Ground Floor Flat, 12 Elm Road", "12 ELM ROAD GROUND FLOOR FLAT", OK),
        ],
    )
    def test_the_flat_may_come_before_or_after_the_house_number(self, typed, invited, expected):
        assert verdict(typed, invited)[0] == expected


STREET = [
    "12 HIGH STREET",
    "12A HIGH STREET",
    "14 HIGH STREET",
    "FLAT 1 14 HIGH STREET",
    "FLAT 2 14 HIGH STREET",
    "12 HIGH ROAD",
    "2/12 MILL LANE",
    "ROSE COTTAGE CHURCH LANE",
    "MEADOW VIEW COTTAGE CHURCH LANE",
    "15 VICTORIA ROAD",
]
TYPED = [
    "",
    "12 High St",
    "12a High Street",
    "12 A High Street",
    "14 High Street",
    "Flat 2, 14 High Street",
    "Flat 3, 14 High Street",
    "2 14 High Street",
    "14 2 High Street",
    "12 Mill Lane",
    "12/2 Mill Lane",
    "2/12 Mill Ln",
    "Rose Cottage",
    "Rose Cotage, Church Ln",
    "Cottage, Church Lane",
    "Lilac Cottage",
    "15 Victoia Rd",
    "51 Victoria Road",
    "99 Nowhere Street",
    "12 High",
    "12",
    "High Street",
    *TestTheMatcherIsTotal.HOSTILE,
]


class TestCheckingManyAgainstTheSameAddresses:
    """A pool recheck reads each postcode's addresses once and skips work the verdict cannot use."""

    @staticmethod
    def _verdict(result):
        return result.calc, result.reason, result.matched_id

    @pytest.mark.parametrize("typed", TYPED)
    def test_the_fast_way_gives_the_same_verdict(self, typed):
        addresses = [listed(line) for line in STREET]
        full = check_address(entered(typed), addresses)

        prepared = PreparedAddresses(addresses)
        assert self._verdict(check_address(entered(typed), prepared, rank_candidates=False)) == self._verdict(full)
        assert self._verdict(check_address(entered(typed), addresses, rank_candidates=False)) == self._verdict(full)
        assert check_address(entered(typed), prepared) == full

    def test_prepared_addresses_are_read_once_for_rules_that_are_equal(self):
        """Rules built again with the same values do not make every address be read again."""
        prepared = PreparedAddresses([listed(line) for line in STREET], MatchRules())
        assert _read_all(prepared, MatchRules()) is prepared
        assert _read_all(prepared, MatchRules(word_threshold=70)) is not prepared

    @pytest.mark.parametrize(("typed", "invited", "reason"), REASON_CASES)
    def test_the_fast_way_gives_every_reason(self, typed, invited, reason):
        prepared = PreparedAddresses([listed(line) for line in invited])
        result = check_address(entered(typed), prepared, rank_candidates=False)
        assert (result.calc, result.reason) == (CHECK, reason)

    def test_the_fast_way_lists_no_candidates(self):
        result = check_address(entered("12 High St"), [listed("12 HIGH STREET")], rank_candidates=False)
        assert (result.calc, result.candidates) == (OK, ())

    def test_addresses_prepared_under_other_rules_are_read_again(self):
        """Prepared with no abbreviations, checked with the defaults: "St" must still find "STREET"."""
        prepared = PreparedAddresses([listed("12 HIGH ST")], MatchRules(abbreviations={}))
        assert check_address(entered("12 High Street"), prepared).calc is OK

    def test_no_prepared_addresses_means_the_postcode_is_not_on_the_list(self):
        result = check_address(entered("12 High St"), PreparedAddresses([]))
        assert result.reason is AddressCheckReason.POSTCODE_NOT_ON_LIST

    def test_suggestions_take_prepared_addresses(self):
        addresses = [listed(line) for line in STREET]
        assert suggest_addresses(entered("14 High Street"), PreparedAddresses(addresses)) == suggest_addresses(
            entered("14 High Street"), addresses
        )


def says_ok(typed: tuple[str, ...], invited: tuple[str, ...]) -> bool:
    """Whether the typed address is OK when only `invited` is listed. The fast way must agree."""
    addresses = [listed(*invited)]
    slow = check_address(entered(*typed), addresses)
    fast = check_address(entered(*typed), PreparedAddresses(addresses), rank_candidates=False)
    assert (fast.calc, fast.reason) == (slow.calc, slow.reason)
    return slow.calc is OK


class TestAClosingLineThatMatchesNothing:
    def test_the_words_and_numbers_stay_line_for_line(self):
        """Dropping the county's line drops its numbers' line too, so the two can still be read side by side."""
        typed = parse_address(["12 Elm Road", "Sampleton", "Barsetshire"])
        trimmed = without_unknown_ending(typed, parse_address(["12 ELM ROAD", "SAMPLETON"]))
        assert trimmed.line_words == (("ELM", "ROAD"), ("SAMPLETON",))
        assert len(trimmed.line_numbers) == len(trimmed.line_words)


class TestAStreetNamedOnlyWithCommonWords:
    """ "Crescent Road" holds no word the score normally counts."""

    @pytest.mark.parametrize("street", ["Crescent Road", "Park Rd", "The Avenue", "North Street"])
    def test_it_matches_when_the_town_is_left_out(self, street):
        assert says_ok((f"4 {street}",), (f"4 {street.upper()}", "SAMPLETON"))

    def test_another_such_street_is_check(self):
        assert not says_ok(("4 Park Road",), ("4 GROVE ROAD", "SAMPLETON"))

    @pytest.mark.parametrize(
        ("typed", "invited"),
        [
            (("5 West Street", "Sampleton"), ("5 HIGH STREET", "SAMPLETON")),
            (("5 North Road", "Sampleton"), ("5 CHURCH ROAD", "SAMPLETON")),
            (("8 The Close", "Sampleton"), ("8 ORCHARD CLOSE", "SAMPLETON")),
            (("Rose Cottage", "5 North Road"), ("ROSE COTTAGE", "5 CHURCH ROAD")),
            (("Flat 5 West Street", "Sampleton"), ("FLAT 5", "HIGH STREET", "SAMPLETON")),
        ],
    )
    def test_the_town_does_not_make_up_for_another_street(self, typed, invited):
        """The line with the number is compared alone, so a town typed as well changes nothing."""
        assert not says_ok(typed, invited)

    @pytest.mark.parametrize(
        ("typed", "invited"),
        [
            (("5 West Street", "Sampleton"), ("5 WEST STREET", "SAMPLETON")),
            (("8 The Close", "Sampleton"), ("8 THE CLOSE", "SAMPLETON")),
            (("12 Elm Rd North", "Sampleton"), ("12 ELM ROAD", "SAMPLETON")),
            (("Unit 2", "12 Elm Rd", "Sampleton"), ("FLAT 2", "12 ELM ROAD", "SAMPLETON")),
        ],
    )
    def test_the_same_street_with_the_town_is_ok(self, typed, invited):
        assert says_ok(typed, invited)

    def test_a_street_only_roughly_alike_is_check_whatever_else_matches(self):
        """ "Mill" is 75% like "Hill": the town's words do not lift it over the bar."""
        assert not says_ok(("1 Mill Lane", "Upper Town"), ("1 HILL LANE", "UPPER TOWN"))


class TestTheSameHome:
    """Ways of writing an address that are still OK."""

    @pytest.mark.parametrize(
        ("typed", "invited"),
        [
            # Part of the address left out, shortened or run together
            (("Flat E", "12 Elm Rd"), ("FLAT E", "12 ELM ROAD", "SAMPLETON")),
            (("12 Elm",), ("12 ELM ROAD", "SAMPLETON")),
            (("GFF", "12 Elm Road"), ("GROUND FLOOR FLAT", "12 ELM ROAD")),
            (("Flat, Ground Floor", "12 Elm Road"), ("GROUND FLOOR FLAT", "12 ELM ROAD")),
            (("12 Saint Marys Road",), ("12 ST. MARY'S ROAD",)),
            (("Meadowview", "Sampleton"), ("MEADOW VIEW", "SAMPLETON")),
            # A county the list does not have
            (("12 Elm Road", "Sampleton", "Wessex"), ("12 ELM ROAD", "SAMPLETON")),
            (("Flat E", "12 Elm Road", "Sampleton", "Wessex"), ("FLAT E", "12 ELM ROAD", "SAMPLETON")),
            # An export that gives the flat and then the building it is in
            (("Flat 6", "25 Elm Road"), ("FLAT 6", "FLAT 1-7", "25 ELM ROAD", "SAMPLETON")),
            (("Flat 6, Flat 1-7, 25 Elm Road",), ("FLAT 6", "FLAT 1-7", "25 ELM ROAD", "SAMPLETON")),
            (("Flat C", "25 Elm Road"), ("FLAT C", "FLAT B-C", "25 ELM ROAD")),
            (("Flat 3", "25 Elm Road"), ("FLAT 3", "FLAT 1 & 3-17", "25 ELM ROAD")),
            (("Flat 6, The Oaks", "65 Elm Road"), ("FLAT 6", "THE OAKS", "FLAT 2-6", "THE OAKS", "65 ELM ROAD")),
            (("Flat 2", "23-24 Elm Road"), ("FLAT 2", "23-24", "FLAT 1-4", "23-24 ELM ROAD")),
            (("Flat 12 Donnel Court 2-4", "Elm Road"), ("FLAT 12", "DONNEL CT 2-4", "ELM RD", "SAMPLETON")),
            # The flat after the house
            (("15 Elm Road", "Flat 3"), ("FLAT 3", "15 ELM ROAD")),
            (("15 Elm Road, 3",), ("FLAT 3", "15 ELM ROAD")),
            (("10 Elm Rd", "707 Bradbury Court"), ("APARTMENT 707", "BRADBURY CT", "10 ELM RD")),
            (("Room E", "15 Elm Road"), ("ROOM E", "15 ELM ROAD")),
            (("Room 1, Block E", "Oak Hall"), ("ROOM 1", "BLOCK E", "OAK HALL")),
            (("Room 8, Flat 15", "Elm Court"), ("ROOM 8", "FLAT 15", "ELM COURT")),
            # One line is the house and street, and the others are something the list does not have
            (("8 Scarfell Grn", "Mandrake Park"), ("8 SCARFELL GREEN", "THORNLEY", "SAMPLETON")),
            (("Shangri-La", "8 Elm Road"), ("8 ELM ROAD", "SAMPLETON")),
            (("30 Elm Court", "Oak Road"), ("30 ELM COURT", "60 OAK ROAD", "SAMPLETON")),
            # The address, or the postcode, typed again
            (("12 Elm Rd", "12 Elm Road"), ("12 ELM ROAD", "SAMPLETON")),
            (("12 Elm Road, Sampleton, AB1 2CD", "12 Elm Road"), ("12 ELM ROAD", "SAMPLETON")),
            (("12 Elm Road", "ab12cd"), ("12 ELM ROAD", "SAMPLETON")),
            (("Flat 2, 12 Elm Road, AB1 2CD",), ("FLAT 2", "12 ELM ROAD")),
            # Leading zeros
            (("02 Elm Road",), ("2 ELM ROAD",)),
            (("Flat 2", "15 Elm Road"), ("FLAT 02", "15 ELM ROAD")),
            (("Flat 0/1", "15 Elm Road"), ("FLAT 0/1", "15 ELM ROAD")),
        ],
    )
    def test_the_same_home_written_another_way(self, typed, invited):
        assert says_ok(typed, invited)


class TestAnotherHome:
    """Addresses near enough to be mistaken for the one listed, which must be CHECK."""

    @pytest.mark.parametrize(
        ("typed", "invited"),
        [
            # Another flat, or a house for a flat
            (("Flat E", "12 Elm Road"), ("FLAT C", "12 ELM ROAD", "SAMPLETON")),
            (("Flat E", "12 Elm Road", "Sampleton"), ("FLAT N", "12 ELM ROAD", "SAMPLETON")),
            (("First Floor Flat", "12 Elm Road"), ("SECOND FLOOR FLAT", "12 ELM ROAD")),
            (("Downstairs flat", "12 Elm Road"), ("UPSTAIRS FLAT", "12 ELM ROAD")),
            (("12 Elm Road",), ("FLAT C", "12 ELM ROAD")),
            (("Flat 5", "25 Elm Road"), ("FLAT 6", "FLAT 1-7", "25 ELM ROAD")),
            (("3 Elm Road",), ("FLAT 3", "MINSTER HOUSE", "ELM ROAD", "SAMPLETON")),
            (("16 Elm Road",), ("FLAT", "16 ELM ROAD")),
            (("Flat", "16 Elm Road"), ("16 ELM ROAD",)),
            (("1 Elm Road", "Flat 4"), ("FLAT 1", "4 ELM ROAD")),
            (("12 Elm Road", "Flat 2"), ("FLAT 12", "2 ELM ROAD")),
            (("47-49 Elm Road",), ("FLAT 8", "47-49", "47-49 ELM ROAD")),
            # Another street or house name
            (("7 Oak Lane", "Sampleton", "Great Exampleham"), ("7 BIRCH LANE", "SAMPLETON", "GREAT EXAMPLEHAM")),
            (("12 Elm Road",), ("12 ELM STREET",)),
            (("12 Elm Road East",), ("12 ELM ROAD WEST",)),
            (("Elm Farm", "Sampleton"), ("ELM FARM COTTAGE", "SAMPLETON")),
            (("Zzyzx", "Sampleton"), ("ELM COTTAGE", "SAMPLETON")),
            # A room inside a flat is not the flat
            (("Flat 15", "Elm Court"), ("ROOM 8", "FLAT 15", "ELM COURT")),
            (("Room 99", "Elm Court"), ("ROOM 99", "FLAT 18 ELM CT", "ELM CT")),
            (("Room E", "15 Elm Road"), ("ROOM A", "15 ELM ROAD")),
            (("Room 1, Block E", "Oak Hall"), ("ROOM 1", "BLOCK A", "OAK HALL")),
            (("Room 1, Block N", "Oak Hall"), ("ROOM 1", "BLOCK S", "OAK HALL")),
            (("Room 5", "15 Elm Road"), ("FLAT 5", "15 ELM ROAD")),
            # A number the other address does not have
            (("Flat 12 Donnel Court", "Elm Road"), ("FLAT 12", "DONNEL CT 2-4", "ELM RD", "SAMPLETON")),
            (("13C Elm Road",), ("13C", "13B-13C ELM ROAD", "SAMPLETON")),
            (("1 Oak Court", "8 Elm Road"), ("8 ELM ROAD", "SAMPLETON")),
            (("8 Elm Road", "9 Elm Road"), ("8 ELM ROAD", "SAMPLETON")),
            (("Flat 2", "Elm Road"), ("FLAT 2", "BLOCK 7", "ELM ROAD")),
            (("Flat 3", "Minta utca"), ("FLAT 3", "MINTA UTCA 12", "MINTAVAROS")),
            # A first line that only looks the same
            (("2 Brookhouse", "Mandrake Park"), ("2 BROOKHOUSE GARDENS", "ELM ROAD")),
            (("8 Scarfell Road", "Mandrake Park"), ("8 SCARFELL LANE", "THORNLEY")),
            (("8 Scarfell Green", "Flat 2"), ("8 SCARFELL GREEN", "THORNLEY")),
            (("Flat 0/1", "15 Elm Road"), ("FLAT 1", "15 ELM ROAD")),
        ],
    )
    def test_what_could_be_another_home(self, typed, invited):
        assert not says_ok(typed, invited)

    def test_a_street_named_like_a_floor_is_not_a_flat(self):
        assert parse_address(("Flat 2", "12 Garden Road")).flat_ids == frozenset()

    def test_street_types_settle_which_of_two_namesakes_it_is(self):
        invited = [listed("12 HIGH STREET"), listed("12 HIGH ROAD")]
        assert check_address(entered("12 High Street"), invited).matched_id == invited[0].invited_address_id

    def test_two_homes_that_both_fit_are_check(self):
        invited = [listed("2 ELM CT", "OAK RD"), listed("2 ELM CT", "60 OAK RD")]
        result = check_address(entered("2 Elm Court", "Oak Road"), invited)
        assert result.reason is AddressCheckReason.SEVERAL_MATCH

    @pytest.mark.parametrize("typed", [("Unit 2 13 Elm Street",), ("Unit 2 13 Elm Street", "Sampleton NSW 2480")])
    def test_a_postcode_of_digits_is_not_a_house_number_at_the_end_of_an_address(self, typed):
        invited = [listed("UNIT 2 13 ELM ST, SAMPLETON", "NSW 2480", postcode="2480")]
        assert check_address(entered(*typed, postcode="2480"), invited).calc is OK
        assert check_address(entered("Unit 3 13 Elm Street", postcode="2480"), invited).calc is CHECK

    def test_a_postcode_of_digits_is_left_at_the_start_of_an_address(self):
        """It could be a house number. Taken away, the reason would be that part is missing."""
        result = check_address(entered("2000 Elm Road", postcode="2000"), [listed("2001 ELM ROAD", postcode="2000")])
        assert (result.calc, result.reason) == (CHECK, AddressCheckReason.NO_NUMBER_MATCH)

    def test_a_candidate_shows_the_address_as_it_was_supplied(self):
        address = listed("FLAT 6", "FLAT 1-7", "25 ELM ROAD")
        assert check_address(entered("Flat 6", "25 Elm Road"), [address]).candidates[0].lines == address.lines
