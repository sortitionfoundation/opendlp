"""ABOUTME: Unit tests for the respondent export service
ABOUTME: Covers table building, status-filter resolution and the export orchestration"""

import csv
import uuid
from datetime import UTC, datetime
from io import StringIO

import pytest

from opendlp.adapters.tabular_export import CsvExportTarget, ExportTargetError
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.assembly_csv import AssemblyCSV
from opendlp.domain.registration_page import RegistrationPage
from opendlp.domain.respondent_field_schema import DerivationType, RespondentFieldDefinition
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User
from opendlp.domain.value_objects import (
    GlobalRole,
    RespondentSourceType,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    InsufficientPermissions,
    InvalidSelection,
    UserNotFoundError,
)
from opendlp.service_layer.respondent_export_service import (
    STATUS_FILTER_ALL,
    STATUS_FILTER_SELECTED_OR_CONFIRMED,
    build_respondent_table,
    disable_auto_export,
    export_respondents,
    export_respondents_to_gsheet,
    get_respondent_gsheet_config,
    resolve_status_filter,
    respondent_view_url,
)
from tests.fakes import FakeGSheetExportTarget, FakeUnitOfWork


def _parse_export(target: CsvExportTarget) -> list[dict[str, str]]:
    content = target.getvalue().lstrip("﻿")
    return list(csv.DictReader(StringIO(content)))


class TestResolveStatusFilter:
    def test_empty_means_all(self):
        assert resolve_status_filter("") is None

    def test_all_token_means_all(self):
        assert resolve_status_filter(STATUS_FILTER_ALL) is None

    def test_selected_or_confirmed(self):
        assert resolve_status_filter(STATUS_FILTER_SELECTED_OR_CONFIRMED) == [
            RespondentStatus.SELECTED,
            RespondentStatus.CONFIRMED,
        ]

    def test_single_status(self):
        assert resolve_status_filter("POOL") == [RespondentStatus.POOL]

    def test_deleted_can_be_chosen_explicitly(self):
        """So an organiser can list who to erase from copies held outside OpenDLP."""
        assert resolve_status_filter("DELETED") == [RespondentStatus.DELETED]

    def test_invalid_value_is_rejected(self):
        with pytest.raises(InvalidSelection):
            resolve_status_filter("not-a-status")


def _field(field_key: str, *, is_fixed: bool = False, is_derived: bool = False) -> RespondentFieldDefinition:
    return RespondentFieldDefinition(
        assembly_id=uuid.uuid4(),
        field_key=field_key,
        label=field_key.replace("_", " ").title(),
        sort_order=10,
        is_fixed=is_fixed,
        is_derived=is_derived,
        derived_from=["age_range"] if is_derived else None,
        derivation_type=DerivationType.SMALL_MAPPING if is_derived else None,
        derivation_config={"mapping": {}, "fallback": "UNKNOWN"} if is_derived else None,
    )


