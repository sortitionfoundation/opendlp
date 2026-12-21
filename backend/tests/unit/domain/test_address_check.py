"""ABOUTME: Unit tests for the address check value objects, starting with reading an invite file's rows
ABOUTME: Every address here is made up"""

import uuid

import pytest

from opendlp.domain.address_check import (
    MAX_INVITE_CELL_LENGTH,
    MAX_INVITE_LINES,
    MAX_INVITE_POSTCODE_LENGTH,
    AddressCheckSettings,
    InvitedAddress,
    InviteRow,
    is_postcode_heading,
    read_invite_table,
)


class TestReadInviteTable:
    def test_postcode_first_then_the_lines_in_order(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH STREET", "", "ANYTOWN"]])
        assert table.rows == [InviteRow(postcode="AB1 2CD", lines=("12 HIGH STREET", "ANYTOWN"))]

    def test_cells_are_trimmed_and_blank_rows_dropped(self):
        table = read_invite_table([["  AB1 2CD ", " 12 HIGH STREET  "], ["", "", ""], []])
        assert table.rows == [InviteRow(postcode="AB1 2CD", lines=("12 HIGH STREET",))]

    def test_a_repeated_postcode_at_the_end_is_dropped(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH STREET", "ANYTOWN", "ab12cd"]])
        assert table.rows[0].lines == ("12 HIGH STREET", "ANYTOWN")

    @pytest.mark.parametrize("heading", ["Postcode", "POSTCODES", "post code", "Zip", "zip code", "zip_royal_mail"])
    def test_a_heading_row_is_skipped_and_reported(self, heading):
        table = read_invite_table([[heading, "Address 1"], ["AB1 2CD", "12 HIGH STREET"]])
        assert table.heading_skipped is True
        assert len(table.rows) == 1

    def test_a_heading_after_blank_rows_is_still_skipped(self):
        table = read_invite_table([["", ""], [], ["Postcode", "Address 1"], ["AB1 2CD", "12 HIGH STREET"]])
        assert table.heading_skipped is True
        assert [row.postcode for row in table.rows] == ["AB1 2CD"]

    def test_only_the_first_row_is_tested_for_a_heading(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH STREET"], ["Postcode", "The Old Post Office"]])
        assert table.heading_skipped is False
        assert len(table.rows) == 2

    def test_a_real_postcode_is_not_a_heading(self):
        assert not is_postcode_heading("ZE1 0AA")
        assert not is_postcode_heading("2000")

    def test_a_row_with_no_lines_is_skipped_and_counted(self):
        table = read_invite_table([["AB1 2CD"], ["AB1 2CD", "", ""], ["AB1 2CD", "12 HIGH STREET"]])
        assert table.rows_without_lines == 2
        assert len(table.rows) == 1

    def test_a_row_with_no_postcode_is_kept_and_counted(self):
        table = read_invite_table([["", "12 HIGH STREET", "ANYTOWN"]])
        assert table.rows == [InviteRow(postcode="", lines=("12 HIGH STREET", "ANYTOWN"))]
        assert table.rows_without_postcode == 1

    def test_the_same_address_twice_is_kept_once(self):
        table = read_invite_table([
            ["AB1 2CD", "12 High Street", "Anytown"],
            ["ab12cd", "12  HIGH STREET", "ANYTOWN"],
            ["AB1 2CD", "14 High Street", "Anytown"],
        ])
        assert table.duplicates == 1
        assert len(table.rows) == 2

    def test_a_cell_that_is_too_long_refuses_the_row_by_number(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH STREET"], ["AB1 2CD", "x" * (MAX_INVITE_CELL_LENGTH + 1)]])
        assert table.refused_rows == [2]

    def test_too_many_lines_refuses_the_row(self):
        table = read_invite_table([["AB1 2CD", *[f"LINE {n}" for n in range(MAX_INVITE_LINES + 1)]]])
        assert table.refused_rows == [1]

    def test_a_first_cell_too_long_for_a_postcode_refuses_the_row(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH STREET"], ["x" * (MAX_INVITE_POSTCODE_LENGTH + 1), "AB1 2CD"]])
        assert table.long_postcode_rows == [2]
        assert len(table.rows) == 1

    def test_too_many_rows_is_flagged(self):
        table = read_invite_table([["AB1 2CD", f"{n} HIGH STREET"] for n in range(1, 5)], max_rows=2)
        assert table.too_many_rows is True
        assert len(table.rows) == 2

    def test_distinct_postcodes_ignore_spacing(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH ST"], ["ab12cd", "14 HIGH ST"], ["ZZ9 9ZZ", "1 LOW ST"]])
        assert table.distinct_postcodes == 2


ASSEMBLY = uuid.uuid4()


class TestInvitedAddress:
    def test_the_key_is_made_from_the_postcode(self):
        address = InvitedAddress(assembly_id=ASSEMBLY, postcode=" ab1 2cd ", lines=["12 High St"])
        assert address.postcode == "ab1 2cd"
        assert address.postcode_key == "AB12CD"

    def test_empty_lines_are_dropped_and_the_rest_trimmed(self):
        address = InvitedAddress(assembly_id=ASSEMBLY, postcode="AB1 2CD", lines=[" 12 High St ", "", "  ", "Anytown"])
        assert address.lines == ["12 High St", "Anytown"]

    def test_no_postcode_gives_the_empty_key(self):
        assert InvitedAddress(assembly_id=ASSEMBLY, postcode="", lines=["12 High St"]).postcode_key == ""

    def test_made_from_a_row_it_matches_that_row(self):
        row = InviteRow(postcode="AB1 2CD", lines=("12 High St", "Anytown"))
        address = InvitedAddress.from_row(ASSEMBLY, row)
        assert address.match_key == row.match_key
        assert address.as_row() == ["AB1 2CD", "12 High St", "Anytown"]

    def test_the_match_key_ignores_case_and_spacing(self):
        one = InvitedAddress(assembly_id=ASSEMBLY, postcode="AB1 2CD", lines=["12 High  St"])
        other = InvitedAddress(assembly_id=ASSEMBLY, postcode="ab12cd", lines=["12 HIGH ST"])
        assert one.match_key == other.match_key
        assert one.id != other.id


class TestAddressCheckSettings:
    def test_starts_off_and_not_configured(self):
        settings = AddressCheckSettings(assembly_id=ASSEMBLY)
        assert settings.enabled is False
        assert settings.is_configured() is False
        assert settings.field_keys() == []

    def test_configured_needs_a_postcode_question_and_a_line(self):
        settings = AddressCheckSettings(assembly_id=ASSEMBLY)
        settings.set_questions("postcode", [])
        assert settings.is_configured() is False
        settings.set_questions("", ["line1"])
        assert settings.is_configured() is False
        settings.set_questions("postcode", ["line1", "line2"])
        assert settings.is_configured() is True
        assert settings.field_keys() == ["postcode", "line1", "line2"]

    def test_reads_the_address_from_a_respondents_answers_as_text(self):
        settings = AddressCheckSettings(
            assembly_id=ASSEMBLY, postcode_field_key="postcode", address_line_field_keys=["number", "street", "town"]
        )
        answers = {"postcode": " AB1 2CD ", "number": 12, "street": "High St", "other": "ignored"}
        assert settings.entered_values(answers) == ("AB1 2CD", ("12", "High St", ""))

    def test_a_detached_copy_is_equal_and_separate(self):
        settings = AddressCheckSettings(
            assembly_id=ASSEMBLY, enabled=True, postcode_field_key="postcode", address_line_field_keys=["line1"]
        )
        copy = settings.create_detached_copy()
        assert copy == settings
        copy.address_line_field_keys.append("line2")
        assert settings.address_line_field_keys == ["line1"]
