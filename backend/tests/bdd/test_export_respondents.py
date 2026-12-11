"""ABOUTME: BDD tests for exporting respondents to CSV via the export modal
ABOUTME: Drives the full UI stack with Playwright, capturing the CSV download"""

import csv
import io
import pathlib
import uuid
from datetime import UTC, datetime

from playwright.sync_api import Page, expect
from pytest_bdd import given, parsers, scenarios, then, when

from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.assembly_export_gsheet import AssemblyExportGSheet
from opendlp.domain.value_objects import GSheetExportKind, SelectionRunStatus, SelectionTaskType
from opendlp.service_layer.assembly_service import update_csv_config
from opendlp.service_layer.respondent_service import import_respondents_from_csv
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork

from .config import PLAYWRIGHT_TIMEOUT, Urls

scenarios("../../features/export-respondents.feature")


@given(
    parsers.parse('there is an assembly with respondents ready to export called "{title}"'),
    target_fixture="export_assembly_id",
)
def assembly_ready_to_export(title: str, assembly_creator, admin_user, test_database) -> str:
    assembly = assembly_creator(title, number_to_select=20)

    csv_content = "external_id,first_name,consent,eligible\nR001,Alice,true,true\nR002,Bob,true,true\n"
    uow = SqlAlchemyUnitOfWork(test_database)
    with uow:
        import_respondents_from_csv(uow, admin_user.id, assembly.id, csv_content, replace_existing=True)
        # Set the CSV config so the respondents page shows the CSV data source (and the Export button).
        update_csv_config(uow, admin_user.id, assembly.id, csv_id_column="external_id")
    return str(assembly.id)


@given(parsers.parse('the respondents of "{title}" are automatically exported to Google Sheets'))
def auto_export_enabled(title: str, export_assembly_id: str, test_database) -> None:
    """Seed the saved export config directly: the BDD server cannot reach a real Google Sheet."""
    with SqlAlchemyUnitOfWork(test_database) as uow:
        uow.assembly_export_gsheets.add(
            AssemblyExportGSheet(
                assembly_id=uuid.UUID(export_assembly_id),
                export_kind=GSheetExportKind.RESPONDENTS,
                url="https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit",
                worksheet_name="Respondents",
                spreadsheet_title="Auto Export Demo Data",
                worksheet_url="https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit#gid=1",
                auto_export=True,
            )
        )


@given("I am signed in as an admin user")
def admin_signed_in(admin_logged_in_page: Page) -> None:
    """The ``admin_logged_in_page`` fixture handles the sign-in."""


@when(parsers.parse('I open the respondents page for "{title}"'))
def open_respondents_page(admin_logged_in_page: Page, title: str, export_assembly_id: str) -> None:
    admin_logged_in_page.goto(f"{Urls.base}/backoffice/project/{export_assembly_id}/respondents?source=csv")
    admin_logged_in_page.wait_for_load_state("networkidle")


@when("I open the export modal")
def open_export_modal(admin_logged_in_page: Page) -> None:
    admin_logged_in_page.get_by_role("button", name="Export").first.click()
    expect(admin_logged_in_page.locator("#export-modal-container select#export-status")).to_be_visible()


@then("a CSV download starts when I run the export", target_fixture="downloaded_csv")
def run_export_download(admin_logged_in_page: Page) -> str:
    with admin_logged_in_page.expect_download() as download_info:
        admin_logged_in_page.locator("#export-modal-container button[type=submit]").click()
    download = download_info.value
    path = download.path()
    return pathlib.Path(path).read_text(encoding="utf-8")


@then("the downloaded CSV contains the respondent ids")
def csv_contains_ids(downloaded_csv: str) -> None:
    assert "R001" in downloaded_csv
    assert "R002" in downloaded_csv
    assert "selection_status" in downloaded_csv


@when("I dismiss the export modal with the Cancel button")
def dismiss_export_modal(admin_logged_in_page: Page) -> None:
    admin_logged_in_page.get_by_role("button", name="Cancel").click()


