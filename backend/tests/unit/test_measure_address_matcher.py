"""ABOUTME: Unit tests for the script that measures the address matcher against a reviewed spreadsheet
ABOUTME: The counting is tested on made-up rows; nothing here talks to Google"""

import pytest

from opendlp.domain.address_check import AddressCheckReason, read_invite_table
from opendlp.domain.address_matching import DEFAULT_RULES, MATCH_OPTIONS, MatchRules, NumberRule
from scripts.measure_address_matcher import (
    MeasureColumns,
    MeasureError,
    column_headings,
    format_report,
    main,
    measure,
    read_tabs,
    rows_by_letter,
)

COLUMNS = MeasureColumns(postcode="postcode", lines=("line1", "line2"), formula="formula", final="final")

INVITED = read_invite_table([
    ["AB1 2CD", "12 HIGH STREET", "ANYTOWN"],
    ["AB1 2CD", "14 HIGH STREET", "ANYTOWN"],
    ["AB1 2CD", "5/12 SAMPLE STREET", "ANYTOWN"],
    ["ZZ9 9ZZ", "15 VICTORIA ROAD", "ELSEWHERE"],
]).rows


def respondent(line1: str, postcode: str = "AB1 2CD", formula: str = "", final: str = "") -> dict[str, str]:
    return {"postcode": postcode, "line1": line1, "line2": "", "formula": formula, "final": final}


def sheet(*rows: dict[str, str]) -> dict[int, dict[str, str]]:
    """The rows as read from a sheet whose first row is headings."""
    return dict(enumerate(rows, start=2))


class TestMeasure:
    def test_counts_ok_and_check(self):
        report = measure(sheet(respondent("12 High St"), respondent("13 High St")), INVITED, COLUMNS, MatchRules())
        assert (report.respondents, report.matcher_ok, report.matcher_check) == (2, 1, 1)
        assert report.rows_by_reason == {AddressCheckReason.NO_NUMBER_MATCH: [3]}

    def test_counts_the_formulas_checks_the_matcher_clears(self):
        rows = [
            respondent("Rose Cottage, 12 High Street", formula="CHECK", final="ok"),
            respondent("99 High Street", formula="CHECK", final="BAD"),
            respondent("14 High Street", formula="ok", final="ok"),
        ]
        report = measure(sheet(*rows), INVITED, COLUMNS, MatchRules())
        assert report.formula_check == 2
        assert report.formula_check_matcher_ok == 0
        assert report.bad_rows == {3}
        assert not report.bad_rows & report.ok_rows

    def test_counts_a_matcher_ok_that_a_person_marked_bad(self):
        """The number that must be zero on real data."""
        report = measure(sheet(respondent("12 High Street", final="BAD")), INVITED, COLUMNS, MatchRules())
        assert report.bad_rows & report.ok_rows == {2}

    def test_counts_new_work_where_the_sheet_said_ok(self):
        report = measure(sheet(respondent("13 High Street", formula="ok", final="OK")), INVITED, COLUMNS, MatchRules())
        assert report.formula_ok_matcher_check == 1
        assert report.human_ok_matcher_check == 1

    def test_counts_a_postcode_typo_that_the_whole_list_can_suggest_for(self):
        rows = [respondent("15 Victoria Road", postcode="ZZ9 9ZY"), respondent("77 Nowhere Lane", postcode="QQ1 1QQ")]
        report = measure(sheet(*rows), INVITED, COLUMNS, MatchRules())
        assert report.rows_by_reason == {AddressCheckReason.POSTCODE_NOT_ON_LIST: [2, 3]}
        assert report.postcode_not_on_list_with_a_suggestion == 1

    def test_a_looser_number_rule_shows_what_loosening_would_clear(self):
        rows = [respondent("Unit 5 12 Sample Street")]
        strict = measure(sheet(*rows), INVITED, COLUMNS, MatchRules())
        loose = measure(sheet(*rows), INVITED, COLUMNS, MatchRules(number_rule=NumberRule.SPLIT_ANY_ORDER))
        assert (strict.matcher_ok, loose.matcher_ok) == (0, 1)

    def test_columns_the_sheet_does_not_have_are_not_counted(self):
        columns = MeasureColumns(postcode="postcode", lines=("line1",))
        report = measure(
            sheet(respondent("12 High Street", formula="CHECK", final="BAD")), INVITED, columns, MatchRules()
        )
        assert (report.formula_check, report.bad_rows) == (0, set())


