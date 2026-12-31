"""ABOUTME: Unit tests for uploading, previewing, downloading and deleting a project's invited addresses
ABOUTME: Runs against the in-memory unit of work; every address is made up"""

import pytest

from opendlp.domain import events
from opendlp.domain.address_check import (
    MAX_INVITE_CELL_LENGTH,
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckState,
)
from opendlp.domain.value_objects import AssemblyRole
from opendlp.service_layer import invited_address_service
from opendlp.service_layer.exceptions import InsufficientPermissions, ProjectArchived
from opendlp.service_layer.invited_address_service import (
    PROBLEM_ROW_TOO_LONG,
    PROBLEM_TOO_MANY_ROWS,
    delete_invited_addresses,
    invited_addresses_table,
    parse_invited_addresses,
    preview_invited_addresses,
    replace_invited_addresses,
)
from opendlp.service_layer.tabular_data import PROBLEM_EMPTY, PROBLEM_UNREADABLE, TabularDataError
from tests.fakes.activity import was_recorded
from tests.unit.address_check_helpers import (
    INVITE_CSV,
    add_admin,
    add_invited,
    add_member,
    add_project,
    add_respondent,
    configure,
)


def _kinds(error: TabularDataError) -> list[str]:
    return [problem.kind for problem in error.problems]


class TestParse:
    def test_reads_the_rows(self):
        table = parse_invited_addresses(INVITE_CSV)
        assert [(row.postcode, row.lines) for row in table.rows] == [
            ("AB1 2CD", ("12 HIGH STREET", "ANYTOWN")),
            ("AB1 2CD", ("14 HIGH STREET", "ANYTOWN")),
            ("ZZ9 9ZZ", ("15 VICTORIA ROAD", "ELSEWHERE")),
        ]

    @pytest.mark.parametrize("content", ["", "\n\n", "AB1 2CD\n", "Postcode,Address\n"])
    def test_a_file_with_no_address_is_refused(self, content):
        with pytest.raises(TabularDataError) as raised:
            parse_invited_addresses(content)
        assert _kinds(raised.value) == [PROBLEM_EMPTY]

    def test_an_unreadable_file_is_refused(self):
        with pytest.raises(TabularDataError) as raised:
            parse_invited_addresses('AB1 2CD,"12 HIGH STREET\n' + "x" * 200_000)
        assert _kinds(raised.value) == [PROBLEM_UNREADABLE]

    def test_a_row_with_a_cell_too_long_is_refused_and_named(self):
        content = INVITE_CSV + "AB1 2CD," + "x" * (MAX_INVITE_CELL_LENGTH + 1) + "\n"
        with pytest.raises(TabularDataError) as raised:
            parse_invited_addresses(content)
        (problem,) = raised.value.problems
        assert (problem.kind, problem.row) == (PROBLEM_ROW_TOO_LONG, 4)
        assert "x" * 20 not in problem.message

    def test_too_many_rows_is_refused(self):
        with pytest.raises(TabularDataError) as raised:
            parse_invited_addresses(INVITE_CSV, max_rows=2)
        (problem,) = raised.value.problems
        assert problem.kind == PROBLEM_TOO_MANY_ROWS
        assert "2" in problem.message

    def test_an_address_in_the_postcode_column_is_refused_and_named(self):
        """A file with its columns the wrong way round, which the postcode column could not store."""
        content = INVITE_CSV + '"12 High Street, Anytown, Barsetshire, United Kingdom",AB1 2CD\n'
        with pytest.raises(TabularDataError) as raised:
            parse_invited_addresses(content)
        (problem,) = raised.value.problems
        assert (problem.kind, problem.row) == (PROBLEM_ROW_TOO_LONG, 4)
        assert "Barsetshire" not in problem.message


