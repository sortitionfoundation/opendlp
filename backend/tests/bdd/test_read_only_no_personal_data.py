"""ABOUTME: BDD steps for the Read Only (no personal data) project role
ABOUTME: Signs in with the role and checks the project, targets and dashboard show counts and no respondent"""

import uuid

from playwright.sync_api import Page, expect
from pytest_bdd import given, parsers, scenarios, then, when

from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import AssemblyRole
from opendlp.service_layer.target_service import add_target_value, create_target_category
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from opendlp.service_layer.user_service import assign_assembly_role

from .config import Urls

scenarios("../../features/read-only-no-personal-data.feature")

_project_ids: dict[str, uuid.UUID] = {}


@given(parsers.parse('there is a project called "{title}" with targets and respondents'))
def project_with_targets_and_respondents(title: str, assembly_creator, admin_user, test_database) -> None:
    assembly = assembly_creator(title, number_to_select=4)
    _project_ids[title] = assembly.id
    with SqlAlchemyUnitOfWork(test_database) as uow:
        category = create_target_category(uow, admin_user.id, assembly.id, name="Gender")
        add_target_value(uow, admin_user.id, assembly.id, category.id, value="Male", percentage=50.0)
        add_target_value(uow, admin_user.id, assembly.id, category.id, value="Female", percentage=50.0)
        uow.respondents.bulk_add([
            Respondent(assembly_id=assembly.id, external_id=f"obs-{i}", attributes={"Gender": gender})
            for i, gender in enumerate(["Male", "Female", "Female"])
        ])
        uow.commit()


@given(
    parsers.parse('I am signed in as Read Only (no personal data) on "{title}"'),
    target_fixture="observer_page",
)
def observer_signed_in(title: str, normal_logged_in_page: Page, normal_user, test_database) -> Page:
    with SqlAlchemyUnitOfWork(test_database) as uow:
        assign_assembly_role(uow, normal_user.id, _project_ids[title], AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)
        uow.commit()
    return normal_logged_in_page


@when(parsers.parse('I open the project details for "{title}"'))
def open_details(observer_page: Page, title: str) -> None:
    observer_page.goto(f"{Urls.base}/backoffice/project/{_project_ids[title]}")


@then(parsers.parse('I see the "{name}" tab'))
def see_tab(observer_page: Page, name: str) -> None:
    expect(observer_page.get_by_role("tablist").get_by_role("tab", name=name, exact=True)).to_be_visible()


@then(parsers.parse('I do not see the "{name}" tab'))
def no_tab(observer_page: Page, name: str) -> None:
    expect(observer_page.get_by_role("tablist").get_by_role("tab", name=name, exact=True)).to_have_count(0)


@when(parsers.parse('I open the targets for "{title}"'))
def open_targets(observer_page: Page, title: str) -> None:
    observer_page.goto(f"{Urls.base}/backoffice/project/{_project_ids[title]}/targets")


@then(parsers.parse('I see how many respondents hold the "{value}" target'))
def see_target_count(observer_page: Page, value: str) -> None:
    row = observer_page.locator("tr").filter(has=observer_page.get_by_role("cell", name=value, exact=True)).first
    expect(row.get_by_role("cell", name="2", exact=True)).to_be_visible()


@when(parsers.parse('I open the dashboard for "{title}" as charts'))
def open_dashboard_charts(observer_page: Page, title: str) -> None:
    observer_page.goto(f"{Urls.base}/backoffice/project/{_project_ids[title]}/dashboard?view=chart")


@when(parsers.parse('I open the dashboard for "{title}" as a table'))
def open_dashboard_table(observer_page: Page, title: str) -> None:
    observer_page.goto(f"{Urls.base}/backoffice/project/{_project_ids[title]}/dashboard?view=table")


@then("I see a pie chart")
def see_pie_chart(observer_page: Page) -> None:
    expect(observer_page.locator("canvas[role='img']").first).to_be_attached()


@then("I see the results table")
def see_results_table(observer_page: Page) -> None:
    expect(observer_page.get_by_role("columnheader", name="Respondents %").first).to_be_visible()


@then("I am not offered the dashboard export")
def no_dashboard_export(observer_page: Page) -> None:
    expect(observer_page.locator('[data-focus-id="dashboard-export"]')).to_have_count(0)


@when(parsers.parse('I go to the respondents list for "{title}" by its address'), target_fixture="refused_response")
def go_to_respondents(observer_page: Page, title: str):
    return observer_page.goto(f"{Urls.base}/backoffice/project/{_project_ids[title]}/respondents")


@then("I am refused")
def refused(refused_response) -> None:
    assert refused_response.status == 403