class TestBuildRespondentTable:
    def test_id_column_header_and_value(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1")
        table = build_respondent_table([respondent], [], id_column_header="nationbuilder_id")

        assert table.headers[0] == "nationbuilder_id"
        assert table.rows[0][0] == "R1"

    def test_schema_fields_in_order_fixed_and_attributes_and_derived(self):
        schema = [
            _field("email", is_fixed=True),
            _field("age_range"),
            _field("eligible", is_fixed=True),
            _field("derived_field", is_derived=True),
        ]
        respondent = Respondent(
            assembly_id=uuid.uuid4(),
            external_id="R1",
            email="alice@example.com",
            eligible=True,
            attributes={"age_range": "30-40", "derived_field": "middle"},
        )

        table = build_respondent_table([respondent], schema, id_column_header="external_id")

        assert table.headers[:5] == ["external_id", "email", "age_range", "eligible", "derived_field"]
        assert table.rows[0][:5] == ["R1", "alice@example.com", "30-40", "true", "middle"]

    def test_leftover_attribute_keys_appended_sorted(self):
        schema = [_field("age_range")]
        respondent = Respondent(
            assembly_id=uuid.uuid4(),
            external_id="R1",
            attributes={"age_range": "30-40", "zeta": "z", "alpha": "a"},
        )

        table = build_respondent_table([respondent], schema, id_column_header="external_id")

        # external_id, age_range (schema), then leftover alpha, zeta sorted, then internal cols
        assert table.headers[:4] == ["external_id", "age_range", "alpha", "zeta"]
        assert table.rows[0][:4] == ["R1", "30-40", "a", "z"]

    def test_internal_columns_appended_last(self):
        run_id = uuid.uuid4()
        created = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        updated = datetime(2026, 6, 7, 8, 9, 10, tzinfo=UTC)
        respondent = Respondent(
            assembly_id=uuid.uuid4(),
            external_id="R1",
            selection_status=RespondentStatus.SELECTED,
            selection_run_id=run_id,
            source_type=RespondentSourceType.CSV_IMPORT,
            created_at=created,
            updated_at=updated,
        )

        table = build_respondent_table([respondent], [], id_column_header="external_id")

        assert table.headers[-8:-1] == [
            "selection_status",
            "source_type",
            "registration_page",
            "selection_run_id",
            "selection_round",
            "created_at",
            "updated_at",
        ]
        assert table.rows[0][-8:-1] == [
            "SELECTED",
            "CSV_IMPORT",
            "",
            str(run_id),
            "Unknown selection",
            created.isoformat(),
            updated.isoformat(),
        ]

    def test_bool_and_none_serialisation(self):
        schema = [
            _field("eligible", is_fixed=True),
            _field("can_attend", is_fixed=True),
            _field("consent", is_fixed=True),
            _field("stay_on_db", is_fixed=True),
        ]
        respondent = Respondent(
            assembly_id=uuid.uuid4(),
            external_id="R1",
            eligible=True,
            can_attend=False,
            consent=None,
            stay_on_db=None,
        )

        table = build_respondent_table([respondent], schema, id_column_header="external_id")

        assert table.rows[0][1:5] == ["true", "false", "", ""]

    def test_missing_attribute_value_is_blank(self):
        schema = [_field("age_range")]
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", attributes={})

        table = build_respondent_table([respondent], schema, id_column_header="external_id")

        assert table.headers[1] == "age_range"
        assert table.rows[0][1] == ""

    def test_empty_selection_run_id_is_blank(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", selection_run_id=None)
        table = build_respondent_table([respondent], [], id_column_header="external_id")
        run_id_index = table.headers.index("selection_run_id")
        assert table.rows[0][run_id_index] == ""

    def test_selection_round_is_the_run_name(self):
        run_id = uuid.uuid4()
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", selection_run_id=run_id)

        table = build_respondent_table(
            [respondent], [], id_column_header="external_id", round_names={run_id: "Replacement selection (round 3)"}
        )

        assert table.rows[0][table.headers.index("selection_round")] == "Replacement selection (round 3)"

    def test_selection_round_is_blank_without_a_run(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", selection_run_id=None)

        table = build_respondent_table([respondent], [], id_column_header="external_id", round_names={})

        assert table.rows[0][table.headers.index("selection_round")] == ""

    def test_registration_page_is_the_page_slug(self):
        page_id = uuid.uuid4()
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", registration_page_id=page_id)

        table = build_respondent_table(
            [respondent], [], id_column_header="external_id", page_slugs={page_id: "spring-sign-up"}
        )

        assert table.rows[0][table.headers.index("registration_page")] == "spring-sign-up"

    def test_registration_page_is_blank_without_a_page(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", registration_page_id=None)

        table = build_respondent_table(
            [respondent], [], id_column_header="external_id", page_slugs={uuid.uuid4(): "spring-sign-up"}
        )

        assert table.rows[0][table.headers.index("registration_page")] == ""

    def test_registration_page_is_blank_for_an_unknown_page(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1", registration_page_id=uuid.uuid4())

        table = build_respondent_table([respondent], [], id_column_header="external_id")

        assert table.rows[0][table.headers.index("registration_page")] == ""

    def test_row_length_matches_headers(self):
        schema = [_field("email", is_fixed=True), _field("age_range")]
        respondent = Respondent(
            assembly_id=uuid.uuid4(),
            external_id="R1",
            email="a@b.com",
            attributes={"age_range": "30-40", "extra": "e"},
        )
        table = build_respondent_table([respondent], schema, id_column_header="external_id")
        assert all(len(row) == len(table.headers) for row in table.rows)

    def test_rows_preserve_input_order(self):
        first = Respondent(assembly_id=uuid.uuid4(), external_id="R1")
        second = Respondent(assembly_id=uuid.uuid4(), external_id="R2")
        third = Respondent(assembly_id=uuid.uuid4(), external_id="R3")

        table = build_respondent_table([first, second, third], [], id_column_header="external_id")

        assert [row[0] for row in table.rows] == ["R1", "R2", "R3"]

    def test_view_url_is_the_last_column(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1")

        table = build_respondent_table(
            [respondent], [], id_column_header="external_id", application_url="https://opendlp.example.org"
        )

        assert table.headers[-1] == "view_url"
        assert table.rows[0][-1] == (
            f"https://opendlp.example.org/backoffice/project/{respondent.assembly_id}/respondents/{respondent.id}"
        )

    def test_view_url_is_blank_without_an_application_url(self):
        respondent = Respondent(assembly_id=uuid.uuid4(), external_id="R1")

        table = build_respondent_table([respondent], [], id_column_header="external_id")

        assert table.headers[-1] == "view_url"
        assert table.rows[0][-1] == ""


class TestRespondentViewUrl:
    def test_builds_absolute_url(self):
        assembly_id = uuid.uuid4()
        respondent_id = uuid.uuid4()

        url = respondent_view_url("https://opendlp.example.org", assembly_id, respondent_id)

        assert url == f"https://opendlp.example.org/backoffice/project/{assembly_id}/respondents/{respondent_id}"

    def test_empty_application_url_gives_empty_string(self):
        assert respondent_view_url("", uuid.uuid4(), uuid.uuid4()) == ""


def _seed(uow: FakeUnitOfWork, *, global_role: GlobalRole = GlobalRole.ADMIN) -> tuple[User, Assembly]:
    user = User(email="admin@example.com", global_role=global_role, password_hash="hash")
    uow.users.add(user)
    assembly = Assembly(title="Test Assembly")
    uow.assemblies.add(assembly)
    return user, assembly


def _add_respondent(uow: FakeUnitOfWork, assembly: Assembly, external_id: str, status: RespondentStatus) -> None:
    uow.respondents.add(Respondent(assembly_id=assembly.id, external_id=external_id, selection_status=status))


class TestExportRespondents:
    def test_rows_ordered_oldest_first(self, uow):
        user, assembly = _seed(uow)
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R-new", created_at=datetime(2026, 3, 1, tzinfo=UTC))
        )
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R-old", created_at=datetime(2026, 1, 1, tzinfo=UTC))
        )
        uow.respondents.add(
            Respondent(assembly_id=assembly.id, external_id="R-mid", created_at=datetime(2026, 2, 1, tzinfo=UTC))
        )

        target = CsvExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=None, target=target)

        assert [row["external_id"] for row in _parse_export(target)] == ["R-old", "R-mid", "R-new"]

    def test_registration_page_column_has_the_current_slug(self, uow):
        user, assembly = _seed(uow)
        page = RegistrationPage(assembly_id=assembly.id, url_slug="first-slug")
        uow.registration_pages.add(page)
        page.update_slugs(url_slug="renamed-slug")
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="R-page", registration_page_id=page.id))
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="R-csv"))

        target = CsvExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=None, target=target)

        by_id = {row["external_id"]: row for row in _parse_export(target)}
        assert by_id["R-page"]["registration_page"] == "renamed-slug"
        assert by_id["R-csv"]["registration_page"] == ""

    def test_raises_when_user_missing(self, uow):
        _, assembly = _seed(uow)
        with pytest.raises(UserNotFoundError):
            export_respondents(uow, uuid.uuid4(), assembly.id, status_filter=None, target=CsvExportTarget())

    def test_raises_when_assembly_missing(self, uow):
        user, _ = _seed(uow)
        with pytest.raises(AssemblyNotFoundError):
            export_respondents(uow, user.id, uuid.uuid4(), status_filter=None, target=CsvExportTarget())

    def test_requires_manage_permission(self, uow):
        user, assembly = _seed(uow, global_role=GlobalRole.USER)
        with pytest.raises(InsufficientPermissions):
            export_respondents(uow, user.id, assembly.id, status_filter=None, target=CsvExportTarget())

    def test_all_exports_every_non_deleted_respondent(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R-pool", RespondentStatus.POOL)
        _add_respondent(uow, assembly, "R-selected", RespondentStatus.SELECTED)
        _add_respondent(uow, assembly, "R-deleted", RespondentStatus.DELETED)

        target = CsvExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=None, target=target)

        ids = {row["external_id"] for row in _parse_export(target)}
        assert ids == {"R-pool", "R-selected"}

    def test_deleted_filter_exports_deleted_ids_with_blank_details(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R-pool", RespondentStatus.POOL)
        gone = Respondent(assembly_id=assembly.id, external_id="R-deleted", attributes={"name": "Gone Person"})
        gone.delete_personal_data(author_id=user.id, comment="Asked to be forgotten")
        uow.respondents.add(gone)

        target = CsvExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=[RespondentStatus.DELETED], target=target)

        rows = _parse_export(target)
        assert [row["external_id"] for row in rows] == ["R-deleted"]
        assert rows[0]["selection_status"] == "DELETED"
        assert rows[0]["name"] == ""

    def test_single_status_filter(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R-pool", RespondentStatus.POOL)
        _add_respondent(uow, assembly, "R-selected", RespondentStatus.SELECTED)

        target = CsvExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=[RespondentStatus.SELECTED], target=target)

        ids = {row["external_id"] for row in _parse_export(target)}
        assert ids == {"R-selected"}

    def test_selected_or_confirmed_filter(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R-pool", RespondentStatus.POOL)
        _add_respondent(uow, assembly, "R-selected", RespondentStatus.SELECTED)
        _add_respondent(uow, assembly, "R-confirmed", RespondentStatus.CONFIRMED)

        target = CsvExportTarget()
        export_respondents(
            uow,
            user.id,
            assembly.id,
            status_filter=[RespondentStatus.SELECTED, RespondentStatus.CONFIRMED],
            target=target,
        )

        ids = {row["external_id"] for row in _parse_export(target)}
        assert ids == {"R-selected", "R-confirmed"}

    def test_round_filter_exports_only_that_rounds_respondents_with_its_name(self, uow):
        user, assembly = _seed(uow)
        initial = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            created_at=datetime(2026, 3, 1, tzinfo=UTC),
        )
        replacement = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
            created_at=datetime(2026, 3, 8, tzinfo=UTC),
        )
        uow.selection_run_records.add(initial)
        uow.selection_run_records.add(replacement)
        for external_id, run in [("R-initial", initial), ("R-replacement", replacement)]:
            uow.respondents.add(
                Respondent(
                    assembly_id=assembly.id,
                    external_id=external_id,
                    selection_status=RespondentStatus.SELECTED,
                    selection_run_id=run.task_id,
                )
            )

        target = CsvExportTarget()
        export_respondents(
            uow, user.id, assembly.id, status_filter=None, target=target, selection_run_id=replacement.task_id
        )

        rows = _parse_export(target)
        assert [row["external_id"] for row in rows] == ["R-replacement"]
        assert rows[0]["selection_round"] == "Replacement selection (round 1)"

    def test_uses_configured_id_column_header(self, uow):
        user, assembly = _seed(uow)
        assembly.csv = AssemblyCSV(assembly_id=assembly.id, csv_id_column="nationbuilder_id")
        _add_respondent(uow, assembly, "R1", RespondentStatus.POOL)

        target = CsvExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=None, target=target)

        rows = _parse_export(target)
        assert "nationbuilder_id" in rows[0]
        assert rows[0]["nationbuilder_id"] == "R1"