class TestPreview:
    def test_says_what_would_happen_and_stores_nothing(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_invited(uow, assembly, "12 HIGH STREET", "ANYTOWN")
        add_invited(uow, assembly, "1 OLD ROAD")
        content = "Postcode,Address\n" + INVITE_CSV + INVITE_CSV + ",NO POSTCODE HOUSE\nAB1 2CD\n"

        preview = preview_invited_addresses(uow, user.id, assembly.id, content)

        report = preview.report
        assert (report.stored, report.added, report.removed, report.unchanged) == (4, 3, 1, 1)
        assert (report.heading_skipped, report.duplicates) == (True, 3)
        assert (report.rows_without_lines, report.rows_without_postcode, report.distinct_postcodes) == (1, 1, 2)
        assert preview.sample_rows[0] == ["AB1 2CD", "12 HIGH STREET", "ANYTOWN"]
        assert len(preview.sample_rows) == 4
        assert uow.invited_addresses.count_for_assembly(assembly.id) == 2

    def test_shows_only_the_first_few_rows(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        content = "".join(f"AB1 2CD,{number} HIGH STREET\n" for number in range(1, 30))
        preview = preview_invited_addresses(uow, user.id, assembly.id, content)
        assert len(preview.sample_rows) == invited_address_service.PREVIEW_ROWS

    def test_needs_the_manage_permission(self, uow):
        assembly = add_project(uow)
        caller = add_member(uow, assembly, AssemblyRole.CONFIRMATION_CALLER)
        with pytest.raises(InsufficientPermissions):
            preview_invited_addresses(uow, caller.id, assembly.id, INVITE_CSV)


class TestReplace:
    def test_the_first_upload_stores_every_row(self, uow):
        user, assembly = add_admin(uow), add_project(uow)

        result = replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)

        assert (result.report.stored, result.report.added, result.report.removed) == (3, 3, 0)
        assert result.recheck is None
        assert uow.invited_addresses.count_for_assembly(assembly.id) == 3
        assert not was_recorded(uow, events.RespondentsChanged, assembly.id)
        assert uow.invited_address_locks == [(assembly.id, False)]

    def test_an_address_stored_twice_is_kept_once(self, uow):
        """Two uploads at the same moment can each add the same rows; the next upload puts it right."""
        user, assembly = add_admin(uow), add_project(uow)
        first = add_invited(uow, assembly, "12 HIGH STREET", "ANYTOWN")
        twin = add_invited(uow, assembly, "12 High Street", "Anytown")

        result = replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)

        assert (result.report.added, result.report.removed, result.report.unchanged) == (2, 1, 1)
        assert uow.invited_addresses.count_for_assembly(assembly.id) == 3
        kept = {first.id, twin.id} & {a.id for a in uow.invited_addresses.list_for_assembly(assembly.id)}
        assert len(kept) == 1

    def test_an_address_in_both_keeps_its_id_so_matches_survive(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        kept = add_invited(uow, assembly, "12 High Street", "Anytown")
        dropped = add_invited(uow, assembly, "1 OLD ROAD")
        stays = add_respondent(uow, assembly, "12 High St", address_check_matched_id=kept.id)
        loses = add_respondent(uow, assembly, "1 Old Rd", address_check_matched_id=dropped.id)

        result = replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)

        assert (result.report.added, result.report.removed, result.report.unchanged) == (2, 1, 1)
        assert uow.invited_addresses.get(kept.id) is not None
        assert uow.invited_addresses.get(dropped.id) is None
        assert stays.address_check_matched_id == kept.id
        assert loses.address_check_matched_id is None

    def test_the_same_file_again_changes_nothing(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)
        ids = {address.id for address in uow.invited_addresses.list_for_assembly(assembly.id)}

        result = replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)

        assert (result.report.added, result.report.removed, result.report.unchanged) == (0, 0, 3)
        assert {address.id for address in uow.invited_addresses.list_for_assembly(assembly.id)} == ids

    def test_a_refused_file_leaves_the_list_alone(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_invited(uow, assembly, "12 HIGH STREET")
        with pytest.raises(TabularDataError):
            replace_invited_addresses(uow, user.id, assembly.id, "")
        assert uow.invited_addresses.count_for_assembly(assembly.id) == 1

    def test_another_projects_list_is_untouched(self, uow):
        user, assembly, other = add_admin(uow), add_project(uow), add_project(uow)
        add_invited(uow, other, "1 OLD ROAD")
        replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)
        assert uow.invited_addresses.count_for_assembly(other.id) == 1

    def test_with_the_check_on_everyone_is_rechecked(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly, enabled=True)
        waiting = add_respondent(uow, assembly, "14 High St", address_check_calc=AddressCheckCalc.CHECK)
        refused = add_respondent(
            uow,
            assembly,
            "12 High St",
            address_check_calc=AddressCheckCalc.CHECK,
            address_check_decision=AddressCheckDecision.BAD,
        )

        result = replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)

        assert (result.recheck.total, result.recheck.ok, result.recheck.bad_decisions_cleared) == (2, 2, 1)
        assert waiting.address_check is AddressCheckState.OK
        assert refused.address_check is AddressCheckState.OK
        assert refused.comments[0].author_id == user.id
        assert was_recorded(uow, events.RespondentsChanged, assembly.id)

    def test_with_the_check_off_nobody_is_rechecked(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly, enabled=False)
        respondent = add_respondent(uow, assembly, "14 High St")

        result = replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)

        assert result.recheck is None
        assert respondent.address_check is AddressCheckState.NOT_CHECKED

    def test_needs_the_manage_permission(self, uow):
        assembly = add_project(uow)
        reader = add_member(uow, assembly, AssemblyRole.READ_ONLY)
        with pytest.raises(InsufficientPermissions):
            replace_invited_addresses(uow, reader.id, assembly.id, INVITE_CSV)

    def test_refused_on_an_archived_project(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        assembly.archive()
        with pytest.raises(ProjectArchived):
            replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)