class TestFormatReport:
    def test_the_report_holds_no_address_or_postcode(self):
        rows = [
            respondent("12 High Street", formula="CHECK", final="ok"),
            respondent("Secret Lodge", postcode="QQ1 1QQ"),
        ]
        text = format_report(measure(sheet(*rows), INVITED, COLUMNS, MatchRules()), COLUMNS, MatchRules())
        for private in ("HIGH", "High", "Secret", "AB1", "QQ1", "ANYTOWN"):
            assert private not in text
        assert "Respondents" in text
        assert "must be 0" in text

    def test_sections_for_missing_columns_are_left_out(self):
        columns = MeasureColumns(postcode="postcode", lines=("line1",))
        text = format_report(
            measure(sheet(respondent("12 High Street")), INVITED, columns, MatchRules()), columns, MatchRules()
        )
        assert "Formula" not in text
        assert "person" not in text

    def test_an_option_says_how_many_respondents_it_moves(self):
        """Without the street type rule one gains an OK, and one loses it because its county is compared."""
        rows = [
            respondent("12 High Road", final="ok"),
            {**respondent("14 High Street", final="ok"), "line2": "Wessex"},
            respondent("5/12 Sample Street", final="ok"),
        ]
        in_use = measure(sheet(*rows), INVITED, COLUMNS, DEFAULT_RULES)
        report = measure(sheet(*rows), INVITED, COLUMNS, MATCH_OPTIONS[0])
        lines = format_report(report, COLUMNS, MATCH_OPTIONS[0], option=0, in_use=in_use).splitlines()
        assert lines[0].startswith("Option 0:")
        assert [line.split()[-1] for line in lines if "Moved from" in line] == ["1", "1"]

    def test_says_which_rows_to_look_at(self):
        """Under each reason, with the ones a person marked BAD picked out."""
        rows = [
            respondent("12 High Street", final="BAD"),
            respondent("13 High Street", final="BAD"),
            respondent("15 High Street", final="ok"),
        ]
        lines = format_report(measure(sheet(*rows), INVITED, COLUMNS, MatchRules()), COLUMNS, MatchRules()).splitlines()
        reason = next(index for index, line in enumerate(lines) if "no_number_match" in line)
        assert lines[reason + 1].strip() == "rows 3 BAD, 4"
        wrong_ok = next(index for index, line in enumerate(lines) if "must be 0" in line)
        assert lines[wrong_ok + 1].strip() == "rows 2 BAD"

    def test_the_rules_in_use_are_not_compared_with_themselves(self):
        report = measure(sheet(respondent("12 High Street")), INVITED, COLUMNS, DEFAULT_RULES)
        assert "Moved from" not in format_report(report, COLUMNS, DEFAULT_RULES)


class TestReadingColumnsByLetter:
    COLUMNS = MeasureColumns(postcode="A", lines=("C", "d"), final="AB")

    def _row(self, *cells: str, final: str = "") -> list[str]:
        return [*cells, *[""] * (27 - len(cells)), final]

    def test_two_columns_with_the_same_heading_are_told_apart(self):
        values = [
            self._row("postcode", "address_line_1", "address_line_1", "address_line_2", final="address_check"),
            self._row("AB1 2CD", "Wrong Lodge", "12 High St", "Anytown", final="ok"),
        ]
        assert rows_by_letter(values, self.COLUMNS) == {
            2: {"A": "AB1 2CD", "C": "12 High St", "d": "Anytown", "AB": "ok"}
        }
        assert column_headings(values, self.COLUMNS) == [
            ("A", "postcode"),
            ("C", "address_line_1"),
            ("d", "address_line_2"),
            ("AB", "address_check"),
        ]

    def test_rows_with_no_postcode_or_address_are_left_out(self):
        """Including a row where a formula filled down the sheet still shows a result."""
        values = [
            self._row("postcode"),
            self._row("AB1 2CD", "", "12 High St"),
            self._row(),
            self._row(" ", "", " ", final="CHECK"),
            self._row("AB1 2CD"),
        ]
        assert list(rows_by_letter(values, self.COLUMNS)) == [2, 5]

    def test_a_short_row_is_read_as_blank_cells(self):
        assert rows_by_letter([self._row("postcode"), ["AB1 2CD"]], self.COLUMNS) == {
            2: {"A": "AB1 2CD", "C": "", "d": "", "AB": ""}
        }

    def test_a_column_past_the_end_is_named(self):
        with pytest.raises(MeasureError, match="no column C"):
            column_headings([["postcode", "line1"]], self.COLUMNS)

    @pytest.mark.parametrize("letter", ["address_line_1", "3", "A1"])
    def test_something_that_is_not_a_letter_is_refused(self, letter):
        with pytest.raises(MeasureError, match="not a column letter"):
            column_headings([self._row()], MeasureColumns(postcode=letter, lines=("A",)))

    def test_an_empty_tab_is_refused(self):
        with pytest.raises(MeasureError, match="empty"):
            column_headings([], self.COLUMNS)


class TestCredentials:
    def test_a_missing_credentials_file_is_said_plainly(self, tmp_path):
        with pytest.raises(MeasureError, match="No service account file"):
            read_tabs("https://docs.google.com/spreadsheets/d/x", ["A"], tmp_path / "absent.json")

    def test_main_reports_the_problem_and_exits_1(self, tmp_path, capsys):
        code = main([
            "--sheet-url=https://docs.google.com/spreadsheets/d/x",
            "--respondents-tab=R",
            "--invited-tab=I",
            "--postcode-col=A",
            "--line-col=B",
            f"--credentials={tmp_path / 'absent.json'}",
        ])
        assert code == 1
        assert "No service account file" in capsys.readouterr().err