@when("I press Escape")
def press_escape(admin_logged_in_page: Page) -> None:
    admin_logged_in_page.keyboard.press("Escape")


@then("the export modal is no longer visible")
def export_modal_hidden(admin_logged_in_page: Page) -> None:
    # close() flips isOpen to false, so the modal panel (and its status select) hides.
    expect(admin_logged_in_page.locator("#export-modal-container select#export-status")).not_to_be_visible()


@then("keyboard focus should be inside the export modal")
def focus_inside_export_modal(admin_logged_in_page: Page) -> None:
    focused = admin_logged_in_page.locator("#export-modal-container [role='dialog'] :focus")
    expect(focused).to_have_count(1, timeout=PLAYWRIGHT_TIMEOUT)


@then("keyboard focus should be on the Export button")
def focus_on_export_button(admin_logged_in_page: Page) -> None:
    expect(admin_logged_in_page.locator('[data-focus-id="respondents-export"]')).to_be_focused(
        timeout=PLAYWRIGHT_TIMEOUT
    )


def _inert_siblings(page: Page) -> int:
    return page.evaluate(
        "Array.from(document.getElementById('export-modal-container').parentElement.children)"
        ".filter((el) => el.hasAttribute('data-inert-by-fragment-dialog')).length"
    )


@then("the page behind the export modal should be out of reach")
def page_behind_is_inert(admin_logged_in_page: Page) -> None:
    assert _inert_siblings(admin_logged_in_page) > 0


@then("the page behind the export modal should be back in reach")
def page_behind_is_back(admin_logged_in_page: Page) -> None:
    assert _inert_siblings(admin_logged_in_page) == 0


@then("the page says the respondents are automatically exported")
def page_says_auto_exported(admin_logged_in_page: Page) -> None:
    expect(admin_logged_in_page.get_by_text("Automatically exported to Google Sheets")).to_be_visible(
        timeout=PLAYWRIGHT_TIMEOUT
    )


@when("I press the button to stop the automatic export")
def press_stop_auto_export(admin_logged_in_page: Page) -> None:
    admin_logged_in_page.get_by_role("button", name="Stop automatic export").click()