class TestDownload:
    def test_gives_the_list_back_in_the_upload_format_in_order(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        replace_invited_addresses(
            uow, user.id, assembly.id, "ZZ9 9ZZ,15 VICTORIA ROAD\nAB1 2CD,14 HIGH STREET\nAB1 2CD,12 HIGH STREET\n"
        )

        assert invited_addresses_table(uow, user.id, assembly.id) == [
            ["AB1 2CD", "12 HIGH STREET"],
            ["AB1 2CD", "14 HIGH STREET"],
            ["ZZ9 9ZZ", "15 VICTORIA ROAD"],
        ]

    def test_what_is_downloaded_uploads_again_unchanged(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        replace_invited_addresses(uow, user.id, assembly.id, INVITE_CSV)
        content = "".join(",".join(row) + "\n" for row in invited_addresses_table(uow, user.id, assembly.id))

        result = replace_invited_addresses(uow, user.id, assembly.id, content)

        assert (result.report.added, result.report.removed, result.report.unchanged) == (0, 0, 3)

    def test_still_allowed_on_an_archived_project(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_invited(uow, assembly, "12 HIGH STREET")
        assembly.archive()
        assert len(invited_addresses_table(uow, user.id, assembly.id)) == 1

    @pytest.mark.parametrize("role", [AssemblyRole.CONFIRMATION_CALLER, AssemblyRole.READ_ONLY])
    def test_needs_the_export_permission(self, uow, role):
        assembly = add_project(uow)
        member = add_member(uow, assembly, role)
        with pytest.raises(InsufficientPermissions):
            invited_addresses_table(uow, member.id, assembly.id)


class TestDelete:
    def test_deletes_the_list_switches_the_check_off_and_keeps_the_results(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly, enabled=True)
        invited = add_invited(uow, assembly, "12 HIGH STREET")
        add_invited(uow, assembly, "14 HIGH STREET")
        respondent = add_respondent(
            uow, assembly, "12 High St", address_check_calc=AddressCheckCalc.OK, address_check_matched_id=invited.id
        )

        assert delete_invited_addresses(uow, user.id, assembly.id) == 2
        assert uow.invited_address_locks == [(assembly.id, False)]

        assert uow.invited_addresses.count_for_assembly(assembly.id) == 0
        assert assembly.address_check.enabled is False
        assert assembly.address_check.is_configured()
        assert respondent.address_check_calc is AddressCheckCalc.OK
        assert respondent.address_check_matched_id is None
        assert was_recorded(uow, events.RespondentsChanged, assembly.id)

    def test_with_the_check_already_off_no_respondent_has_changed(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_invited(uow, assembly, "12 HIGH STREET")
        assert delete_invited_addresses(uow, user.id, assembly.id) == 1
        assert not was_recorded(uow, events.RespondentsChanged, assembly.id)

    def test_still_allowed_on_an_archived_project(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_invited(uow, assembly, "12 HIGH STREET")
        assembly.archive()
        assert delete_invited_addresses(uow, user.id, assembly.id) == 1

    def test_needs_the_delete_permission(self, uow):
        assembly = add_project(uow)
        caller = add_member(uow, assembly, AssemblyRole.CONFIRMATION_CALLER)
        with pytest.raises(InsufficientPermissions):
            delete_invited_addresses(uow, caller.id, assembly.id)
