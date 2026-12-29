"""ABOUTME: BDD tests for backoffice UI (Pines UI + Tailwind CSS)
ABOUTME: Tests the separate design system used for admin interfaces"""

import base64
import re
import uuid
from io import BytesIO
from urllib.parse import unquote

import pytest
from PIL import Image
from playwright.sync_api import Locator, Page, expect
from pytest_bdd import given, parsers, scenarios, then, when

from opendlp.domain.assembly import Assembly
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import AssemblyRole
from opendlp.service_layer.assembly_service import add_assembly_gsheet, create_assembly
from opendlp.service_layer.email_template_service import assign_auto_reply_template, create_email_template
from opendlp.service_layer.registration_page_service import (
    close_registration_page,
    create_registration_page_with_slugs,
    page_for_assembly,
    publish_registration_page,
    set_auto_generate_form,
    update_registration_page_html,
    update_registration_page_intro_html,
    update_thank_you_html,
)
from opendlp.service_layer.respondent_field_schema_service import add_field
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from opendlp.service_layer.user_service import grant_user_assembly_role

from .config import ADMIN_PASSWORD, NORMAL_PASSWORD, ORGANISER_PASSWORD, PLAYWRIGHT_TIMEOUT, Urls
from .helpers import assert_step_dialog_dimmed

# Load all scenarios from the feature files
scenarios("../../features/backoffice.feature")
scenarios("../../features/backoffice-assembly.feature")
scenarios("../../features/backoffice-assembly-members.feature")
scenarios("../../features/backoffice-csv-upload.feature")
scenarios("../../features/backoffice-registration-editor.feature")
scenarios("../../features/backoffice-registration-visual-editor.feature")
scenarios("../../features/backoffice-registration-thank-you.feature")
scenarios("../../features/backoffice-registration-email-editor.feature")
scenarios("../../features/organiser-assemblies.feature")
scenarios("../../features/all-projects.feature")

# The visual editor's controls wrap both its views, so steps scope to them.
INTRO_EDITOR = "[data-rich-editor-for='intro_content']"


# Store assembly data between steps
class AssemblyNameIdCache:
    """Cache of assembly title to (string of) UUID"""

    def __init__(self) -> None:
        self._cache: dict[str, str] = {}

    def clear(self) -> None:
        self._cache.clear()

    def get(self, title: str) -> str | None:
        return self._cache.get(title)

    def add_existing(self, title: str, assembly: str | Assembly) -> None:
        assembly_id = str(assembly.id) if isinstance(assembly, Assembly) else assembly
        self._cache[title] = assembly_id

    def find_title(self, title: str, session_factory) -> str:
        """
        Find the title in the assemblies that have already been created and add to the cache.

        Return the ID if the title is now in the cache, or empty string if not.
        """
        if title in self._cache:
            return self._cache[title]
        uow = SqlAlchemyUnitOfWork(session_factory)
        with uow:
            assemblies = list(uow.assemblies.all())
            for assembly in assemblies:
                if assembly.title == title:
                    self._cache[title] = str(assembly.id)
                    return self._cache[title]
        return ""


_assembly_name_id_cache = AssemblyNameIdCache()


# Override context fixture for backoffice tests - no Celery needed for static pages
# Uses the shared session-scoped browser from conftest.py to avoid sync_playwright conflicts
@pytest.fixture(scope="module")
def backoffice_context(browser, test_server):
    """Browser context without Celery dependency."""
    context = browser.new_context()
    context.set_default_navigation_timeout(PLAYWRIGHT_TIMEOUT)
    context.set_default_timeout(PLAYWRIGHT_TIMEOUT)
    yield context
    context.close()


@pytest.fixture
def page(backoffice_context):
    """Override page fixture to use backoffice_context (no Celery)."""
    page = backoffice_context.new_page()
    yield page
    page.close()


# Showcase Page Tests


@given("I am on the backoffice showcase page")
def visit_backoffice_showcase(page: Page):
    """Navigate to the backoffice showcase page."""
    page.goto(Urls.backoffice_showcase)


@given('I select the "Foundations" tab')
def _(page: Page):
    """I select the "Foundations" tab."""
    page.locator("button", has_text="Foundations").click()


@then('I should see "Design System"')
def see_design_system_text(page: Page):
    """Verify the Design System heading is visible."""
    heading = page.locator("h1")
    expect(heading).to_contain_text("Design System")


@then('I should see "Alpine.js Interactivity"')
def see_alpine_interactivity_text(page: Page):
    """Verify the Alpine.js section heading is visible."""
    expect(page.locator("body")).to_contain_text("Alpine.js Interactivity")


@then('I should see "Primitive Tokens"')
def see_primitive_tokens_text(page: Page):
    """Verify the Primitive Tokens section heading is visible."""
    expect(page.locator("body")).to_contain_text("Primitive Tokens")


# Design Token Tests


@then("I should see the brand-400 primary action token box")
def see_brand_400_token_box(page: Page):
    """Verify the brand-400 primary action token box is visible."""
    token_box = page.locator("#token-brand-400")
    expect(token_box).to_be_visible()
    expect(token_box).to_contain_text("brand-400")


@then("the brand-400 token box should have the brand crimson background")
def brand_400_token_has_crimson_background(page: Page):
    """Verify design token --color-brand-400 (#90003F) is applied."""
    token_box = page.locator("#token-brand-400")
    # Brand-400 #90003F = rgb(144, 0, 63)
    background_color = token_box.evaluate("el => getComputedStyle(el).backgroundColor")
    assert background_color == "rgb(144, 0, 63)", f"Expected brand crimson, got {background_color}"


@then("I should see the brand-300 secondary token box")
def see_brand_300_token_box(page: Page):
    """Verify the brand-300 secondary token box is visible."""
    token_box = page.locator("#token-brand-300")
    expect(token_box).to_be_visible()
    expect(token_box).to_contain_text("brand-300")


@then("the brand-300 token box should have the brand red background")
def brand_300_token_has_red_background(page: Page):
    """Verify design token --color-brand-300 (#C70039) is applied."""
    token_box = page.locator("#token-brand-300")
    # Brand-300 #C70039 = rgb(199, 0, 57)
    background_color = token_box.evaluate("el => getComputedStyle(el).backgroundColor")
    assert background_color == "rgb(199, 0, 57)", f"Expected brand red, got {background_color}"


# Alpine.js Tests


@then("the Alpine message should be hidden")
def alpine_message_hidden(page: Page):
    """Verify the Alpine.js toggle message is hidden."""
    message = page.locator("#alpine-message")
    # Wait for Alpine.js to initialize and hide the element
    expect(message).to_be_hidden(timeout=10000)


@then("the Alpine message should be visible")
def alpine_message_visible(page: Page):
    """Verify the Alpine.js toggle message is visible."""
    message = page.locator("#alpine-message")
    expect(message).to_be_visible()


@when("I click the Alpine toggle button")
def click_alpine_toggle(page: Page):
    """Click the Alpine.js toggle button."""
    button = page.locator("#alpine-toggle")
    button.click()


@then('I should see "Alpine.js is working!"')
def see_alpine_working_text(page: Page):
    """Verify the Alpine.js confirmation message is visible."""
    expect(page.locator("body")).to_contain_text("Alpine.js is working!")


# Button Component Tests (Iteration 5)


@then("I should see the primary button")
def see_primary_button(page: Page):
    """Verify the primary button is visible."""
    button = page.locator("#btn-primary")
    expect(button).to_be_visible()
    expect(button).to_contain_text("Submit")


@then("I should see the secondary button")
def see_secondary_button(page: Page):
    """Verify the secondary button is visible."""
    button = page.locator("#btn-secondary")
    expect(button).to_be_visible()
    expect(button).to_contain_text("Secondary")


@then("I should see the outline button")
def see_outline_button(page: Page):
    """Verify the outline button is visible."""
    button = page.locator("#btn-outline")
    expect(button).to_be_visible()
    expect(button).to_contain_text("Outline")


@then("I should see the disabled button")
def see_disabled_button(page: Page):
    """Verify the disabled button is visible and disabled."""
    button = page.locator("#btn-disabled")
    expect(button).to_be_visible()
    expect(button).to_be_disabled()


@then("the primary button should have the brand crimson background")
def primary_button_has_crimson_background(page: Page):
    """Verify the primary button uses brand-400 (#90003F) background."""
    button = page.locator("#btn-primary")
    background_color = button.evaluate("el => getComputedStyle(el).backgroundColor")
    assert background_color == "rgb(144, 0, 63)", f"Expected brand crimson, got {background_color}"


@then("the secondary button should have the brand red background")
def secondary_button_has_red_background(page: Page):
    """Verify the secondary button uses brand-300 (#C70039) background."""
    button = page.locator("#btn-secondary")
    background_color = button.evaluate("el => getComputedStyle(el).backgroundColor")
    assert background_color == "rgb(199, 0, 57)", f"Expected brand red, got {background_color}"


@then("the disabled button should be disabled")
def disabled_button_is_disabled(page: Page):
    """Verify the disabled button has disabled attribute."""
    button = page.locator("#btn-disabled")
    expect(button).to_be_disabled()


# Card Component Tests


@then("I should see the basic card")
def see_basic_card(page: Page):
    """Verify the basic card is visible."""
    card = page.locator("#card-basic")
    expect(card).to_be_visible()


@then("I should see the card with header")
def see_card_with_header(page: Page):
    """Verify the card with header is visible."""
    card = page.locator("#card-header")
    expect(card).to_be_visible()


@then("I should see the card with actions")
def see_card_with_actions(page: Page):
    """Verify the card with actions is visible."""
    card = page.locator("#card-actions")
    expect(card).to_be_visible()


@then("the card with actions should contain buttons")
def card_with_actions_has_buttons(page: Page):
    """Verify the card with actions contains buttons."""
    card = page.locator("#card-actions")
    buttons = card.locator("button, a.button, [class*='btn']")
    expect(buttons.first).to_be_visible()


# Navigation Component Tests


@then("I should see the navigation component")
def see_navigation_component(page: Page):
    """Verify the navigation component is visible."""
    nav = page.locator("#nav-demo")
    expect(nav).to_be_visible()


@then("the navigation should contain the logo")
def nav_contains_logo(page: Page):
    """Verify the navigation contains a logo."""
    nav = page.locator("#nav-demo")
    logo = nav.locator("img, svg, .logo")
    expect(logo.first).to_be_visible()


@then("the navigation should contain nav links")
def nav_contains_links(page: Page):
    """Verify the navigation contains nav links."""
    nav = page.locator("#nav-demo")
    links = nav.locator("a")
    expect(links.first).to_be_visible()


@then("the navigation should contain the CTA button")
def nav_contains_cta(page: Page):
    """Verify the navigation contains a CTA button."""
    nav = page.locator("#nav-demo")
    cta = nav.locator("a.nav-cta, button.nav-cta, [class*='cta']")
    expect(cta.first).to_be_visible()


# Button Link Variant Tests


@then("I should see the link button")
def see_link_button(page: Page):
    """Verify the link button is visible."""
    button = page.locator("#btn-link")
    expect(button).to_be_visible()


@then("the link button should be an anchor tag")
def link_button_is_anchor(page: Page):
    """Verify the link button renders as an anchor tag."""
    button = page.locator("#btn-link")
    tag_name = button.evaluate("el => el.tagName.toLowerCase()")
    assert tag_name == "a", f"Expected anchor tag, got {tag_name}"


# Dashboard Tests (Protected Route)


