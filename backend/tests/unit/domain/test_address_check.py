"""ABOUTME: Unit tests for the address check value objects, starting with reading an invite file's rows
ABOUTME: Every address here is made up"""

import pytest

from opendlp.domain.address_check import (
    MAX_INVITE_CELL_LENGTH,
    MAX_INVITE_LINES,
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

    def test_too_many_rows_is_flagged(self, monkeypatch):
        monkeypatch.setattr("opendlp.domain.address_check.MAX_INVITE_ROWS", 2)
        table = read_invite_table([["AB1 2CD", f"{n} HIGH STREET"] for n in range(1, 5)])
        assert table.too_many_rows is True
        assert len(table.rows) == 2

    def test_distinct_postcodes_ignore_spacing(self):
        table = read_invite_table([["AB1 2CD", "12 HIGH ST"], ["ab12cd", "14 HIGH ST"], ["ZZ9 9ZZ", "1 LOW ST"]])
        assert table.distinct_postcodes == 2