class TestExportToGSheetTarget:
    def test_records_single_write_with_table(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R1", RespondentStatus.POOL)
        _add_respondent(uow, assembly, "R2", RespondentStatus.SELECTED)

        target = FakeGSheetExportTarget()
        export_respondents(uow, user.id, assembly.id, status_filter=None, target=target, sheet_title="Respondents")

        assert len(target.writes) == 1
        title, table = target.writes[0]
        assert title == "Respondents"
        assert table.headers[0] == "external_id"
        exported_ids = {row[0] for row in table.rows}
        assert exported_ids == {"R1", "R2"}


_SHEET_URL = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit"


class TestExportRespondentsToGSheet:
    def test_writes_and_saves_config(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R1", RespondentStatus.SELECTED)

        target = FakeGSheetExportTarget()
        export_respondents_to_gsheet(
            uow,
            user.id,
            assembly.id,
            status_filter=[RespondentStatus.SELECTED],
            spreadsheet_url=_SHEET_URL,
            worksheet_name="Export tab",
            target=target,
        )

        assert len(target.writes) == 1
        title, table = target.writes[0]
        assert title == "Export tab"
        assert {row[0] for row in table.rows} == {"R1"}

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.url == _SHEET_URL
        assert saved.worksheet_name == "Export tab"

    def test_saves_title_and_worksheet_url_from_target(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R1", RespondentStatus.SELECTED)

        target = FakeGSheetExportTarget(
            result_url="https://docs.google.com/spreadsheets/d/abc#gid=42",
            result_title="Assembly Data",
        )
        export_respondents_to_gsheet(
            uow,
            user.id,
            assembly.id,
            status_filter=None,
            spreadsheet_url=_SHEET_URL,
            worksheet_name="Export tab",
            target=target,
        )

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.spreadsheet_title == "Assembly Data"
        assert saved.worksheet_url == "https://docs.google.com/spreadsheets/d/abc#gid=42"

    def test_updates_existing_config(self, uow):
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R1", RespondentStatus.POOL)

        export_respondents_to_gsheet(
            uow,
            user.id,
            assembly.id,
            status_filter=None,
            spreadsheet_url=_SHEET_URL,
            worksheet_name="First",
            target=FakeGSheetExportTarget(),
        )
        export_respondents_to_gsheet(
            uow,
            user.id,
            assembly.id,
            status_filter=None,
            spreadsheet_url=_SHEET_URL,
            worksheet_name="Second",
            target=FakeGSheetExportTarget(),
        )

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.worksheet_name == "Second"
        # Still one config row for the assembly.
        assert len(list(uow.assembly_export_gsheets.all())) == 1

    def test_get_config_returns_none_when_unset(self, uow):
        user, assembly = _seed(uow)
        assert get_respondent_gsheet_config(uow, user.id, assembly.id) is None

    def test_auto_export_is_off_by_default(self, uow):
        """A plain export saves the config with auto-export off."""
        user, assembly = _seed(uow)
        _export(uow, user, assembly)

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.auto_export is False
        assert saved.auto_export_status_filter == ""

    def test_enables_auto_export_with_the_status_filter_token(self, uow):
        """Ticking the box saves the flag and the filter token the background export will use."""
        user, assembly = _seed(uow)
        _export(uow, user, assembly, auto_export=True, auto_export_status_filter="selected_or_confirmed")

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.auto_export is True
        assert saved.auto_export_status_filter == "selected_or_confirmed"

    def test_auto_export_cannot_be_narrowed_to_a_round(self, uow):
        """The automatic export rewrites the tab with every round, so it takes no round filter."""
        user, assembly = _seed(uow)

        with pytest.raises(InvalidSelection):
            export_respondents_to_gsheet(
                uow,
                user.id,
                assembly.id,
                status_filter=None,
                spreadsheet_url=_SHEET_URL,
                worksheet_name="Export tab",
                target=FakeGSheetExportTarget(),
                auto_export=True,
                selection_run_id=uuid.uuid4(),
            )

        assert get_respondent_gsheet_config(uow, user.id, assembly.id) is None

    def test_unticked_export_switches_auto_export_off(self, uow):
        """The checkbox is the truth on every Google Sheets export."""
        user, assembly = _seed(uow)
        _export(uow, user, assembly, auto_export=True, auto_export_status_filter="POOL")
        _export(uow, user, assembly)

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.auto_export is False
        assert saved.auto_export_status_filter == ""

    def test_failed_write_does_not_enable_auto_export(self, uow):
        """The initial export must succeed: a target that raises leaves auto-export off."""
        user, assembly = _seed(uow)
        _add_respondent(uow, assembly, "R1", RespondentStatus.POOL)

        with pytest.raises(ExportTargetError):
            export_respondents_to_gsheet(
                uow,
                user.id,
                assembly.id,
                status_filter=None,
                spreadsheet_url=_SHEET_URL,
                worksheet_name="Tab",
                target=FakeGSheetExportTarget(error=ExportTargetError("not shared")),
                auto_export=True,
            )

        assert get_respondent_gsheet_config(uow, user.id, assembly.id) is None


def _export(
    uow: FakeUnitOfWork,
    user: User,
    assembly: Assembly,
    *,
    auto_export: bool = False,
    auto_export_status_filter: str = "",
) -> None:
    export_respondents_to_gsheet(
        uow,
        user.id,
        assembly.id,
        status_filter=None,
        spreadsheet_url=_SHEET_URL,
        worksheet_name="Tab",
        target=FakeGSheetExportTarget(),
        auto_export=auto_export,
        auto_export_status_filter=auto_export_status_filter,
    )


class TestDisableAutoExport:
    def test_clears_the_flag_and_nothing_else(self, uow):
        """Stopping auto-export keeps the URL, tab and last-export link for the next manual export."""
        user, assembly = _seed(uow)
        _export(uow, user, assembly, auto_export=True, auto_export_status_filter="POOL")

        disable_auto_export(uow, user.id, assembly.id)

        saved = get_respondent_gsheet_config(uow, user.id, assembly.id)
        assert saved is not None
        assert saved.auto_export is False
        assert saved.url == _SHEET_URL
        assert saved.worksheet_name == "Tab"

    def test_no_config_is_a_no_op(self, uow):
        user, assembly = _seed(uow)
        disable_auto_export(uow, user.id, assembly.id)
        assert get_respondent_gsheet_config(uow, user.id, assembly.id) is None

    def test_requires_manage_permission(self, uow):
        user, assembly = _seed(uow, global_role=GlobalRole.USER)
        with pytest.raises(InsufficientPermissions):
            disable_auto_export(uow, user.id, assembly.id)