def _login_admin(page: Page, admin_user) -> None:
    """Helper to log in as admin user."""
    page.context.clear_cookies()
    page.goto(Urls.login)
    page.fill('input[name="email"]', admin_user.email)
    page.fill('input[name="password"]', ADMIN_PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_url(Urls.backoffice_dashboard)


@given("I am not logged in")
def not_logged_in(page: Page):
    """Ensure user is not logged in by clearing cookies."""
    page.context.clear_cookies()


@given("I am logged in as an admin user")
def logged_in_as_admin(page: Page, admin_user):
    """Log in as admin user."""
    _login_admin(page, admin_user)


@given(parsers.parse('there is an assembly called "{title}"'))
def create_test_assembly(title: str, admin_user, test_database):
    """Create a test assembly for the admin user."""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        assembly = create_assembly(
            uow=uow,
            title=title,
            created_by_user_id=admin_user.id,
        )
    _assembly_name_id_cache.add_existing(title, assembly)


@given(parsers.parse('there is an assembly called "{title}" with number_to_select {number:d}'))
def create_test_assembly_with_number_to_select(title: str, number: int, admin_user, test_database):
    """Create a test assembly with a specific number_to_select for the admin user."""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        assembly = create_assembly(
            uow=uow,
            title=title,
            created_by_user_id=admin_user.id,
            number_to_select=number,
        )
    _assembly_name_id_cache.add_existing(title, assembly)


def _assembly_with_registration_page(title: str, admin_user, session_factory, *, generates_form: bool) -> None:
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        assembly = create_assembly(uow=uow, title=title, created_by_user_id=admin_user.id)
    _assembly_name_id_cache.add_existing(title, assembly)
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        registration_page = create_registration_page_with_slugs(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly.id,
            name="Registration page",
        )
        if not generates_form:
            set_auto_generate_form(uow, admin_user.id, registration_page.id, False)


@given(parsers.parse('there is an assembly called "{title}" with a registration page'))
def create_test_assembly_with_registration_page(title: str, admin_user, test_database):
    """Create a test assembly that already has a registration page (in TEST status).

    Its form is edited by hand, so the form step shows the HTML editor these
    scenarios exercise.
    """
    _assembly_with_registration_page(title, admin_user, test_database, generates_form=False)


@given(parsers.parse('there is an assembly called "{title}" with a registration page whose form is empty'))
def create_test_assembly_with_empty_registration_form(title: str, admin_user, test_database):
    """A page whose organiser has turned off generating the form and cleared its HTML."""
    _assembly_with_registration_page(title, admin_user, test_database, generates_form=False)
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        update_registration_page_html(uow, admin_user.id, page_for_assembly(uow, assembly_id).id, "")
        uow.commit()


@given(parsers.parse('there is an assembly called "{title}" with a registration page that generates its form'))
def create_test_assembly_with_generated_registration_page(title: str, admin_user, test_database):
    """Create a test assembly with a registration page as it is when first created: its form follows the questions."""
    _assembly_with_registration_page(title, admin_user, test_database, generates_form=True)


def _page_slug(assembly_id, test_database) -> str:
    """The url_slug of the assembly's registration page — the editor is slug-addressed."""
    with SqlAlchemyUnitOfWork(test_database) as uow:
        registration_page = page_for_assembly(uow, assembly_id)
        assert registration_page is not None, "expected the assembly to have a registration page"
        return registration_page.url_slug


@when(parsers.parse('I visit the registration tab for "{title}"'))
def visit_registration_tab(page: Page, title: str, test_database):
    """Open the registration tab — the list of the assembly's registration pages."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration")


@then("I should see the registration page list")
def see_registration_page_list(page: Page):
    """The list shows the table headers and the setting that allows more than one page."""
    expect(page.get_by_role("columnheader", name="Status")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.get_by_role("switch", name="Allow more than one registration page")).to_be_visible(
        timeout=PLAYWRIGHT_TIMEOUT
    )


@then("I should not be offered another registration page")
def not_offered_another_registration_page(page: Page):
    expect(page.get_by_role("columnheader", name="Status")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.get_by_role("button", name="Create registration page")).to_be_hidden(timeout=PLAYWRIGHT_TIMEOUT)


@when("I allow more than one registration page")
def allow_more_than_one_registration_page(page: Page):
    """The switch saves itself, so wait for the confirmation it shows."""
    page.get_by_role("switch", name="Allow more than one registration page").check()
    expect(page.get_by_text("This project can now have more than one registration page.")).to_be_visible(
        timeout=PLAYWRIGHT_TIMEOUT
    )


@when("I turn on the switch to allow more than one registration page from the keyboard")
def turn_on_allow_multiple_from_keyboard(page: Page):
    """Mark the window first: a full reload would drop the mark, an in-place swap keeps it."""
    page.evaluate("window.__registrationTabNotReloaded = true")
    switch = page.get_by_role("switch", name="Allow more than one registration page")
    switch.focus()
    page.keyboard.press("Space")
    expect(page.get_by_text("This project can now have more than one registration page.")).to_be_visible(
        timeout=PLAYWRIGHT_TIMEOUT
    )


@then("I should be offered another registration page")
def offered_another_registration_page(page: Page):
    expect(page.get_by_role("button", name="Create registration page")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then("the registration tab should not have reloaded")
def registration_tab_not_reloaded(page: Page):
    assert page.evaluate("window.__registrationTabNotReloaded") is True


@then("the switch to allow more than one registration page should still have focus")
def allow_multiple_switch_keeps_focus(page: Page):
    switch = page.get_by_role("switch", name="Allow more than one registration page")
    expect(switch).to_be_checked(timeout=PLAYWRIGHT_TIMEOUT)
    expect(switch).to_be_focused(timeout=PLAYWRIGHT_TIMEOUT)


@when("I create another registration page")
def create_another_registration_page(page: Page):
    page.get_by_role("button", name="Create registration page").click()


@then(parsers.parse('the assembly "{title}" should have {count:d} registration pages'))
def assembly_has_registration_pages(page: Page, title: str, count: int, test_database):
    """Creating a page lands in its editor, so wait for that before checking the database."""
    expect(page.locator("#registration-editor-title")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        assert len(uow.registration_pages.list_by_assembly_id(assembly_id)) == count


@when("I open the first registration page from the list")
def open_first_registration_page(page: Page):
    """Follow the first page-name link into that page's editor."""
    page.get_by_role("link", name="Registration page", exact=True).first.click()


@when("I choose to edit the first registration page from the list")
def edit_first_registration_page(page: Page):
    """Follow the first row's Edit button into that page's editor."""
    page.get_by_role("button", name="Edit Registration page", exact=True).first.click()


@when("I choose to delete the first registration page")
def choose_delete_first_registration_page(page: Page):
    """Open the first row's actions menu and pick the (permanent) delete item."""
    page.get_by_role("button", name="Actions for Registration page").first.click()
    page.get_by_role("menuitem", name="Delete registration page").first.click()


@then("I should see the delete registration page confirmation")
def see_delete_page_confirmation(page: Page):
    expect(page.locator('[aria-labelledby="delete-page-1-title"]')).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when("I choose to keep the registration page")
def choose_keep_registration_page(page: Page):
    page.get_by_role("button", name="Keep it", exact=True).click()


@then("the delete registration page confirmation should be closed")
def delete_page_confirmation_closed(page: Page):
    expect(page.locator('[aria-labelledby="delete-page-1-title"]')).to_be_hidden(timeout=PLAYWRIGHT_TIMEOUT)


@when("I confirm deleting the registration page")
def confirm_delete_registration_page(page: Page):
    """The destructive submit inside the dialog."""
    dialog = page.locator('[aria-labelledby="delete-page-1-title"]')
    dialog.get_by_role("button", name="Delete page", exact=True).click()


@then(parsers.parse('the assembly "{title}" should still have a registration page'))
def assembly_still_has_registration_page(title: str, test_database):
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        assert page_for_assembly(uow, assembly_id) is not None


@then(parsers.parse('the assembly "{title}" should have no registration pages'))
def assembly_has_no_registration_pages(page: Page, title: str, test_database):
    """The delete lands back on the list, so wait for the row to go before checking the database."""
    expect(page.get_by_role("button", name="Create registration page")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        assert page_for_assembly(uow, assembly_id) is None


@when(parsers.parse('I visit the registration form editor for "{title}"'))
def visit_registration_form_editor(page: Page, title: str, test_database):
    """Open the registration form step in edit mode."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=form&edit=1")


@when(parsers.parse('I visit the registration intro editor for "{title}"'))
def visit_registration_intro_editor(page: Page, title: str, test_database):
    """Open the registration intro step in edit mode."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=intro&edit=1")


@when(parsers.parse('I visit the name and URLs step for "{title}"'))
def visit_name_and_urls_step(page: Page, title: str, test_database):
    """Open the editor's first step, the page name and URLs, read-only."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=page")


@when("I click Edit on the name and URLs step")
def click_edit_on_name_and_urls_step(page: Page):
    page.locator("#reg-steps-panel-page").get_by_role("button", name="Edit", exact=True).click()
    page.wait_for_url(lambda url: "edit=1" in url, timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I rename the registration page to "{name}" with the URL "{slug}"'))
def rename_registration_page(page: Page, name: str, slug: str):
    page.get_by_label("Registration page name").fill(name)
    page.locator("input[name='url_slug']").fill(slug)


@when("I save the name and URLs")
def save_name_and_urls(page: Page):
    page.locator("#reg-steps-panel-page").get_by_role("button", name="Save", exact=True).click()


@then("I should be on the read-only name and URLs view")
def on_read_only_name_and_urls_view(page: Page):
    """Opening a page lands on its first step, the name and URLs, shown read-only."""
    page.wait_for_url(lambda url: "edit=1" not in url, timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.locator("#reg-steps-panel-page")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.locator("input[name='page_name']")).to_have_count(0)


@then(parsers.parse('the registration editor title should be "{name}"'))
def registration_editor_title_is(page: Page, name: str):
    expect(page.locator("#registration-editor-title")).to_have_text(name, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the editor address should use the slug "{slug}"'))
def editor_address_uses_slug(page: Page, slug: str):
    expect(page).to_have_url(re.compile(rf".*/registration/{re.escape(slug)}\?section=page.*"))


@when(parsers.parse('I type "{text}" into the intro content code editor'))
def type_into_intro_content_editor(page: Page, text: str):
    """Switch the intro editor to its HTML view, the CodeMirror editor, and type into it."""
    page.locator(INTRO_EDITOR).get_by_role("button", name="HTML", exact=True).click()
    content = page.locator(f"{INTRO_EDITOR} .cm-editor .cm-content")
    expect(content).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    content.click()
    page.keyboard.type(text)


@then(parsers.parse('the saved registration intro should contain "{text}"'))
def saved_registration_intro_contains(page: Page, text: str):
    """After saving we land on the read-only intro view, whose editor shows the persisted content."""
    editor = page.locator(INTRO_EDITOR)
    expect(editor).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@then("the HTML content field should be a mounted code editor")
def html_content_is_code_editor(page: Page):
    """The CodeMirror editor mounts as the textarea's sibling and becomes visible."""
    editor = page.locator("textarea[name='html_content'] + .cm-editor")
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I type "{text}" into the HTML content code editor'))
def type_into_html_content_editor(page: Page, text: str):
    """Focus the mounted CodeMirror editor and type into it (plain text avoids auto-close-tags)."""
    content = page.locator("textarea[name='html_content'] + .cm-editor .cm-content")
    expect(content).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    content.click()
    page.keyboard.type(text)


@when("I save the registration form")
def save_registration_form(page: Page):
    """Submit the form via the 'Save' button; the editor syncs its content back to the textarea.

    Waits for the redirect to the read-only view, so a following step reads what was saved
    rather than the editor still on screen.
    """
    page.get_by_role("button", name="Save", exact=True).click()
    page.wait_for_url(lambda url: "edit=1" not in url, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the saved registration HTML should contain "{text}"'))
def saved_registration_html_contains(page: Page, text: str):
    """After saving we land on the read-only form view, whose editor shows the persisted HTML."""
    editor = page.locator("textarea[name='html_content'] + .cm-editor")
    expect(editor).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


def _create_assembly_with_saved_form(title: str, admin_user, session_factory):
    """Create an assembly whose registration page has saved, publishable form HTML.

    Returns the registration page, which the callers need to address it by id.
    """
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        assembly = create_assembly(uow=uow, title=title, created_by_user_id=admin_user.id)
    _assembly_name_id_cache.add_existing(title, assembly)
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        registration_page = create_registration_page_with_slugs(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly.id,
            name="Registration page",
        )
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        set_auto_generate_form(uow, admin_user.id, registration_page.id, False)
        update_registration_page_html(
            uow=uow,
            user_id=admin_user.id,
            page_id=registration_page.id,
            form_html=(
                '<form action="{{ form_action }}" method="post">'
                "{{ csrf_form_element }}"
                '<label for="colour">Favourite colour</label>'
                '<select id="colour" name="colour"><option>Red</option><option>Blue</option></select>'
                '<button type="submit">Register</button>'
                "</form>"
            ),
        )
    return registration_page


@given(parsers.parse('there is an assembly called "{title}" with a saved registration form'))
def create_test_assembly_with_saved_form(title: str, admin_user, test_database):
    """Create an assembly whose registration page already has saved, previewable form HTML."""
    _create_assembly_with_saved_form(title, admin_user, test_database)


@given(parsers.parse('there is an assembly called "{title}" with a published registration form'))
def create_test_assembly_with_published_form(title: str, admin_user, test_database):
    """Create an assembly whose saved registration form has been published."""
    registration_page = _create_assembly_with_saved_form(title, admin_user, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        publish_registration_page(uow=uow, user_id=admin_user.id, page_id=registration_page.id)


@given(parsers.parse('there is an assembly called "{title}" with a closed registration form'))
def create_test_assembly_with_closed_form(title: str, admin_user, test_database):
    """Create an assembly whose saved registration form was published, then closed."""
    registration_page = _create_assembly_with_saved_form(title, admin_user, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        publish_registration_page(uow=uow, user_id=admin_user.id, page_id=registration_page.id)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        close_registration_page(uow=uow, user_id=admin_user.id, page_id=registration_page.id)


@when("I click the Re-open registration button")
def click_reopen_registration(page: Page):
    page.get_by_role("button", name="Re-open registration", exact=True).click()


@then("the registration should be shown as published")
def registration_shown_as_published(page: Page):
    expect(page.locator(".dialog-header").get_by_text("Published")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when("I click the Unpublish button")
def click_unpublish(page: Page):
    page.get_by_role("button", name="Unpublish", exact=True).click()


@when("I click the Close registration button")
def click_close_registration(page: Page):
    """The footer's Close opener — outside the dialog it is the only button with this name."""
    page.get_by_role("button", name="Close registration", exact=True).click()


@then("I should see the close registration confirmation")
def see_close_confirmation(page: Page):
    expect(page.locator('[aria-labelledby="close-registration-modal-title"]')).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when("I choose to keep the registration open")
def choose_keep_open(page: Page):
    page.get_by_role("button", name="Keep it open").click()


@then("the close registration confirmation should be closed")
def close_confirmation_closed(page: Page):
    """The dialog is inside a template x-if, so closing removes it from the DOM."""
    expect(page.locator('[aria-labelledby="close-registration-modal-title"]')).to_have_count(0)


@when("I confirm closing the registration")
def confirm_close_registration(page: Page):
    """The destructive submit inside the dialog (same label as the opener)."""
    dialog = page.locator('[aria-labelledby="close-registration-modal-title"]')
    dialog.get_by_role("button", name="Close registration", exact=True).click()


@then("the registration should be shown as closed")
def registration_shown_as_closed(page: Page):
    """Closing finishes the editor flow: it dismisses the editor modal and lands
    on the pages list, where the page's row carries the Closed status badge."""
    page.wait_for_url(lambda url: url.rstrip("/").endswith("/registration"), timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.get_by_role("cell", name="Closed", exact=True)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then("the registration should be shown as in test mode")
def registration_shown_as_test_mode(page: Page):
    expect(page.locator(".dialog-header").get_by_text("Test mode")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I visit the registration preview step for "{title}"'))
def visit_registration_preview_step(page: Page, title: str, test_database):
    """Open the preview-and-publish step of the registration wizard."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=preview")


@then("I should see the embedded registration form preview")
def see_embedded_form_preview(page: Page):
    """The preview step iframes the saved form, rendered through the public pipeline."""
    frame = page.frame_locator('iframe[title="Registration page preview"]')
    expect(frame.locator("form")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then("submitting the embedded preview form does not leave the page")
def submitting_preview_form_does_nothing(page: Page):
    """The preview form is interactive but its submission is blocked."""
    frame = page.frame_locator('iframe[title="Registration page preview"]')
    # Interactions work: pick a dropdown option before trying to submit.
    frame.locator('select[name="colour"]').select_option("Blue")
    frame.locator('form button[type="submit"]').click()
    # The iframe still shows the form (no navigation, no thank-you page)...
    expect(frame.locator("form")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    # ...and the backoffice page itself has not navigated away.
    assert "section=preview" in page.url


def _wait_until_scrolled(page: Page, timeout_ms: int = 5000) -> None:
    """Poll window.scrollY (via CDP evaluate) until it is greater than 0.

    The registration editor is a takeover modal whose .dialog-body is the page's
    scroll container (the window itself is scroll-locked), so that element's
    scrollTop is what the restore leg writes to; window.scrollY stays the
    fallback for ordinary pages.

    We deliberately avoid page.wait_for_function here: its string predicate is
    compiled with eval in the page's own context, which our strict-dynamic CSP
    (no 'unsafe-eval') rejects. page.evaluate runs in Playwright's utility world,
    so it is not subject to the page CSP.
    """
    scroller = "document.querySelector('.dialog-panel--takeover .dialog-body')?.scrollTop ?? window.scrollY"
    for _ in range(max(1, timeout_ms // 100)):
        if page.evaluate(scroller) > 0:
            return
        page.wait_for_timeout(100)
    raise AssertionError("the page's scroll container did not scroll (stayed at 0)")


@when(parsers.parse('I open the read-only registration form view for "{title}" with a saved scroll of {pos:d}'))
def visit_registration_form_view_with_scroll(page: Page, title: str, pos: int, test_database):
    """Open the read-only registration view with a ?scroll= param, exercising the
    DOMContentLoaded scroll-restore leg of scroll preservation (the leg that
    x-preserve-scroll-on-submit / x-scroll-preserve-links append on navigation)."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=form&scroll={pos}")


@then("the page should be scrolled down")
def page_is_scrolled_down(page: Page):
    """The saved scroll position was restored on load (scrollY > 0)."""
    _wait_until_scrolled(page)


def _assert_wizard_footer_is_panel_edge(page: Page) -> None:
    """The footer bar spans the takeover panel and meets its bottom border."""
    panel = page.locator(".dialog-panel--takeover").bounding_box()
    footer = page.locator(".wizard-footer-box").bounding_box()
    assert panel is not None and footer is not None
    # One pixel of slack each way for the panel's border.
    assert abs((panel["y"] + panel["height"]) - (footer["y"] + footer["height"])) <= 2, (panel, footer)
    assert abs(panel["x"] - footer["x"]) <= 2, (panel, footer)
    assert abs(panel["width"] - footer["width"]) <= 2, (panel, footer)


@then("the wizard footer should be the editor's bottom edge")
def wizard_footer_is_editor_bottom_edge(page: Page):
    """However long the step, the footer stays at the bottom of the panel - before and after scrolling."""
    expect(page.locator(".wizard-footer-box")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    _assert_wizard_footer_is_panel_edge(page)
    page.locator(".dialog-panel--takeover .dialog-body").evaluate("body => body.scrollTo(0, body.scrollHeight)")
    _assert_wizard_footer_is_panel_edge(page)


@then("the wizard Next button should be disabled")
def wizard_next_button_disabled(page: Page):
    """While editing, the sticky footer's navigation is locked."""
    expect(page.get_by_role("button", name="Next →")).to_be_disabled()


@then("the stepper navigation should be disabled")
def stepper_navigation_disabled(page: Page):
    """While editing, the stepper renders aria-disabled spans instead of links."""
    expect(page.locator("a.stepper-link")).to_have_count(0)
    expect(page.locator('span.stepper-link[aria-disabled="true"]')).to_have_count(6)


@when("I click the Cancel button in the editor header")
def click_editor_cancel(page: Page):
    """Cancel renders as a link-button in the editor card header."""
    page.get_by_role("button", name="Cancel", exact=True).click()


@then("I should see the discard changes confirmation")
def see_discard_confirmation(page: Page):
    """Cancelling with unsaved changes opens the discard-confirmation dialog."""
    expect(page.locator('[aria-labelledby="leave-modal-title"]')).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when("I choose to keep editing")
def choose_keep_editing(page: Page):
    page.get_by_role("button", name="Keep editing").click()


@then("the discard changes confirmation should be closed")
def discard_confirmation_closed(page: Page):
    """The dialog is inside a template x-if, so closing removes it from the DOM."""
    expect(page.locator('[aria-labelledby="leave-modal-title"]')).to_have_count(0)


@when("I choose to discard my changes")
def choose_discard_changes(page: Page):
    page.get_by_role("button", name="Discard changes").click()


@when(parsers.parse('I visit the registration form step for "{title}"'))
def visit_registration_form_step(page: Page, title: str, test_database):
    """Open the registration form step, read-only."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=form")


def _auto_generate_switch(page: Page):
    return page.get_by_role("switch", name="Automatically generate the form from the questions")


@then(parsers.parse("generating the form from the questions should be {state}"))
def auto_generate_switch_state(page: Page, state: str):
    if state == "on":
        expect(_auto_generate_switch(page)).to_be_checked(timeout=PLAYWRIGHT_TIMEOUT)
    else:
        expect(_auto_generate_switch(page)).not_to_be_checked(timeout=PLAYWRIGHT_TIMEOUT)


@then("the form HTML should not be shown")
def form_html_not_shown(page: Page):
    expect(page.get_by_text("This form is generated from the questions")).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.locator("textarea[name='html_content']")).to_have_count(0)


@when(parsers.parse('the question "{label}" is added to "{title}"'))
def add_question(label: str, title: str, admin_user, test_database):
    """Added through the questions service, so the application's event handlers run as they do for the questions list."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        add_field(uow, admin_user.id, assembly_id, label.lower().replace(" ", "_"), label=label)
        uow.commit()


@then(parsers.parse('the embedded registration form preview should ask "{label}"'))
def preview_asks(page: Page, label: str):
    frame = page.frame_locator('iframe[title="Registration page preview"]')
    expect(frame.get_by_text(label)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse("I turn generating the form from the questions {state}"))
def turn_auto_generate(page: Page, state: str):
    """The switch saves itself; turning it off reloads the page, turning it on may ask first."""
    switch = _auto_generate_switch(page)
    expect(switch).to_be_enabled(timeout=PLAYWRIGHT_TIMEOUT)
    if state == "off":
        with page.expect_navigation():
            switch.uncheck()
    else:
        switch.click()


@then("I should be asked before my edits to the form are discarded")
def asked_before_discarding_edits(page: Page):
    dialog = page.get_by_role("alertdialog", name="Discard your edits to the form?")
    expect(dialog).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(dialog.get_by_role("button", name="Keep HTML as it is")).to_be_focused()


@when("I keep the form HTML as it is")
def keep_form_html(page: Page):
    page.get_by_role("button", name="Keep HTML as it is").click()
    expect(page.get_by_role("alertdialog")).to_have_count(0)


@when("I discard my edits and regenerate the form")
def discard_edits_and_regenerate(page: Page):
    with page.expect_navigation():
        page.get_by_role("button", name="Discard edits and regenerate HTML").click()


@then(parsers.parse('the form of "{title}" should ask "{label}" and not contain "{text}"'))
def stored_form_asks(title: str, label: str, text: str, test_database):
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        registration_page = page_for_assembly(uow, assembly_id)
        form_html = uow.registration_page_html_sources.get_by_page_id(registration_page.id).form_html
    assert label in form_html
    assert text not in form_html


@then("I should be on the read-only registration form view")
def on_read_only_form_view(page: Page):
    """Leaving edit mode lands on the view URL (no edit=1) with a non-editable editor."""
    page.wait_for_url(lambda url: "edit=1" not in url, timeout=PLAYWRIGHT_TIMEOUT)
    content = page.locator("textarea[name='html_content'] + .cm-editor .cm-content")
    expect(content).to_have_attribute("contenteditable", "false", timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the saved registration HTML should not contain "{text}"'))
def saved_registration_html_not_contains(page: Page, text: str):
    """Discarded edits must not be persisted."""
    editor = page.locator("textarea[name='html_content'] + .cm-editor")
    expect(editor).not_to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@when("I open the form skeleton preview")
def open_form_skeleton_preview(page: Page):
    """Click the 'Show Form Skeleton' button to fetch the skeleton and open its modal."""
    page.get_by_role("button", name="Show Form Skeleton").click()


@then("the form skeleton should be shown in a read-only code editor")
def skeleton_shown_in_read_only_editor(page: Page):
    """The skeleton modal mounts a non-editable CodeMirror editor holding the generated form HTML."""
    editor = page.locator('[aria-labelledby="skeleton-modal-title"] .cm-editor')
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    # A read-only CodeMirror view is not editable — its content is not contentEditable.
    expect(editor.locator(".cm-content")).to_have_attribute("contenteditable", "false")
    # The generated skeleton always ends with a submit button labelled "Register".
    expect(editor).to_contain_text("Register")


@then("the registration editor behind the dialog should be dimmed")
def registration_editor_dimmed(page: Page):
    """A dialog opened from the editor greys the editor out, so only the dialog reads as live."""
    assert_step_dialog_dimmed(page, "#registration-editor-dialogs")


@when("I switch the form skeleton to the accessible view")
def switch_skeleton_to_styled_view(page: Page):
    toggle = page.get_by_role("button", name="Accessible", exact=True)
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")


@when("I switch the form skeleton to the plain view")
def switch_skeleton_to_plain_view(page: Page):
    toggle = page.get_by_role("button", name="Plain", exact=True)
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")


@then("the form skeleton should show GOV.UK styled markup")
def skeleton_shows_govuk_styled_markup(page: Page):
    """The GOV.UK view wraps fields in govuk-* component classes the plain view never emits."""
    editor = page.locator('[aria-labelledby="skeleton-modal-title"] .cm-editor')
    expect(editor).to_contain_text("govuk-button", timeout=PLAYWRIGHT_TIMEOUT)


@then("the form skeleton should show plain markup")
def skeleton_shows_plain_markup(page: Page):
    editor = page.locator('[aria-labelledby="skeleton-modal-title"] .cm-editor')
    expect(editor).not_to_contain_text("govuk-button", timeout=PLAYWRIGHT_TIMEOUT)


@when("I use the skeleton as the form")
def use_skeleton_as_form(page: Page):
    page.get_by_role("button", name="Use this as the form").click()


@then("the form skeleton dialog should be closed")
def skeleton_dialog_closed(page: Page):
    expect(page.locator('[aria-labelledby="skeleton-modal-title"]')).to_have_count(0, timeout=PLAYWRIGHT_TIMEOUT)


@then("I should be asked before the form is replaced")
def asked_before_form_replaced(page: Page):
    """Only the question is open: the skeleton dialog steps aside while it is asked."""
    dialog = page.get_by_role("alertdialog", name="Replace the form?")
    expect(dialog).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(dialog).to_contain_text("You will lose any changes you have made.")
    expect(page.locator('[aria-labelledby="skeleton-modal-title"]')).to_have_count(0)


@when("I keep the form as it is")
def keep_form_as_it_is(page: Page):
    page.get_by_role("alertdialog").get_by_role("button", name="Cancel").click()


@when("I confirm replacing the form")
def confirm_replacing_form(page: Page):
    page.get_by_role("alertdialog").get_by_role("button", name="Replace the form").click()


@then(parsers.parse('the HTML content editor should contain "{text}"'))
def html_content_editor_contains(page: Page, text: str):
    editor = page.locator("textarea[name='html_content'] + .cm-editor")
    expect(editor).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the HTML content editor should not contain "{text}"'))
def html_content_editor_not_contains(page: Page, text: str):
    editor = page.locator("textarea[name='html_content'] + .cm-editor")
    expect(editor).not_to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@when("I try to access the backoffice dashboard")
def try_access_backoffice_dashboard(page: Page):
    """Attempt to access the backoffice dashboard."""
    page.goto(Urls.backoffice_dashboard)


@when("I visit the backoffice dashboard")
def visit_backoffice_dashboard(page: Page):
    """Navigate to the backoffice dashboard."""
    page.goto(Urls.backoffice_dashboard)


@then("I should be redirected to the login page")
def redirected_to_login(page: Page):
    """Verify user was redirected to login page (with optional next parameter)."""
    expect(page).to_have_url(re.compile(r".*/auth/login.*"), timeout=PLAYWRIGHT_TIMEOUT)


@then('I should see "Your projects"')
def see_your_projects_heading(page: Page):
    """Verify the Your projects heading is visible."""
    heading = page.locator("h1")
    expect(heading).to_contain_text("Your projects")


@then('I should see "Welcome back"')
def see_welcome_back_text(page: Page):
    """Verify Welcome back text is visible."""
    expect(page.locator("body")).to_contain_text("Welcome back")


@then(parsers.parse('I should see an assembly card with title "{title}"'))
def see_assembly_card_with_title(page: Page, title: str):
    """Verify an assembly card with the given title is visible."""
    card = page.locator(".assembly-card", has_text=title)
    expect(card).to_be_visible()


# Footer Component Tests


@then("I should see the footer")
def see_footer(page: Page):
    """Verify the footer is visible."""
    footer = page.locator("footer")
    expect(footer).to_be_visible()


@then("the footer should contain GitHub link")
def footer_has_github_link(page: Page):
    """Verify the footer contains a GitHub link."""
    footer = page.locator("footer")
    github_link = footer.locator("a", has_text="GitHub")
    expect(github_link).to_be_visible()
    expect(github_link).to_have_attribute("href", "https://github.com/sortitionfoundation/opendlp")
    expect(github_link).to_have_attribute("target", "_blank")


@then("the footer should contain Sortition Foundation link")
def footer_has_sortition_link(page: Page):
    """Verify the footer contains a Sortition Foundation link."""
    footer = page.locator("footer")
    sf_link = footer.locator("a", has_text="Sortition Foundation")
    expect(sf_link).to_be_visible()
    expect(sf_link).to_have_attribute("href", "https://www.sortitionfoundation.org")
    expect(sf_link).to_have_attribute("target", "_blank")


@then("the footer should display the version")
def footer_has_version(page: Page):
    """Verify the footer displays the OpenDLP version."""
    footer = page.locator("footer")
    # Version text should be visible (format: "Version YYYY-MM-DD hash" or "Version UNKNOWN")
    expect(footer).to_contain_text("Version")


# Assembly Details Page Tests


@given(parsers.parse('there is an assembly called "{title}" with question "{question}"'))
def create_test_assembly_with_question(title: str, question: str, admin_user, test_database):
    """Create a test assembly with a question for the admin user."""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        assembly = create_assembly(
            uow=uow,
            title=title,
            question=question,
            created_by_user_id=admin_user.id,
        )
    _assembly_name_id_cache.add_existing(title, assembly)


@when(parsers.parse('I click the "Go to Assembly" button for "{title}"'))
def click_go_to_assembly_button(page: Page, title: str):
    """Click the assembly card to navigate to the assembly details page.

    The card itself is a clickable link (link_card component).
    """
    card = page.locator(".assembly-card", has_text=title)
    card.click()


@when(parsers.parse('I visit the assembly details page for "{title}"'))
def visit_assembly_details_page(page: Page, title: str, admin_user, test_database):
    """Navigate directly to the assembly details page."""
    # Get the assembly ID from the database if not already stored
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_assembly_url(assembly_id))


@then("I should see the assembly details page")
def see_assembly_details_page(page: Page):
    """Verify we're on the assembly details page."""
    expect(page).to_have_url(re.compile(r".*/backoffice/project/.*"))


@then(parsers.parse('I should see "{title}" as the page heading'))
def see_page_heading(page: Page, title: str):
    """Verify the page heading contains the expected title."""
    heading = page.locator("h1")
    expect(heading).to_contain_text(title)


@then(parsers.parse('I should see "{text}"'))
def see_text_on_page(page: Page, text: str):
    """Verify specific text is visible on the page."""
    expect(page.locator("body")).to_contain_text(text)


@then(parsers.parse('I should see the "{button_text}" button'))
def see_button_with_text(page: Page, button_text: str):
    """Verify a button with specific text is visible."""
    # Use exact match to avoid matching similar text (e.g., "Edit project" vs "Edit project to add URLs")
    button = page.get_by_role("link", name=button_text, exact=True).or_(
        page.get_by_role("button", name=button_text, exact=True)
    )
    expect(button).to_be_visible()


# Edit Assembly Page Tests


@when(parsers.parse('I click the "{button_text}" button'))
def click_button_with_text(page: Page, button_text: str):
    """Click a button with specific text."""
    # Use exact match to avoid matching similar text (e.g., "Edit project" vs "Edit project to add URLs")
    button = page.get_by_role("link", name=button_text, exact=True).or_(
        page.get_by_role("button", name=button_text, exact=True)
    )
    button.click()
    # Wait for navigation if the button triggers a form submission or link
    page.wait_for_load_state("networkidle")


@when(parsers.parse('I click the "{link_text}" link'))
def click_link_with_text(page: Page, link_text: str):
    """Click a link with specific text (exact match)."""
    link = page.get_by_role("link", name=link_text, exact=True)
    link.click()
    # Wait for navigation
    page.wait_for_load_state("networkidle")


@when(parsers.parse('I fill in the number to select with "{number}"'))
def fill_in_number_to_select(page: Page, number: str):
    """Fill in the number to select input with a value."""
    number_input = page.locator("input[name='number_to_select']")
    number_input.fill(number)


@when(parsers.parse('I fill in "{field}" with "{value}"'))
def fill_in_field_with_value(page: Page, field: str, value: str):
    """Fill in an input field by name with a value."""
    input_field = page.locator(f"input[name='{field}']")
    input_field.fill(value)


@given("there are no assemblies")
def ensure_no_assemblies(test_database):
    """Ensure there are no assemblies in the database."""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        # Delete all assemblies
        assemblies = list(uow.assemblies.all())
        for assembly in assemblies:
            uow.session.delete(assembly)
        uow.commit()
    _assembly_name_id_cache.clear()


# Assembly Members Page Tests


def _login_normal(page: Page, normal_user) -> None:
    """Helper to log in as normal user."""
    page.context.clear_cookies()
    page.goto(Urls.login)
    page.fill('input[name="email"]', normal_user.email)
    page.fill('input[name="password"]', NORMAL_PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_url(Urls.backoffice_dashboard)


@given("I am logged in as a normal user")
def logged_in_as_normal(page: Page, normal_user):
    """Log in as normal user."""
    _login_normal(page, normal_user)


@given(parsers.parse('there is an assembly called "{title}" created by admin'))
def create_test_assembly_by_admin(title: str, admin_user, test_database):
    """Create a test assembly owned by the admin user."""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        assembly = create_assembly(
            uow=uow,
            title=title,
            created_by_user_id=admin_user.id,
        )
    _assembly_name_id_cache.add_existing(title, assembly)


@given(parsers.parse('I am assigned to "{title}" as "{role}"'))
def assign_current_user_to_assembly(title: str, role: str, normal_user, admin_user, test_database):
    """Assign the current (normal) user to an assembly with a specific role."""
    assembly_id = _assembly_name_id_cache.get(title)
    if not assembly_id:
        raise ValueError(f"Assembly '{title}' not found in test assemblies")

    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    assembly_role = AssemblyRole(role)
    with uow:
        grant_user_assembly_role(
            uow=uow,
            user_id=normal_user.id,
            assembly_id=assembly_id,
            role=assembly_role,
            current_user=admin_user,
        )


@given(parsers.parse('"{email}" is assigned to "{title}" as "{role}"'))
def assign_user_to_assembly(email: str, title: str, role: str, admin_user, normal_user, test_database):
    """Assign a specific user to an assembly with a specific role."""
    assembly_id = _assembly_name_id_cache.get(title)
    if not assembly_id:
        raise ValueError(f"Assembly '{title}' not found in test assemblies")

    # Determine which user to assign based on email
    user_to_assign = normal_user if email == normal_user.email else admin_user

    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    assembly_role = AssemblyRole(role)
    with uow:
        grant_user_assembly_role(
            uow=uow,
            user_id=user_to_assign.id,
            assembly_id=assembly_id,
            role=assembly_role,
            current_user=admin_user,
        )


@when("I archive the project")
def archive_the_project(page: Page):
    """Archive from the Status row: the pencil opens the status dropdown, Archived and the tick confirm."""
    page.get_by_role("button", name="Change status", exact=True).click()
    page.get_by_role("button", name="Status", exact=True).click()
    page.get_by_role("menuitemradio", name="Archived").click()
    page.get_by_role("button", name="Save status", exact=True).click()
    dialog = page.get_by_role("alertdialog", name="Archive this project?")
    expect(dialog).to_be_visible()
    # Archiving can be undone, so the action takes the focus and Enter archives.
    expect(dialog.get_by_role("button", name="Archive project", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    page.wait_for_load_state("networkidle")


@when("I archive the project, closing its published registration page")
def archive_the_project_closing_its_published_page(page: Page):
    """Archive through the confirmation dialog, whose action closes the published page as well.

    Keep it active, chosen first, closes the dialog with nothing changed and
    gives the focus back to the Status row's pencil. The second time round is
    the keyboard alone: the pencil opens the dropdown, the arrow keys pick
    Archived, and the tick puts the focus on the action that closes the page
    and archives.
    """
    opener = page.get_by_role("button", name="Change status", exact=True)
    status = page.get_by_role("button", name="Status", exact=True)
    archived = page.get_by_role("menuitemradio", name="Archived")
    dialog = page.get_by_role("alertdialog", name="Archive this project?")
    close_and_archive = dialog.get_by_role("button", name="Close page and archive")

    opener.click()
    expect(status).to_be_focused()
    status.click()
    archived.click()
    page.get_by_role("button", name="Save status", exact=True).click()
    expect(dialog).to_contain_text("Archiving will also close its published registration page")
    expect(close_and_archive).to_be_focused()
    dialog.get_by_role("button", name="Keep it active").click()
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()

    page.keyboard.press("Enter")
    expect(status).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("menuitemradio", name="Active")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(archived).to_be_focused()
    page.keyboard.press("Enter")
    expect(status).to_be_focused()
    # The menu has closed, so the field shows the pick: the Archived badge, not the Active one.
    expect(status.locator("strong", has_text="Archived")).to_be_visible()
    expect(status.locator("strong", has_text="Active")).to_be_hidden()
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="Save status", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(close_and_archive).to_be_focused()
    page.keyboard.press("Enter")
    page.wait_for_load_state("networkidle")


@when("I unarchive the project")
def unarchive_the_project(page: Page):
    """Unarchive from the banner an archived project shows."""
    page.get_by_role("button", name="Unarchive project", exact=True).click()
    page.wait_for_load_state("networkidle")


@when(parsers.parse('I click the "{tab_name}" tab'))
def click_tab(page: Page, tab_name: str):
    """Click a tab in the tab navigation."""
    tab = page.locator("nav[aria-label='Project sections'] a", has_text=tab_name)
    tab.click()
    page.wait_for_load_state("networkidle")


@when(parsers.parse('I visit the assembly members page for "{title}"'))
def visit_assembly_members_page(page: Page, title: str, test_database):
    """Navigate directly to the assembly members page."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_members_assembly_url(assembly_id))


@when(parsers.parse('I type "{text}" into the user search dropdown'))
def type_into_search_dropdown(page: Page, text: str):
    """Type text into the user search dropdown."""
    search_input = page.locator("#user_id_search")
    search_input.fill(text)
    # Wait for debounce and potential API response
    page.wait_for_timeout(500)


@then(parsers.parse('I should see "{text}" as a section heading'))
def see_section_heading(page: Page, text: str):
    """Verify a section heading with specific text is visible."""
    heading = page.locator("h2", has_text=text)
    expect(heading).to_be_visible()


@when("I open the add a team member dialog")
def open_add_team_member_dialog(page: Page):
    """Open the dialog from the Team card on the project details page."""
    page.locator("#team").get_by_role("button", name="Add a team member", exact=True).click()
    expect(page.get_by_role("dialog", name="Add a team member")).to_be_visible()


@then("I should see the team role dropdown")
def see_team_role_dropdown(page: Page):
    """Verify the dialog offers the roles in a dropdown."""
    expect(page.get_by_role("dialog", name="Add a team member").locator("select[name='role']")).to_be_visible()


@then("I should see the user search dropdown")
def see_user_search_dropdown(page: Page):
    """Verify the user search dropdown is visible."""
    search_input = page.locator("#user_id_search")
    expect(search_input).to_be_visible()


@then("I should see the team members table")
def see_team_members_table(page: Page):
    """Verify the team members table is visible."""
    table = page.locator("table")
    expect(table).to_be_visible()


@then(parsers.parse('the team members table should show "{email}"'))
def team_members_table_shows_email(page: Page, email: str):
    """Verify the team members table shows a specific email."""
    table = page.locator("table")
    expect(table).to_contain_text(email)


@then(parsers.parse('the team members table should show role "{role}"'))
def team_members_table_shows_role(page: Page, role: str):
    """Verify the team members table shows a specific role."""
    table = page.locator("table")
    expect(table).to_contain_text(role)


@then("I should see remove buttons in the team members table")
def see_remove_buttons_in_table(page: Page):
    """Verify remove buttons are visible in the team members table."""
    table = page.locator("table")
    remove_button = table.get_by_role("button", name=re.compile(r"^Remove .* from the team$"))
    expect(remove_button.first).to_be_visible()


@then("I should not see remove buttons in the team members table")
def not_see_remove_buttons_in_table(page: Page):
    """Verify remove buttons are not visible in the team members table."""
    table = page.locator("table")
    remove_button = table.get_by_role("button", name=re.compile(r"^Remove .* from the team$"))
    expect(remove_button).to_have_count(0)


@then(parsers.parse('I should not see "{text}"'))
def not_see_text_on_page(page: Page, text: str):
    """Verify specific text is not visible on the page."""
    expect(page.locator("body")).not_to_contain_text(text)


@then(parsers.parse('I should see "{text}" after searching'))
def see_text_after_searching(page: Page, text: str):
    """Verify the search dropdown announced the text after searching.

    Checks the search's own live region, which holds the outcome of the last
    search. The page body is no use: the template always carries a hidden
    "No results found" element, so the body contains that text whatever the
    search found. No sleep: expect() retries until the announcement arrives.
    """
    expect(page.locator('.sr-only[aria-live="polite"]')).to_have_text(text)


@when(parsers.parse('I try to access the assembly details page for "{title}"'))
def try_access_assembly_details_page(page: Page, title: str, test_database):
    """Try to navigate directly to the assembly details page (may be unauthorized)."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    # Every scenario using this step has already created the assembly. Navigating
    # nowhere would leave the browser on the previous page, and the "redirected to
    # the dashboard" assertion that follows would pass without proving anything.
    assert assembly_id, f"No assembly titled {title!r} to try to access"
    page.goto(Urls.backoffice_assembly_url(assembly_id))
    page.wait_for_load_state("networkidle")


@when(parsers.parse('I try to access the assembly members page for "{title}"'))
def try_access_assembly_members_page(page: Page, title: str, test_database):
    """Try to navigate directly to the assembly members page (may be unauthorized)."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    assert assembly_id, f"No assembly titled {title!r} to try to access"
    page.goto(Urls.backoffice_members_assembly_url(assembly_id))
    page.wait_for_load_state("networkidle")


@then("I should be redirected to the dashboard")
def redirected_to_dashboard(page: Page):
    """Verify user was redirected to the backoffice dashboard."""
    expect(page).to_have_url(re.compile(r".*/backoffice/dashboard"))


# Google Sheet Configuration Tests


@given(parsers.parse('the assembly "{title}" has a gsheet configuration'))
def create_gsheet_config_for_assembly(title: str, admin_user, test_database):
    """Create a Google Sheet configuration for an assembly."""
    assembly_id = _assembly_name_id_cache.get(title)
    if not assembly_id:
        raise ValueError(f"Assembly '{title}' not found in test assemblies")

    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        add_assembly_gsheet(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly_id,
            url="https://docs.google.com/spreadsheets/d/test-sheet-id/edit",
            team="uk",
            select_registrants_tab="Respondents",
            select_targets_tab="Categories",
            replace_registrants_tab="Respondents",
            replace_targets_tab="Categories",
            already_selected_tab="Selected",
            id_column="",
            check_same_address=False,
            check_same_address_cols=[],
            generate_remaining_tab=False,
            columns_to_keep=[],
        )


# Selection Tab Tests


@when(parsers.parse('I visit the assembly selection page for "{title}"'))
def visit_assembly_selection_page(page: Page, title: str, test_database):
    """Navigate directly to the assembly selection page."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_selection_assembly_url(assembly_id))


@when(parsers.parse('I try to access the assembly selection page for "{title}"'))
def try_access_assembly_selection_page(page: Page, title: str, test_database):
    """Try to navigate directly to the assembly selection page (may be unauthorized)."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_selection_assembly_url(assembly_id))
        page.wait_for_load_state("networkidle")


@then("I should see the assembly selection page")
def see_assembly_selection_page(page: Page):
    """Verify we're on the assembly selection page."""
    expect(page).to_have_url(re.compile(r".*/backoffice/project/.*/selection"))


# Update Number to Select Tests


@given(parsers.parse('there is an assembly called "{title}" with number to select "{number}"'))
def create_test_assembly_with_number_to_select_quoted(title: str, number: str, admin_user, test_database):
    """Create a test assembly with a specific number_to_select for the admin user."""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        assembly = create_assembly(
            uow=uow,
            title=title,
            created_by_user_id=admin_user.id,
            number_to_select=int(number),
        )
    _assembly_name_id_cache.add_existing(title, assembly)


@when(parsers.parse('I visit the selection page for "{title}"'))
def visit_selection_page_for_assembly(page: Page, title: str, test_database):
    """Navigate directly to the selection page for a specific assembly."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_selection_assembly_url(assembly_id))
        page.wait_for_load_state("networkidle")


@when('I click the "Edit" link next to number to select')
def click_edit_number_to_select(page: Page):
    """Click the Edit link next to the number to select field on selection page."""
    # The edit link is typically a query param that shows the edit form
    edit_link = (
        page
        .locator("a[href*='edit_number=1'], a:has-text('Edit')")
        .filter(has=page.locator(":scope").locator("xpath=./ancestor::*[contains(., 'Panel size')]"))
        .first
    )
    if edit_link.count() == 0:
        # Fallback: try to find any edit link near the number to select section
        edit_link = page.locator("a[href*='edit_number']").first
    edit_link.click()
    page.wait_for_load_state("networkidle")


@when('I click the "Save" button')
def click_save_button(page: Page):
    """Click the Save button."""
    save_button = page.locator("button:has-text('Save'), input[type='submit'][value*='Save']").first
    save_button.click()
    page.wait_for_load_state("networkidle")


@when("I close the edit number modal")
def close_edit_number_modal(page: Page):
    """Dismiss the modal via its close (X) button, which calls the modal's close()."""
    page.locator("#edit-number-modal").get_by_role("button", name="Close").click()
    page.wait_for_load_state("networkidle")


@then("the edit number modal is no longer shown")
def edit_number_modal_not_shown(page: Page):
    """close() navigates back to the clean selection URL, so the modal (only
    rendered when ?edit_number=1) is gone entirely. If close() had errored the
    page would still carry edit_number=1 and the modal would remain."""
    expect(page.locator("#edit-number-modal")).to_have_count(0)


@then(parsers.parse('I should be on the selection page for "{title}"'))
def should_be_on_selection_page(page: Page, title: str, test_database):
    """Verify we're on the selection page for the specified assembly."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        expect(page).to_have_url(re.compile(rf".*/backoffice/project/{assembly_id}/selection"))


@then(parsers.parse('the number to select should be "{number}"'))
def number_to_select_should_be(page: Page, number: str):
    """Verify the number to select displays the expected value."""
    # Look for the number in the summary section or the field value
    page_content = page.content()
    assert number in page_content, f"Expected number to select '{number}' not found in page"


# CSV Upload Tests


@then(parsers.parse('I should see a "{tab_name}" tab in the assembly navigation'))
def see_tab_in_navigation(page: Page, tab_name: str):
    """Verify a specific tab is visible in the assembly navigation."""
    # Use the Project sections nav specifically to avoid matching breadcrumbs
    tab = page.locator("nav[aria-label='Project sections'] a, nav[aria-label='Project sections'] span").filter(
        has_text=tab_name
    )
    expect(tab).to_be_visible()


@then(parsers.parse('the "{tab_name}" tab should be enabled'))
def tab_should_be_enabled(page: Page, tab_name: str):
    """Verify a specific tab is enabled (shown as a clickable link)."""
    # Enabled tabs are rendered as anchor tags, not spans
    enabled_tab = page.locator("nav[aria-label='Project sections'] a").filter(has_text=tab_name)
    expect(enabled_tab).to_be_visible()


@then(parsers.parse('I should not see a "{tab_name}" tab in the assembly navigation'))
def should_not_see_tab_in_navigation(page: Page, tab_name: str):
    """Verify a specific tab is not visible in the assembly navigation."""
    tab = page.locator("nav[aria-label='Project sections'] a, nav[aria-label='Project sections'] span").filter(
        has_text=tab_name
    )
    expect(tab).to_have_count(0)


@when(parsers.parse('I visit the assembly targets page for "{title}"'))
def visit_assembly_targets_page(page: Page, title: str, test_database):
    """Navigate directly to the assembly targets page."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_targets_assembly_url(assembly_id))


@when(parsers.parse('I visit the assembly respondents page for "{title}"'))
def visit_assembly_respondents_page(page: Page, title: str, test_database):
    """Navigate directly to the assembly respondents page."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if assembly_id:
        page.goto(Urls.backoffice_respondents_assembly_url(assembly_id))


@given(parsers.parse('the assembly "{title}" has respondents uploaded'))
def assembly_has_respondents_uploaded(title: str, test_database):
    """Create respondents for an assembly to simulate CSV upload."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    if not assembly_id:
        return

    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)
    with uow:
        # Create sample respondents
        respondents = []
        for i in range(5):
            respondent = Respondent(
                assembly_id=uuid.UUID(assembly_id),
                external_id=f"test-{i}",
                attributes={"name": f"Test Person {i}", "Gender": "Male" if i % 2 == 0 else "Female"},
            )
            respondents.append(respondent)
        uow.respondents.bulk_add(respondents)
        uow.commit()


def _upload_card(page: Page, heading: str) -> Locator:
    """A Data tab upload card ("Targets" or "People"): the nearest rounded box around its heading."""
    return page.get_by_role("heading", name=heading, exact=True).locator(
        "xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' rounded-lg ')][1]"
    )


def _box(locator: Locator) -> dict[str, float]:
    expect(locator).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    box = locator.bounding_box()
    assert box is not None
    return dict(box)


def _example_link_box(page: Page, heading: str, name: str) -> dict[str, float]:
    # The hidden suffix that tells the two links apart in a list of links names the card.
    return _box(_upload_card(page, heading).get_by_role("link", name=f"{name} ({heading})", exact=True))


@when("I open the dialog to create targets from respondent data")
def open_create_targets_from_columns_dialog(page: Page):
    page.get_by_role("button", name="Create from respondent data").click()
    expect(page.get_by_role("dialog")).to_be_visible()


@then("the dialog covers the page header")
def dialog_covers_page_header(page: Page):
    """A dialog opened from inside a layer below the header would leave the header on top, and clickable."""
    header_is_on_top = page.locator("[data-sticky-header]").evaluate(
        """header => {
            const box = header.getBoundingClientRect();
            const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
            return header.contains(top);
        }"""
    )
    assert not header_is_on_top


@when(parsers.parse('I choose the respondent column "{column}"'))
def choose_respondent_column(page: Page, column: str):
    """Clicked by its label, the way the styled checkbox is reached on screen."""
    box = page.locator(f'input[name="columns"][value="{column}"]')
    page.locator("label.checkbox-container").filter(has=box).click()
    expect(box).to_be_checked()


@when("I add the selected categories")
def add_selected_categories(page: Page):
    page.get_by_role("button", name="Add selected targets").click()
    page.wait_for_load_state("networkidle")


# Organiser role: creating assemblies, and being confined to your own


def _login_organiser(page: Page, organiser_user) -> None:
    """Helper to log in as the organiser."""
    page.context.clear_cookies()
    page.goto(Urls.login)
    page.fill('input[name="email"]', organiser_user.email)
    page.fill('input[name="password"]', ORGANISER_PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_url(Urls.backoffice_dashboard)


@given("I am logged in as an organiser")
def logged_in_as_organiser(page: Page, organiser_user):
    """Log in as the organiser."""
    _login_organiser(page, organiser_user)


@given(parsers.parse('there is an assembly called "{title}" created by the organiser'))
def create_test_assembly_by_organiser(title: str, organiser_user, test_database):
    """Create an assembly the organiser owns, and therefore manages."""
    with SqlAlchemyUnitOfWork(test_database) as uow:
        assembly = create_assembly(uow=uow, title=title, created_by_user_id=organiser_user.id)
    _assembly_name_id_cache.add_existing(title, assembly)


@given(parsers.parse('there is a user "{email}"'))
def there_is_a_user(email: str, normal_user):
    """Make sure the standard normal user exists.

    `normal_user` is session scoped and only made when a scenario asks for it,
    so a scenario that searches for that account must say so, or it passes or
    fails depending on which scenarios ran before it.
    """
    assert email == normal_user.email, f"only the standard normal user is available, not {email}"


@when(parsers.parse('I create an assembly called "{title}"'))
def create_assembly_through_the_ui(page: Page, title: str, test_database):
    """Go through the create project dialog, taking the default at each step."""
    page.goto(f"{Urls.base}/backoffice/project/new")
    dialog = page.get_by_role("dialog", name="Create new project")
    dialog.get_by_label("Project title").fill(title)
    for landmark in ("#project-location", "#project-targets-source"):
        dialog.get_by_role("button", name="Next", exact=True).click()
        expect(dialog.locator(landmark)).to_be_visible()
    dialog.get_by_role("button", name="Save", exact=True).click()
    page.wait_for_url(re.compile(r".*/backoffice/project/[0-9a-f-]+$"))
    page.wait_for_load_state("networkidle")
    _assembly_name_id_cache.find_title(title, test_database)


@then(parsers.parse('I should see "{email}" in the search results'))
def see_email_in_search_results(page: Page, email: str):
    """Verify the autocomplete offered a specific account.

    No sleep: the typing step already waits out the debounce, and expect()
    retries until the listbox has the text or the timeout expires.
    """
    expect(page.locator("#user_id_listbox")).to_contain_text(email)


# Visual intro editor (features/backoffice-registration-visual-editor.feature)

VISUAL_INTRO = f"{INTRO_EDITOR} .ProseMirror"


def _png_base64(colour: tuple[int, int, int] = (12, 34, 56)) -> str:
    buffer = BytesIO()
    Image.new("RGB", (40, 30), colour).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _intro_value(page: Page) -> str:
    return page.evaluate("document.querySelector(\"textarea[name='intro_content']\").value")


@given(parsers.parse('there is an assembly called "{title}" with the intro "{intro}"'))
def create_assembly_with_intro(title: str, intro: str, admin_user, test_database):
    """A registration page whose intro is already saved."""
    create_test_assembly_with_registration_page(title, admin_user, test_database)
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        registration_page = page_for_assembly(uow, assembly_id)
        assert registration_page is not None
        update_registration_page_intro_html(uow, admin_user.id, registration_page.id, intro)


@given(parsers.parse('there is an assembly called "{title}" with an empty intro'))
def create_assembly_with_empty_intro(title: str, admin_user, test_database):
    """A registration page whose intro was emptied, for checking exactly what an edit writes."""
    create_assembly_with_intro(title, "", admin_user, test_database)


@when(parsers.parse('I visit the read-only registration intro for "{title}"'))
def visit_read_only_registration_intro(page: Page, title: str, test_database):
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=intro")


@when(parsers.parse('I type "{text}" into the visual intro editor'))
def type_into_visual_intro(page: Page, text: str):
    editor = page.locator(VISUAL_INTRO)
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    editor.click()
    page.keyboard.type(text)


@when(parsers.parse('I type "{text}" at the start of the visual intro editor'))
def type_at_start_of_visual_intro(page: Page, text: str):
    editor = page.locator(VISUAL_INTRO)
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    editor.focus()
    page.keyboard.press("ControlOrMeta+Home")
    page.keyboard.type(text)


@when(parsers.parse('I keep typing "{text}"'))
def keep_typing(page: Page, text: str):
    page.keyboard.type(text)


@when("I select everything in the visual intro editor")
def select_all_in_visual_intro(page: Page):
    page.locator(VISUAL_INTRO).focus()
    page.keyboard.press("ControlOrMeta+a")


@when(parsers.parse('I press the "{name}" toolbar button'))
def press_toolbar_button(page: Page, name: str):
    page.get_by_role("toolbar", name="Formatting").get_by_role("button", name=name, exact=True).click()


@when("I move focus back into the formatting toolbar")
def shift_tab_into_toolbar(page: Page):
    page.keyboard.press("Shift+Tab")
    focused_in_toolbar = page.evaluate("document.activeElement.closest('[role=toolbar]') !== null")
    assert focused_in_toolbar, "Shift+Tab from the editor should land in the formatting toolbar"


@when("I press Enter")
def press_enter(page: Page):
    page.keyboard.press("Enter")


@when(parsers.parse('I press "{keys}"'))
def press_keys(page: Page, keys: str):
    page.keyboard.press(keys)


def _wait_for_focus_in_visual_intro(page: Page) -> None:
    """Tiptap hands focus back to the editor on the next animation frame, after a menu or dialog closes."""
    page.wait_for_function(
        "(selector) => document.activeElement && document.activeElement.closest(selector) !== null",
        arg=VISUAL_INTRO,
        timeout=PLAYWRIGHT_TIMEOUT,
    )


@when("I jump to the formatting toolbar with Alt+F10")
def alt_f10_to_toolbar(page: Page):
    _wait_for_focus_in_visual_intro(page)
    page.keyboard.press("Alt+F10")
    focused_in_toolbar = page.evaluate("document.activeElement.closest('[role=toolbar]') !== null")
    assert focused_in_toolbar, "Alt+F10 from the editor should land in the formatting toolbar"


@when("I press Tab in the visual intro editor")
def tab_in_visual_intro(page: Page):
    _wait_for_focus_in_visual_intro(page)
    page.keyboard.press("Tab")


def _focused_label(page: Page) -> str:
    return page.evaluate("document.activeElement.textContent.trim()")


@when(parsers.parse('I move to the "{label}" toolbar button with the arrow keys'))
def arrow_to_toolbar_button(page: Page, label: str):
    toolbar = page.get_by_role("toolbar", name="Formatting")
    count = toolbar.locator("button[data-command]:not([role=menuitem])").count()
    for _ in range(count):
        if _focused_label(page) == label:
            return
        page.keyboard.press("ArrowRight")
    raise AssertionError(f'the arrow keys never reached the "{label}" toolbar button')


@when(parsers.parse('I choose "{label}" from the open menu with the arrow keys'))
def choose_from_open_menu(page: Page, label: str):
    menu = page.locator(f"{INTRO_EDITOR} [role=menu]")
    expect(menu).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    for _ in range(menu.get_by_role("menuitem").count()):
        if _focused_label(page) == label:
            page.keyboard.press("Enter")
            expect(menu).to_be_hidden()
            return
        page.keyboard.press("ArrowDown")
    raise AssertionError(f'the arrow keys never reached the "{label}" menu item')


@when(parsers.parse('I upload the image "{name}" with the alt text "{alt}" in the upload dialog'))
def upload_image_in_dialog(page: Page, name: str, alt: str):
    dialog = page.get_by_role("dialog", name="Upload image")
    expect(dialog).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    page.locator("#image-upload-file").set_input_files(
        # A colour of its own, so the server does not take it for an earlier upload of the same bytes.
        files=[
            {
                "name": name,
                "mimeType": "image/png",
                "buffer": base64.b64decode(_png_base64((sum(map(ord, alt)) % 256, 0, 0))),
            }
        ]
    )
    page.locator("#image-upload-alt").fill(alt)
    dialog.get_by_role("button", name="Upload").press("Enter")
    expect(dialog).to_have_count(0, timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.locator(f'{VISUAL_INTRO} img[alt="{alt}"]')).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the intro should hold one table row with the images "{first}" and "{second}"'))
def intro_holds_image_row(page: Page, first: str, second: str):
    cells = page.evaluate(
        """(html) => {
            const t = document.createElement("template");
            t.innerHTML = html;
            return Array.from(t.content.querySelectorAll("table tr"), (row) =>
                Array.from(row.children, (cell) => Array.from(cell.querySelectorAll("img"), (img) => img.alt)));
        }""",
        _intro_value(page),
    )
    assert cells == [[[first], [second]]], f"expected one row of two images, the intro holds {cells}"


@when("I switch the intro editor to its HTML view")
def switch_intro_to_html(page: Page):
    page.locator(INTRO_EDITOR).get_by_role("button", name="HTML", exact=True).click()


@when("I switch the intro editor to its Visual view")
def switch_intro_to_visual(page: Page):
    page.locator(INTRO_EDITOR).get_by_role("button", name="Visual", exact=True).click()


@when(parsers.parse('I enter "{html}" in the intro HTML view'))
def enter_in_intro_html_view(page: Page, html: str):
    """Replace the HTML view's content. insert_text avoids CodeMirror auto-closing the tags as they are typed."""
    content = page.locator(f"{INTRO_EDITOR} .cm-content")
    expect(content).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    content.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(html)


@then(parsers.parse('the intro HTML view should contain "{html}"'))
def intro_html_view_contains(page: Page, html: str):
    switch_intro_to_html(page)
    expect(page.locator(f"{INTRO_EDITOR} .cm-content")).to_contain_text(html, timeout=PLAYWRIGHT_TIMEOUT)


@then("the intro editor should still be in its HTML view")
def intro_still_in_html_view(page: Page):
    html_button = page.locator(INTRO_EDITOR).get_by_role("button", name="HTML", exact=True)
    expect(html_button).to_have_attribute("aria-pressed", "true")
    expect(page.locator(VISUAL_INTRO)).to_be_hidden()


@then("the intro editor should explain that the HTML stays in the HTML view")
def intro_explains_refusal(page: Page):
    notice = page.locator(f"{INTRO_EDITOR} [data-rich-editor-notice]")
    expect(notice).to_be_visible()
    expect(notice).to_have_attribute("role", "status")
    expect(notice).to_contain_text("so it stays in HTML")


@then(parsers.parse('the intro should hold "{html}"'))
def intro_holds(page: Page, html: str):
    expect(page.locator("textarea[name='intro_content']")).to_have_value(html, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the intro should hold "{html}" laid out on lines'))
def intro_holds_laid_out(page: Page, html: str):
    """The intro's HTML, allowing the line breaks and indents the HTML formatter puts between tags."""
    tags = re.split(r"(?<=>)(?=<)", html)
    pattern = re.compile("^" + r"\s*".join(re.escape(tag) for tag in tags) + "$")
    expect(page.locator("textarea[name='intro_content']")).to_have_value(pattern, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('"{text}" should be highlighted as a variable'))
def variable_highlighted(page: Page, text: str):
    expect(page.locator(f"{VISUAL_INTRO} .rich-editor__variable")).to_have_text(text)


# Builds a PNG file in the page and sends it to the editor in the event a drag from a
# file manager, or a paste of a copied image, would raise.
_SEND_IMAGE_FILE = """(target, {name, data, kind}) => {
    const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
    const transfer = new DataTransfer();
    transfer.items.add(new File([bytes], name, { type: "image/png" }));
    if (kind === "paste") {
        target.dispatchEvent(new ClipboardEvent("paste", {
            clipboardData: transfer, bubbles: true, cancelable: true,
        }));
        return;
    }
    const box = target.getBoundingClientRect();
    target.dispatchEvent(new DragEvent("drop", {
        dataTransfer: transfer, bubbles: true, cancelable: true,
        clientX: box.left + 10, clientY: box.top + 10,
    }));
}"""


def _send_image_file(page: Page, name: str, kind: str) -> None:
    editor = page.locator(VISUAL_INTRO)
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    editor.evaluate(_SEND_IMAGE_FILE, {"name": name, "data": _png_base64(), "kind": kind})


@when(parsers.parse('I drop an image file called "{name}" into the visual intro editor'))
def drop_image_into_visual_intro(page: Page, name: str):
    _send_image_file(page, name, "drop")


@when(parsers.parse('I paste an image file called "{name}" into the visual intro editor'))
def paste_image_into_visual_intro(page: Page, name: str):
    _send_image_file(page, name, "paste")


@then(parsers.parse('the image upload dialog should show "{name}"'))
def upload_dialog_shows(page: Page, name: str):
    dialog = page.get_by_role("dialog", name="Upload image")
    expect(dialog).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(dialog).to_contain_text(name)


@then(parsers.parse('the image upload file field should hold "{name}"'))
def upload_file_field_holds(page: Page, name: str):
    """The field itself, not just the name shown under it, so the dialog doesn't read "No file chosen"."""
    field = page.locator("#image-upload-file")
    expect(field).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    assert field.evaluate("(input) => Array.from(input.files, (file) => file.name)") == [name]


@when(parsers.parse('I copy the image "{alt}" from the assets panel'))
def copy_image_from_assets(page: Page, alt: str):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.get_by_role("button", name=f"Copy <img> snippet for {alt}").click()
    expect(page.get_by_role("status").filter(has_text="Snippet copied to clipboard")).to_be_visible(
        timeout=PLAYWRIGHT_TIMEOUT
    )


@when("I paste into the visual intro editor")
def paste_into_visual_intro(page: Page):
    page.locator(VISUAL_INTRO).click()
    page.keyboard.press("ControlOrMeta+V")


@when(parsers.parse('I give the image the alt text "{alt}" and upload it'))
def give_image_alt_text_and_upload(page: Page, alt: str):
    dialog = page.get_by_role("dialog", name="Upload image")
    page.locator("#image-upload-alt").fill(alt)
    dialog.get_by_role("button", name="Upload").click()
    expect(dialog).to_have_count(0, timeout=PLAYWRIGHT_TIMEOUT)


def _image_loaded(image) -> bool:
    return image.evaluate("(img) => img.complete && img.naturalWidth > 0")


@then(parsers.parse('the visual intro editor should show the image "{alt}"'))
def visual_intro_shows_image(page: Page, alt: str):
    image = page.locator(f'{VISUAL_INTRO} img[alt="{alt}"]')
    expect(image).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(image).to_have_attribute("src", re.compile(r"^/register-assets/images/"))
    page.wait_for_function(
        "(alt) => { const i = document.querySelector(`.ProseMirror img[alt='${alt}']`); return i && i.complete; }",
        arg=alt,
    )
    assert _image_loaded(image), "the inserted image should load, not show as broken"


@then(parsers.parse('the assets panel should list the image "{name}"'))
def assets_panel_lists_image(page: Page, name: str):
    expect(page.locator("aside").get_by_text(name, exact=True)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


def _preview_frame(page: Page):
    page.get_by_role("tab", name=re.compile("Preview")).click()
    return page.frame_locator('iframe[title="Registration page preview"]')


@then(parsers.parse('the registration preview should show a level 2 heading "{text}"'))
def preview_shows_h2(page: Page, text: str):
    expect(_preview_frame(page).get_by_role("heading", level=2, name=text)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the registration preview should show the paragraph "{text}" centred'))
def preview_shows_centred_paragraph(page: Page, text: str):
    paragraph = _preview_frame(page).get_by_text(text, exact=True)
    expect(paragraph).to_have_css("text-align", "center", timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the registration preview should show the image "{alt}"'))
def preview_shows_image(page: Page, alt: str):
    image = _preview_frame(page).get_by_role("img", name=alt)
    expect(image).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    image.evaluate("(img) => img.decode()")
    assert _image_loaded(image), "the image should load in the preview, not show as broken"


# The width an image had in the editor before a drag, keyed by its alt text.
_widths_before_drag: dict[str, float] = {}


def _visual_intro_image(page: Page, alt: str):
    image = page.locator(f'{VISUAL_INTRO} img[alt="{alt}"]')
    expect(image).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    image.evaluate("(img) => img.decode()")
    return image


@when(parsers.parse('I drag the bottom-right corner of the image "{alt}" {distance:d} pixels to the left'))
def drag_image_corner(page: Page, alt: str, distance: int):
    image = _visual_intro_image(page, alt)
    # The wizard footer sticks to the bottom of the panel, over whatever scrolls under it,
    # so bring the image to the middle of the panel first, as a person would scroll to it.
    image.evaluate("(img) => img.scrollIntoView({block: 'center'})")
    image.hover()
    handle = page.locator(f'{VISUAL_INTRO} [data-resize-handle="bottom-right"]')
    expect(handle).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    image_box = image.bounding_box()
    handle_box = handle.bounding_box()
    assert image_box is not None and handle_box is not None
    _widths_before_drag[alt] = image_box["width"]
    x = handle_box["x"] + handle_box["width"] / 2
    y = handle_box["y"] + handle_box["height"] / 2
    # Something drawn over the handle would take the press, and the drag would do nothing.
    covering = page.evaluate(
        """([x, y]) => {
            const el = document.elementFromPoint(x, y);
            return el && el.closest("[data-resize-handle]") ? "" : (el ? el.outerHTML.slice(0, 80) : "nothing");
        }""",
        [x, y],
    )
    assert not covering, f"the corner handle is covered by {covering}"
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - distance / 2, y, steps=5)
    page.mouse.move(x - distance, y, steps=5)
    page.mouse.up()


@then(parsers.parse('the intro image "{alt}" should be {distance:d} pixels narrower and keep its shape'))
def intro_image_narrower(page: Page, alt: str, distance: int):
    image = _visual_intro_image(page, alt)
    natural_ratio = image.evaluate("(img) => img.naturalWidth / img.naturalHeight")
    _wait_for_saved_image(page, alt, "(width, height) => width !== null && height !== null")
    saved = _saved_image_size(page, alt)
    width, height = int(saved["width"]), int(saved["height"])
    assert width == pytest.approx(_widths_before_drag[alt] - distance, abs=3)
    assert width / height == pytest.approx(natural_ratio, rel=0.03)


def _wait_for_saved_image(page: Page, alt: str, predicate: str) -> None:
    """Wait until the saved <img> with this alt text passes `predicate`, a JS function of its
    width and height attributes, so a check does not read the HTML before the editor writes it."""
    page.wait_for_function(
        f"""(alt) => {{
            const html = document.querySelector("textarea[name='intro_content']").value;
            const doc = new DOMParser().parseFromString(html, "text/html");
            const img = doc.querySelector(`img[alt='${{alt}}']`);
            return img !== null && ({predicate})(img.getAttribute("width"), img.getAttribute("height"));
        }}""",
        arg=alt,
        timeout=PLAYWRIGHT_TIMEOUT,
    )


def _saved_image_size(page: Page, alt: str) -> dict:
    return page.evaluate(
        """(alt) => {
            const html = document.querySelector("textarea[name='intro_content']").value;
            const doc = new DOMParser().parseFromString(html, "text/html");
            const img = doc.querySelector(`img[alt='${alt}']`);
            return { width: img.getAttribute("width"), height: img.getAttribute("height") };
        }""",
        alt,
    )


@when(parsers.parse('I select the image "{alt}" in the visual intro editor with the arrow keys'))
def select_image_with_arrow_keys(page: Page, alt: str):
    """The image ends the line, so End then the left arrow lands on it rather than in the text."""
    _visual_intro_image(page, alt)
    page.locator(VISUAL_INTRO).click()
    page.keyboard.press("End")
    page.keyboard.press("ArrowLeft")
    expect(page.locator(f'{VISUAL_INTRO} .ProseMirror-selectednode img[alt="{alt}"]')).to_have_count(1)


@when(parsers.parse('I double-click the image "{alt}" in the visual intro editor'))
def double_click_image(page: Page, alt: str):
    _visual_intro_image(page, alt).dblclick()


@when(parsers.parse('I enter the width "{width}" in the image size dialog and press Enter'))
def enter_image_width(page: Page, width: str):
    field = page.get_by_role("dialog", name="Image size").get_by_label("Width in pixels")
    expect(field).to_be_focused(timeout=PLAYWRIGHT_TIMEOUT)
    page.keyboard.type(width)
    page.keyboard.press("Enter")
    expect(page.get_by_role("dialog", name="Image size")).to_have_count(0, timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I press the "{label}" button in the image size dialog'))
def press_image_size_dialog_button(page: Page, label: str):
    dialog = page.get_by_role("dialog", name="Image size")
    dialog.get_by_role("button", name=label, exact=True).click()
    expect(dialog).to_have_count(0, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the image size dialog should show the width "{width}"'))
def image_size_dialog_shows(page: Page, width: str):
    field = page.get_by_role("dialog", name="Image size").get_by_label("Width in pixels")
    expect(field).to_be_focused(timeout=PLAYWRIGHT_TIMEOUT)
    expect(field).to_have_value(width)


@then(parsers.parse('the intro image "{alt}" should be {width:d} pixels wide and keep its shape'))
def intro_image_sized(page: Page, alt: str, width: int):
    natural_ratio = _visual_intro_image(page, alt).evaluate("(img) => img.naturalWidth / img.naturalHeight")
    _wait_for_saved_image(page, alt, f"(width) => width === '{width}'")
    saved = _saved_image_size(page, alt)
    assert saved["height"] is not None, saved
    assert width / int(saved["height"]) == pytest.approx(natural_ratio, rel=0.03)
    shown = page.locator(f'{VISUAL_INTRO} img[alt="{alt}"]').bounding_box()
    assert shown is not None and shown["width"] == pytest.approx(width, abs=1)


@then(parsers.parse('the intro image "{alt}" should have no size'))
def intro_image_has_no_size(page: Page, alt: str):
    _wait_for_saved_image(page, alt, "(width, height) => width === null && height === null")


@then(parsers.parse('the image "{alt}" in the visual intro editor should have no resize handles'))
def visual_intro_image_has_no_handles(page: Page, alt: str):
    _visual_intro_image(page, alt).hover()
    expect(page.locator(f"{VISUAL_INTRO} [data-resize-handle]")).to_have_count(0)


@when(parsers.parse('I view the registration form preview for "{title}" on a phone-sized screen'))
def view_form_preview_on_phone(page: Page, title: str, test_database):
    """The preview route renders the public template, so it carries the public page's CSS."""
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto(f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}/form-preview")


@then(parsers.parse('the image "{alt}" should fit the page and keep its shape'))
def image_fits_and_keeps_shape(page: Page, alt: str):
    image = page.get_by_role("img", name=alt)
    expect(image).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    image_box = image.bounding_box()
    main_box = page.locator("main").bounding_box()
    assert image_box is not None and main_box is not None
    assert image_box["width"] <= main_box["width"], "the image should not be wider than the page"
    image.evaluate("(img) => img.decode()")
    natural_ratio = image.evaluate("(img) => img.naturalWidth / img.naturalHeight")
    assert image_box["width"] / image_box["height"] == pytest.approx(natural_ratio, rel=0.02)


@then(parsers.parse('the visual intro editor should show a level 1 heading "{text}"'))
def visual_intro_shows_h1(page: Page, text: str):
    expect(page.locator(VISUAL_INTRO).get_by_role("heading", level=1, name=text)).to_be_visible(
        timeout=PLAYWRIGHT_TIMEOUT
    )


@then("the visual intro editor should not be editable")
def visual_intro_not_editable(page: Page):
    expect(page.locator(VISUAL_INTRO)).to_have_attribute("contenteditable", "false")


@then("there should be no formatting toolbar")
def no_formatting_toolbar(page: Page):
    expect(page.get_by_role("toolbar", name="Formatting")).to_have_count(0)


# Visual auto-reply email editor (features/backoffice-registration-email-editor.feature)

EMAIL_EDITOR = "[data-rich-editor-for='template_body_html']"
VISUAL_EMAIL = f"{EMAIL_EDITOR} .ProseMirror"


def _email_section_url(title: str, test_database, edit: bool) -> str:
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    suffix = "&edit=1" if edit else ""
    return f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=email{suffix}"


@given(parsers.parse('there is an assembly called "{title}" with the auto-reply body "{body}"'))
def create_assembly_with_auto_reply(title: str, body: str, admin_user, test_database):
    """A registration page whose auto-reply email is already saved."""
    create_test_assembly_with_registration_page(title, admin_user, test_database)
    assembly_id = uuid.UUID(str(_assembly_name_id_cache.find_title(title, test_database)))
    with SqlAlchemyUnitOfWork(test_database) as uow:
        template_id = create_email_template(
            uow, admin_user.id, assembly_id, name="Registration auto-reply", subject="Thanks", body_html=body
        ).id
    with SqlAlchemyUnitOfWork(test_database) as uow:
        assign_auto_reply_template(uow, admin_user.id, assembly_id, template_id)


@when(parsers.parse('I visit the auto-reply email editor for "{title}"'))
def visit_auto_reply_email_editor(page: Page, title: str, test_database):
    page.goto(_email_section_url(title, test_database, edit=True))


@when(parsers.parse('I visit the read-only auto-reply email for "{title}"'))
def visit_read_only_auto_reply_email(page: Page, title: str, test_database):
    page.goto(_email_section_url(title, test_database, edit=False))


@when("I select everything in the visual email editor")
def select_all_in_visual_email(page: Page):
    editor = page.locator(VISUAL_EMAIL)
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    editor.focus()
    page.keyboard.press("ControlOrMeta+a")


@when(parsers.parse('I apply the link address "{href}"'))
def apply_link_address(page: Page, href: str):
    field = page.locator("#link-modal-url")
    expect(field).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    field.fill(href)
    page.get_by_role("dialog", name="Link").get_by_role("button", name="Apply", exact=True).click()


@then(parsers.parse('the link dialog should say "{text}"'))
def link_dialog_says(page: Page, text: str):
    expect(page.get_by_role("dialog", name="Link")).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the email body should link to "{href}"'))
def email_body_links_to(page: Page, href: str):
    expect(page.locator("#link-modal-url")).to_be_hidden(timeout=PLAYWRIGHT_TIMEOUT)
    expect(page.locator(f'{VISUAL_EMAIL} a[href="{href}"]')).to_have_count(1)
    body = page.evaluate("document.querySelector(\"textarea[name='template_body_html']\").value")
    assert f'href="{href}"' in body


@then(parsers.parse('the email HTML view should contain "{html}"'))
def email_html_view_contains(page: Page, html: str):
    page.locator(EMAIL_EDITOR).get_by_role("button", name="HTML", exact=True).click()
    expect(page.locator(f"{EMAIL_EDITOR} .cm-content")).to_contain_text(html, timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I set replies to go to "{name}" at "{email}"'))
def set_replies_go_to(page: Page, name: str, email: str):
    page.get_by_label("Reply-to name", exact=True).fill(name)
    page.get_by_label("Reply-to email address", exact=True).fill(email)


@then(parsers.parse('replies should go to "{name}" at "{email}"'))
def replies_go_to(page: Page, name: str, email: str):
    # Out of edit mode the saved values are shown as text, with no inputs to type in.
    panel = page.locator("#reg-steps-panel-email")
    expect(panel.get_by_text(name, exact=True)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(panel.get_by_text(email, exact=True)).to_be_visible()
    expect(page.locator('input[name="template_reply_to_name"]')).to_have_count(0)
    expect(page.locator('input[name="template_reply_to_email"]')).to_have_count(0)


@when(parsers.parse('I untick "{label}"'))
def untick_checkbox(page: Page, label: str):
    checkbox = page.get_by_role("checkbox", name=label, exact=True)
    expect(checkbox).to_be_checked(timeout=PLAYWRIGHT_TIMEOUT)
    checkbox.uncheck()


@then("the auto-reply should be shown as off")
def auto_reply_shown_as_off(page: Page):
    """Back in the read-only view: the checkbox is unticked and the notice replaces any warnings."""
    checkbox = page.get_by_role("checkbox", name="Send auto-reply email", exact=True)
    expect(checkbox).not_to_be_checked(timeout=PLAYWRIGHT_TIMEOUT)
    expect(checkbox).to_be_disabled()
    expect(page.get_by_role("status").filter(has_text="The auto-reply is off.")).to_be_visible()
    expect(page.get_by_text("Auto-reply cannot be sent")).to_have_count(0)


@then(parsers.parse('the formatting toolbar should offer "{name}"'))
def toolbar_offers(page: Page, name: str):
    toolbar = page.get_by_role("toolbar", name="Formatting")
    expect(toolbar.get_by_role("button", name=name, exact=True)).to_have_count(1, timeout=PLAYWRIGHT_TIMEOUT)


@then(parsers.parse('the formatting toolbar should not offer "{name}"'))
def toolbar_does_not_offer(page: Page, name: str):
    toolbar = page.get_by_role("toolbar", name="Formatting")
    expect(toolbar).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    expect(toolbar.get_by_role("button", name=name, exact=True)).to_have_count(0)


@then("the email editor should be in its HTML view, saying why")
def email_editor_in_html_view(page: Page):
    editor = page.locator(EMAIL_EDITOR)
    expect(editor.get_by_role("button", name="HTML", exact=True)).to_have_attribute(
        "aria-pressed", "true", timeout=PLAYWRIGHT_TIMEOUT
    )
    expect(page.locator(VISUAL_EMAIL)).to_be_hidden()
    expect(editor.locator("[data-rich-editor-notice]")).to_contain_text("so it opens as HTML")


@then(parsers.parse('the visual email editor should show "{text}"'))
def visual_email_shows(page: Page, text: str):
    expect(page.locator(VISUAL_EMAIL)).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@then("the visual email editor should not be editable")
def visual_email_not_editable(page: Page):
    expect(page.locator(VISUAL_EMAIL)).to_have_attribute("contenteditable", "false")


# 19px is GOV.UK's body text size from tablet width up; the backoffice body text is smaller.
GOVUK_BODY_FONT_SIZE = "19px"


def _visual_paragraph(page: Page) -> Locator:
    paragraph = page.locator(f"{VISUAL_INTRO} p").first
    expect(paragraph).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    return paragraph


@then("the paragraph in the visual intro editor should use the GOV.UK body font size")
def visual_paragraph_is_govuk(page: Page):
    expect(_visual_paragraph(page)).to_have_css("font-size", GOVUK_BODY_FONT_SIZE, timeout=PLAYWRIGHT_TIMEOUT)


@then("the paragraph in the visual intro editor should not use the GOV.UK body font size")
def visual_paragraph_is_not_govuk(page: Page):
    expect(_visual_paragraph(page)).not_to_have_css("font-size", GOVUK_BODY_FONT_SIZE, timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I choose the "{label}" intro style'))
def choose_intro_style(page: Page, label: str):
    page.get_by_role("radio", name=label).check()


@then(parsers.parse('the registration preview should show the paragraph "{text}" with the class "{css_class}"'))
def preview_paragraph_has_class(page: Page, text: str, css_class: str):
    paragraph = _preview_frame(page).locator("p", has_text=text)
    expect(paragraph).to_have_class(re.compile(rf"\b{css_class}\b"), timeout=PLAYWRIGHT_TIMEOUT)


# Thank-you step (features/backoffice-registration-thank-you.feature)

THANK_YOU_EDITOR = "[data-rich-editor-for='thank_you_html']"
VISUAL_THANK_YOU = f"{THANK_YOU_EDITOR} .ProseMirror"


def _thank_you_step_url(title: str, test_database, edit: bool = False) -> str:
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    url = f"{Urls.base}/backoffice/project/{assembly_id}/registration/{slug}?section=thank-you"
    return url + "&edit=1" if edit else url


@given(parsers.parse('there is an assembly called "{title}" with its own thank-you page "{html}"'))
def create_assembly_with_own_thank_you(title: str, html: str, admin_user, test_database):
    create_test_assembly_with_registration_page(title, admin_user, test_database)
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        registration_page = page_for_assembly(uow, assembly_id)
        assert registration_page is not None
        update_thank_you_html(uow, admin_user.id, registration_page.id, html)


@when(parsers.parse('I visit the thank-you step for "{title}"'))
def visit_thank_you_step(page: Page, title: str, test_database):
    page.goto(_thank_you_step_url(title, test_database))


@when(parsers.parse('I visit the thank-you step for "{title}" in edit mode'))
def visit_thank_you_step_editing(page: Page, title: str, test_database):
    page.goto(_thank_you_step_url(title, test_database, edit=True))


@when("I fill the thank-you page with starter content")
def fill_thank_you_starter(page: Page):
    page.get_by_role("button", name="Fill with starter content", exact=True).click()
    expect(page.locator("#reg-steps-panel-thank-you")).to_contain_text(
        "Thank you for registering", timeout=PLAYWRIGHT_TIMEOUT
    )


@when("I click Edit on the thank-you step")
def click_edit_on_thank_you_step(page: Page):
    page.locator("#reg-steps-panel-thank-you").get_by_role("button", name="Edit", exact=True).click()
    page.wait_for_url(lambda url: "edit=1" in url, timeout=PLAYWRIGHT_TIMEOUT)


@then("the thank-you editor should be in its Visual view")
def thank_you_editor_in_visual_view(page: Page):
    editor = page.locator(THANK_YOU_EDITOR)
    expect(editor.get_by_role("button", name="Visual", exact=True)).to_have_attribute(
        "aria-pressed", "true", timeout=PLAYWRIGHT_TIMEOUT
    )
    expect(page.locator(VISUAL_THANK_YOU)).to_be_visible()
    expect(editor.locator("[data-rich-editor-notice]")).to_be_hidden()


@when(parsers.parse('I type "{text}" at the start of the visual thank-you editor'))
def type_at_start_of_visual_thank_you(page: Page, text: str):
    editor = page.locator(VISUAL_THANK_YOU)
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    editor.locator("p.govuk-body").first.click()
    page.keyboard.press("Home")
    page.keyboard.type(text)


@when(parsers.parse('I open the public thank-you page for "{title}"'))
def open_public_thank_you_page(page: Page, title: str, test_database):
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    page.goto(f"{Urls.base}/register/{_page_slug(assembly_id, test_database)}/thank-you")


@then(parsers.parse('the public page should show "{text}"'))
def public_page_shows(page: Page, text: str):
    expect(page.locator("main")).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I follow the "{name}" link'))
def follow_link(page: Page, name: str):
    page.get_by_role("link", name=name, exact=True).click()


@then(parsers.parse('I should be on the public registration form for "{title}"'))
def on_public_registration_form(page: Page, title: str, test_database):
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    slug = _page_slug(assembly_id, test_database)
    page.wait_for_url(f"{Urls.base}/register/{slug}", timeout=PLAYWRIGHT_TIMEOUT)


@then("the thank-you editor should be shown")
def thank_you_editor_shown(page: Page):
    expect(page.locator(THANK_YOU_EDITOR)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then("the thank-you editor should be hidden")
def thank_you_editor_hidden(page: Page):
    expect(page.locator(THANK_YOU_EDITOR)).to_be_hidden(timeout=PLAYWRIGHT_TIMEOUT)


@then("the Assets panel should be shown")
def assets_panel_shown(page: Page):
    expect(page.get_by_role("heading", name="Assets", exact=True)).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)


@then("the Assets panel should be hidden")
def assets_panel_hidden(page: Page):
    expect(page.get_by_role("heading", name="Assets", exact=True)).to_be_hidden(timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I choose the "{label}" option'))
def choose_option(page: Page, label: str):
    page.get_by_role("radio", name=label).check()


@then(parsers.parse('the visual thank-you editor should show "{text}"'))
def visual_thank_you_shows(page: Page, text: str):
    expect(page.locator(VISUAL_THANK_YOU)).to_contain_text(text, timeout=PLAYWRIGHT_TIMEOUT)


@when(parsers.parse('I type "{text}" into the visual thank-you editor'))
def type_into_visual_thank_you(page: Page, text: str):
    editor = page.locator(VISUAL_THANK_YOU)
    expect(editor).to_be_visible(timeout=PLAYWRIGHT_TIMEOUT)
    editor.click()
    page.keyboard.type(text)


# All projects


def _all_projects_row(page: Page, title: str) -> Locator:
    return page.locator("#projects-table tbody tr").filter(has=page.get_by_role("link", name=title, exact=True))


@when("I open All projects from the account menu")
def open_all_projects(page: Page):
    """The home page has no button for it: Site Admin, in the account menu, opens on the Projects tab."""
    page.goto(Urls.backoffice_dashboard)
    page.locator("#account-menu-toggle").click()
    page.get_by_role("link", name="Site Admin", exact=True).click()
    expect(page.get_by_role("heading", name="Site Admin", level=1)).to_be_visible()
    expect(page.get_by_role("tab", name="Projects", exact=True)).to_have_attribute("aria-selected", "true")


@then(parsers.parse('the All projects table lists "{title}" without the member tag'))
def all_projects_lists_without_member(page: Page, title: str):
    row = _all_projects_row(page, title)
    expect(row).to_have_count(1)
    expect(row.get_by_text("Member", exact=True)).to_have_count(0)


@then(parsers.parse('the All projects table lists "{title}" with the member tag'))
def all_projects_lists_with_member(page: Page, title: str):
    row = _all_projects_row(page, title)
    expect(row).to_have_count(1)
    expect(row.get_by_text("Member", exact=True)).to_be_visible()


@then(parsers.parse('the All projects table does not list "{title}"'))
def all_projects_does_not_list(page: Page, title: str):
    expect(page.get_by_role("link", name=title, exact=True)).to_have_count(0)


@when(parsers.parse('I choose "{action}" in the row menu of "{title}"'))
def choose_row_action(page: Page, action: str, title: str):
    row = _all_projects_row(page, title)
    row.get_by_role("button", name=f"Actions for {title}").click()
    row.get_by_role("menuitem", name=action).click()


@when("I confirm archiving the project")
def confirm_archiving(page: Page):
    dialog = page.get_by_role("alertdialog", name="Archive this project?")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Archive project", exact=True).click()


@when("I filter All projects to archived projects")
def filter_archived(page: Page):
    page.locator("#filter-status").select_option("archived")
    page.get_by_role("button", name="Apply filters", exact=True).click()


@given(parsers.parse('"{title}" has a registration page at "{slug}"'))
def assembly_has_registration_page_at(title: str, slug: str, admin_user, test_database):
    assembly_id = _assembly_name_id_cache.find_title(title, test_database)
    with SqlAlchemyUnitOfWork(test_database) as uow:
        created = create_registration_page_with_slugs(
            uow=uow, user_id=admin_user.id, assembly_id=uuid.UUID(assembly_id), name="Registration page"
        )
        # The service hands back a detached copy; the slug is set on the stored page.
        registration_page = uow.registration_pages.get(created.id)
        assert registration_page is not None
        registration_page.update_slugs(url_slug=slug)
        uow.commit()


@when(parsers.parse('I search All projects for the address of the registration page "{slug}"'))
def search_all_projects_for_page_address(page: Page, slug: str):
    """Paste the page's whole address, as someone whose slug clashes would."""
    page.get_by_role("textbox", name="Search", exact=True).fill(f"{Urls.base}/register/{slug}")
    page.get_by_role("button", name="Apply filters", exact=True).click()


@when(parsers.parse('I sort All projects by the "{column}" column'))
def sort_all_projects_by_column(page: Page, column: str):
    page.locator("#projects-table thead").get_by_role("link", name=column, exact=True).click()


@then(parsers.parse('the "{column}" column header says the table is sorted {direction}'))
def column_header_says_sorted(page: Page, column: str, direction: str):
    expect(page.get_by_role("columnheader", name=column, exact=True)).to_have_attribute("aria-sort", direction)


@then(parsers.parse('"{first}" comes before "{second}" in the All projects table'))
def comes_before_in_all_projects(page: Page, first: str, second: str):
    titles = page.locator("#projects-table tbody tr td:first-child a").all_inner_texts()
    assert titles.index(first) < titles.index(second), titles


@when(parsers.parse('I filter All projects to the team member "{email}"'))
def filter_by_team_member(page: Page, email: str):
    """Type part of the address, pick the user from the dropdown, and apply."""
    page.get_by_role("combobox", name="Team member's email").fill(email.partition("@")[0])
    page.get_by_role("option", name=email).click()
    page.get_by_role("button", name="Apply filters", exact=True).click()


@then(parsers.parse('the team member filter shows "{email}"'))
def team_member_filter_shows(page: Page, email: str):
    expect(page.get_by_role("combobox", name="Team member's email")).to_have_value(email)


@then(parsers.parse('the page address does not contain "{text}"'))
def page_address_does_not_contain(page: Page, text: str):
    """The filter travels as a user id, so that no email address is left in a URL."""
    expect(page).to_have_url(re.compile(r"/admin/projects\?.*member=[0-9a-f-]{36}"))
    assert text not in unquote(page.url)


@when("I clear the team member filter")
def clear_team_member_filter(page: Page):
    """Clearing resubmits the form, so the table comes back unfiltered without Apply."""
    page.get_by_role("button", name="Clear email", exact=True).click()
    expect(page.get_by_role("combobox", name="Team member's email")).to_have_value("")


# Your projects: the cards' menu and the Active / Archived toggle


def _project_card(page: Page, title: str) -> Locator:
    return page.locator(".assembly-card").filter(has=page.get_by_role("link", name=title, exact=True))


@when(parsers.parse('I choose "{action}" in the card menu of "{title}"'))
def choose_card_action(page: Page, action: str, title: str):
    """Open the card's menu from the keyboard, as its WAI-ARIA menu button allows, and pick the item."""
    card = _project_card(page, title)
    kebab = card.get_by_role("button", name=f"Actions for {title}")
    kebab.focus()
    page.keyboard.press("Enter")
    item = card.get_by_role("menuitem", name=action)
    expect(item).to_be_focused()
    page.keyboard.press("Enter")


@when("I confirm unarchiving the project")
def confirm_unarchiving(page: Page):
    dialog = page.get_by_role("alertdialog", name="Unarchive this project?")
    expect(dialog).to_be_visible()
    # Unarchiving can be undone too, so the action takes the focus.
    expect(dialog.get_by_role("button", name="Unarchive project", exact=True)).to_be_focused()
    dialog.get_by_role("button", name="Unarchive project", exact=True).click()
    page.wait_for_load_state("networkidle")


@when(parsers.parse('I choose the "{view}" view of Your projects'))
def choose_your_projects_view(page: Page, view: str):
    page.get_by_role("navigation", name="Show projects").get_by_role("link", name=view, exact=True).click()
    page.wait_for_load_state("networkidle")


@then(parsers.parse('the "{view}" view of Your projects is selected'))
def your_projects_view_selected(page: Page, view: str):
    link = page.get_by_role("navigation", name="Show projects").get_by_role("link", name=view, exact=True)
    expect(link).to_have_attribute("aria-current", "page")


@then(parsers.parse('I should not see an assembly card with title "{title}"'))
def no_assembly_card_with_title(page: Page, title: str):
    expect(_project_card(page, title)).to_have_count(0)


@then(parsers.parse('the card of "{title}" has no menu'))
def card_has_no_menu(page: Page, title: str):
    card = _project_card(page, title)
    expect(card).to_have_count(1)
    expect(card.get_by_role("button", name=f"Actions for {title}")).to_have_count(0)