@then("the page says the automatic export has stopped")
def page_says_stopped(admin_logged_in_page: Page) -> None:
    expect(admin_logged_in_page.get_by_text("Automatic export stopped")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then("the page no longer offers to stop the automatic export")
def stop_button_gone(admin_logged_in_page: Page) -> None:
    expect(admin_logged_in_page.get_by_role("button", name="Stop automatic export")).to_have_count(0)
    expect(admin_logged_in_page.get_by_text("Automatically exported")).to_have_count(0)
    expect(admin_logged_in_page.get_by_text("Exported to Google Sheets")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@given(
    parsers.parse('there is an assembly with an initial selection and a replacement round called "{title}"'),
    target_fixture="export_assembly_id",
)
def assembly_with_rounds(title: str, assembly_creator, admin_user, test_database) -> str:
    """R001 and R002 picked by the initial selection, R003 by the first replacement round, R004 in the pool."""
    assembly = assembly_creator(title, number_to_select=2)
    csv_content = (
        "external_id,first_name,consent,eligible\n"
        "R001,Alice,true,true\nR002,Bob,true,true\nR003,Carol,true,true\nR004,Dan,true,true\n"
    )
    uow = SqlAlchemyUnitOfWork(test_database)
    with uow:
        import_respondents_from_csv(uow, admin_user.id, assembly.id, csv_content, replace_existing=True)
        update_csv_config(uow, admin_user.id, assembly.id, csv_id_column="external_id")
    for task_type, created_at, external_ids in [
        (SelectionTaskType.SELECT_FROM_DB, datetime(2026, 3, 1, tzinfo=UTC), ["R001", "R002"]),
        (SelectionTaskType.SELECT_REPLACEMENT_FROM_DB, datetime(2026, 3, 8, tzinfo=UTC), ["R003"]),
    ]:
        with SqlAlchemyUnitOfWork(test_database) as uow:
            run = SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=uuid.uuid4(),
                status=SelectionRunStatus.COMPLETED,
                task_type=task_type,
                user_id=admin_user.id,
                created_at=created_at,
            )
            uow.selection_run_records.add(run)
            uow.flush()
            uow.respondents.bulk_mark_as_selected(assembly.id, external_ids, run.task_id, admin_user.id)
            uow.commit()
    return str(assembly.id)


def _row_text(page: Page, external_id: str) -> str:
    return page.locator("tr", has_text=external_id).inner_text()


@then("each row says which selection picked the respondent")
def rows_name_their_round(admin_logged_in_page: Page) -> None:
    expect(admin_logged_in_page.get_by_role("columnheader", name="Selected in")).to_be_visible()
    assert "Initial selection" in _row_text(admin_logged_in_page, "R001")
    assert "Replacement selection (round 1)" in _row_text(admin_logged_in_page, "R003")
    assert "—" in _row_text(admin_logged_in_page, "R004")


@when(parsers.parse('I choose "{label}" in the Selected in filter'))
def choose_round(admin_logged_in_page: Page, label: str) -> None:
    select = admin_logged_in_page.locator("select#round-filter")
    value = select.locator("option", has_text=label).get_attribute("value")
    assert value
    with admin_logged_in_page.expect_navigation():
        select.select_option(value)
    admin_logged_in_page.wait_for_load_state("networkidle")


@then("only the respondents of the replacement round are listed")
def only_replacements_listed(admin_logged_in_page: Page) -> None:
    rows = admin_logged_in_page.locator("tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("R003")


@then("the downloaded CSV holds only the replacement round, with its name")
def csv_holds_replacements(downloaded_csv: str) -> None:
    rows = list(csv.DictReader(io.StringIO(downloaded_csv.lstrip("\ufeff"))))
    assert [row["external_id"] for row in rows] == ["R003"]
    assert rows[0]["selection_round"] == "Replacement selection (round 1)"


@when(parsers.parse('I open the record of respondent "{external_id}"'))
def open_respondent_record(admin_logged_in_page: Page, export_assembly_id: str, external_id: str) -> None:
    page = admin_logged_in_page
    page.goto(f"{Urls.base}/backoffice/project/{export_assembly_id}/respondents?source=csv")
    # The row also links its round to the selection page; this is the link to the record.
    page.locator("tr", has_text=external_id).locator("a[href*='/respondents/']").first.click()
    page.wait_for_load_state("networkidle")
    expect(page.get_by_text("Selection status")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


def _selection_status_block(page: Page):
    return page.locator("#selection-status-details")


@then(parsers.parse('the record says the respondent was selected in "{round_name}"'))
def record_names_the_round(admin_logged_in_page: Page, round_name: str) -> None:
    block = _selection_status_block(admin_logged_in_page)
    expect(block.get_by_text("Selected in:")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(block.get_by_text(round_name, exact=True)).to_be_visible()


@when(parsers.parse('I pick "{status}" from the Change status menu with the reason "{reason}"'))
def pick_status_from_menu(admin_logged_in_page: Page, status: str, reason: str) -> None:
    page = admin_logged_in_page
    page.get_by_role("button", name="Change status").click()
    page.get_by_role("menuitem", name=status).click()
    # The reason field of the picked status takes the focus.
    reason_field = page.get_by_role("textbox", name="Reason (required)")
    expect(reason_field).to_be_focused()
    reason_field.fill(reason)
    with page.expect_navigation():
        page.get_by_role("button", name="Confirm").click()
    page.wait_for_load_state("networkidle")


@then(parsers.parse('the record shows the status "{status}"'))
def record_shows_status(admin_logged_in_page: Page, status: str) -> None:
    status_row = _selection_status_block(admin_logged_in_page).locator("dd").first
    expect(status_row).to_have_text(status, timeout=PLAYWRIGHT_TIMEOUT)
