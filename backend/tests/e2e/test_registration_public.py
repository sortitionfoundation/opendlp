"""ABOUTME: E2E tests for public registration page routes
ABOUTME: Tests the full submission flow from rendering form to creating respondent"""

import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly_export_gsheet import AssemblyExportGSheet
from opendlp.domain.registration_page import RegistrationPage
from opendlp.domain.respondent_field_schema import FieldOnRegistrationPage, FieldType, RespondentFieldDefinition
from opendlp.domain.value_objects import GSheetExportKind, RespondentStatus
from opendlp.feature_flags import reload_flags
from opendlp.service_layer import respondent_auto_export
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.registration_bot_protection_service import (
    _KEY_PREFIX_EMAIL,
    _KEY_PREFIX_TEST_EMAIL,
)
from opendlp.service_layer.registration_page_service import (
    create_registration_page_with_slugs,
    page_for_assembly,
    publish_registration_page,
    set_auto_generate_form,
    update_registration_page_html,
)
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.e2e.helpers import get_csrf_token, route_url
from tests.fakes import FakeRedis, RecordingTaskRunner


def _page_id(uow, assembly_id):  # type: ignore[no-untyped-def]
    """The id of the assembly's single registration page."""
    page = page_for_assembly(uow, assembly_id)
    assert page is not None
    return page.id


# A minimal valid form HTML that includes the required placeholders
MINIMAL_FORM_HTML = """
<form method="post" action="{{ form_action }}">
    {{ csrf_form_element }}
    {{ form_errors() }}
    <div class="govuk-form-group {% if has_error('name') %}govuk-form-group--error{% endif %}">
        <label class="govuk-label" for="name">Name</label>
        {{ field_errors('name') }}
        <input class="govuk-input" id="name" name="name" type="text" value="{{ value('name') }}">
    </div>
    <div class="govuk-form-group {% if has_error('email') %}govuk-form-group--error{% endif %}">
        <label class="govuk-label" for="email">Email</label>
        {{ field_errors('email') }}
        <input class="govuk-input" id="email" name="email" type="email" value="{{ value('email') }}">
    </div>
    <button type="submit" class="govuk-button">Submit</button>
</form>
"""


@pytest.fixture(autouse=True)
def enable_registration_feature(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable the registration_page feature flag for all tests in this module."""
    monkeypatch.setenv("FF_REGISTRATION_PAGE", "true")
    reload_flags()


@pytest.fixture
def published_registration_page(postgres_session_factory, admin_user) -> RegistrationPage:
    """Create a published registration page for testing."""
    # Create an assembly first
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = create_assembly(
            uow=uow,
            title="Test Registration Assembly",
            created_by_user_id=admin_user.id,
            question="Test question?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
        )
        assembly_id = assembly.id

    # Create a registration page with auto-generated slugs
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        create_registration_page_with_slugs(uow, admin_user.id, assembly_id, name="Registration page")

    # Update the form HTML with a valid form
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        set_auto_generate_form(uow, admin_user.id, _page_id(uow, assembly_id), False)
        update_registration_page_html(uow, admin_user.id, _page_id(uow, assembly_id), MINIMAL_FORM_HTML)

    # Publish the page
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        return publish_registration_page(uow, admin_user.id, _page_id(uow, assembly_id))


@pytest.fixture
def test_mode_registration_page(postgres_session_factory, admin_user) -> RegistrationPage:
    """Create a TEST mode registration page for testing."""
    # Create an assembly first
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = create_assembly(
            uow=uow,
            title="Test Mode Assembly",
            created_by_user_id=admin_user.id,
            question="Test question?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
        )
        assembly_id = assembly.id

    # Create a registration page with auto-generated slugs
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        page = create_registration_page_with_slugs(uow, admin_user.id, assembly_id, name="Registration page")

    # Update the form HTML with a valid form
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        set_auto_generate_form(uow, admin_user.id, _page_id(uow, assembly_id), False)
        update_registration_page_html(uow, admin_user.id, _page_id(uow, assembly_id), MINIMAL_FORM_HTML)

    # Page is in TEST status by default, just return it
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        return uow.registration_pages.get(page.id).create_detached_copy()


# Sentinel emitted when csp_nonce is absent from the render context. It proves
# the probe location actually rendered (rather than the assertion passing because
# the page errored or the markup moved).
NONCE_ABSENT_SENTINEL = "csp-nonce-was-absent"

# Form HTML that tries to smuggle the request CSP nonce into author-controlled
# output. It is valid for publishing (carries both required placeholders) but a
# malicious author has added a <script> whose nonce attribute references
# csp_nonce - if that nonce were available to the sandbox the inline JS would
# satisfy the CSP and execute. The `default` filter keeps the page rendering
# (the sandbox uses StrictUndefined, so a bare {{ csp_nonce }} would raise): it
# yields the sentinel today and the real nonce only if a regression adds
# csp_nonce to the render context.
NONCE_PROBE_FORM_HTML = """
<form method="post" action="{{ form_action }}">
    {{ csrf_form_element }}
    <script nonce="{{ csp_nonce | default('__SENTINEL__') }}">window.__pwned = true;</script>
    <button type="submit" class="govuk-button">Submit</button>
</form>
""".replace("__SENTINEL__", NONCE_ABSENT_SENTINEL)


def _csp_nonce_from_response(response) -> str:
    """Extract the per-request CSP nonce from the response's CSP header."""
    csp = response.headers.get("Content-Security-Policy", "")
    match = re.search(r"'nonce-([^']+)'", csp)
    assert match, f"No CSP nonce found in header: {csp!r}"
    return match.group(1)


@pytest.fixture
def nonce_probe_registration_page(postgres_session_factory, admin_user) -> RegistrationPage:
    """A published page whose form HTML references csp_nonce."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = create_assembly(
            uow=uow,
            title="Nonce Probe Assembly",
            created_by_user_id=admin_user.id,
            question="Test question?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
        )
        assembly_id = assembly.id

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        create_registration_page_with_slugs(uow, admin_user.id, assembly_id, name="Registration page")

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        set_auto_generate_form(uow, admin_user.id, _page_id(uow, assembly_id), False)
        update_registration_page_html(uow, admin_user.id, _page_id(uow, assembly_id), NONCE_PROBE_FORM_HTML)

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        return publish_registration_page(uow, admin_user.id, _page_id(uow, assembly_id))


def _enable_auto_export(session_factory, assembly_id) -> None:  # type: ignore[no-untyped-def]
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        uow.assembly_export_gsheets.add(
            AssemblyExportGSheet(
                assembly_id=assembly_id,
                export_kind=GSheetExportKind.RESPONDENTS,
                url="https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit",
                auto_export=True,
            )
        )


class TestCspNonceNotLeakedToAuthorHtml:
    """Author HTML must never receive the request CSP nonce.

    Assembly managers can author form HTML containing Jinja, which we render in
    a sandbox. Our CSP forbids inline JavaScript unless it carries the
    per-request nonce. If author HTML could read that nonce (via
    ``{{ csp_nonce }}``), a malicious manager could whitelist their own inline
    script and defeat the CSP. The page's own framework scripts legitimately
    carry the nonce; this locks in that author-controlled markup never does,
    guarding against a future change that adds ``csp_nonce`` to the render
    context.
    """

    def test_author_script_does_not_receive_request_nonce(
        self, client: FlaskClient, nonce_probe_registration_page: RegistrationPage
    ) -> None:
        response = client.get(
            route_url(client, "registration.show_registration_form", url_slug=nonce_probe_registration_page.url_slug)
        )
        assert response.status_code == 200

        # The real nonce is in the CSP header. It legitimately appears in the
        # page's own framework <script> tags (the outer template gets the nonce),
        # so we check the *author-controlled* script specifically: it must not
        # have been handed the live nonce, or its inline JS would satisfy the CSP.
        nonce = _csp_nonce_from_response(response)
        assert f'nonce="{nonce}">window.__pwned'.encode() not in response.data

        # And it did render - with the empty-context sentinel rather than a
        # nonce - so the assertion above is not vacuously true. A regression that
        # added csp_nonce to the render context would swap the sentinel for the
        # live nonce and fail the check above.
        assert f'nonce="{NONCE_ABSENT_SENTINEL}">window.__pwned'.encode() in response.data


class TestRegistrationFormRendering:
    """Test GET /register/<url_slug> route."""

    def test_renders_published_form(self, client: FlaskClient, published_registration_page: RegistrationPage) -> None:
        response = client.get(
            route_url(client, "registration.show_registration_form", url_slug=published_registration_page.url_slug)
        )
        assert response.status_code == 200
        assert b"govuk-button" in response.data
        assert b"name" in response.data

    def test_public_form_footer_links_to_cookies_page(
        self, client: FlaskClient, published_registration_page: RegistrationPage
    ) -> None:
        """The public form is the one page an anonymous visitor lands on, and the one
        that sets a cookie, so GOV.UK requires a footer link to the cookies page."""
        response = client.get(
            route_url(client, "registration.show_registration_form", url_slug=published_registration_page.url_slug)
        )

        assert b"govuk-footer" in response.data
        assert b"https://docs.democraticlottery.org/data-and-legal/cookies/" in response.data

    def test_public_form_footer_omits_the_user_data_agreement(
        self, client: FlaskClient, published_registration_page: RegistrationPage
    ) -> None:
        """The User Data Agreement is for platform users, not respondents, and the
        form may carry its own data link, so the footer leaves it out."""
        response = client.get(
            route_url(client, "registration.show_registration_form", url_slug=published_registration_page.url_slug)
        )

        assert b"https://docs.democraticlottery.org/data-and-legal/data-agreement/" not in response.data


class TestRegistrationFormSubmission:
    """Test POST /register/<url_slug> route."""

    def test_submission_creates_respondent_with_pool_status(
        self, client: FlaskClient, published_registration_page: RegistrationPage, postgres_session_factory
    ) -> None:
        # Count existing respondents
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            initial_count = uow.respondents.count_by_assembly_id(published_registration_page.assembly_id)

        # Get CSRF token and submit
        form_url = route_url(
            client, "registration.show_registration_form", url_slug=published_registration_page.url_slug
        )
        csrf_token = get_csrf_token(client, form_url)

        response = client.post(
            form_url,
            data={
                "csrf_token": csrf_token,
                "name": "Pool Test User",
                "email": "pool@example.com",
            },
        )
        # Verify redirect to thank-you page
        assert response.status_code == 302

        # Check that a new respondent was created with POOL status
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondents = uow.respondents.get_by_assembly_id(
                published_registration_page.assembly_id, status=RespondentStatus.POOL
            )
            assert len(respondents) == initial_count + 1

    def test_a_submission_is_not_in_the_activity_log(
        self, logged_in_admin: FlaskClient, published_registration_page: RegistrationPage, postgres_session_factory
    ) -> None:
        """Nor is it put down to someone from the team who happens to be signed in."""
        assembly_id = published_registration_page.assembly_id

        def _logged() -> list[str]:
            with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
                entries = uow.activity_log.list_for_assembly(assembly_id, include_personal_data=True)
                return [entry.activity_type for entry in entries]

        before = _logged()
        form_url = route_url(
            logged_in_admin, "registration.show_registration_form", url_slug=published_registration_page.url_slug
        )
        response = logged_in_admin.post(
            form_url,
            data={
                "csrf_token": get_csrf_token(logged_in_admin, form_url),
                "name": "Quiet User",
                "email": "quiet@example.com",
            },
        )

        assert response.status_code == 302
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            assert uow.respondents.count_by_assembly_id(assembly_id) == 1
        assert before
        assert _logged() == before

    def test_submission_to_an_auto_exporting_assembly_queues_the_export_after_it_commits(
        self,
        client: FlaskClient,
        published_registration_page: RegistrationPage,
        postgres_session_factory,
        task_runner: RecordingTaskRunner,
    ) -> None:
        """The submission records RespondentsChanged; its handler queues the export once the respondent is saved."""
        assembly_id = published_registration_page.assembly_id
        _enable_auto_export(postgres_session_factory, assembly_id)
        counts_when_queued = []

        def count_respondents(task: object) -> None:
            with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
                counts_when_queued.append(uow.respondents.count_by_assembly_id(assembly_id))

        form_url = route_url(
            client, "registration.show_registration_form", url_slug=published_registration_page.url_slug
        )
        csrf_token = get_csrf_token(client, form_url)
        task_runner.on_dispatch = count_respondents
        with patch.object(respondent_auto_export, "_get_redis", return_value=FakeRedis()):
            response = client.post(
                form_url,
                data={"csrf_token": csrf_token, "name": "Auto Export User", "email": "auto-export@example.com"},
            )

        assert response.status_code == 302
        assert [task.kwargs for task in task_runner.submitted] == [{"assembly_id": assembly_id}]
        assert counts_when_queued == [1]

    def test_test_mode_submission_creates_test_respondent(
        self, client: FlaskClient, test_mode_registration_page: RegistrationPage, postgres_session_factory
    ) -> None:
        # Count existing TEST_SUBMISSION respondents
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            initial_count = len(
                uow.respondents.get_by_assembly_id(
                    test_mode_registration_page.assembly_id, status=RespondentStatus.TEST_SUBMISSION
                )
            )

        # Get CSRF token and submit
        form_url = route_url(
            client, "registration.show_registration_form", url_slug=test_mode_registration_page.url_slug
        )
        csrf_token = get_csrf_token(client, form_url)

        response = client.post(
            form_url,
            data={
                "csrf_token": csrf_token,
                "name": "Test Mode User",
                "email": "testmode@example.com",
            },
        )
        # Verify redirect to thank-you page
        assert response.status_code == 302

        # Check that a new respondent was created with TEST_SUBMISSION status
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondents = uow.respondents.get_by_assembly_id(
                test_mode_registration_page.assembly_id, status=RespondentStatus.TEST_SUBMISSION
            )
            assert len(respondents) == initial_count + 1


class TestRegistrationCsrfExpiry:
    """An expired/invalid CSRF token re-renders the form with the user's values preserved.

    These tests enable CSRF (disabled in the test config) on the function-scoped
    app so the manual validate_csrf check in the submit view is exercised.
    """

    @staticmethod
    def _real_csrf_token(client: FlaskClient, form_url: str) -> str:
        """Extract the real CSRF token rendered into the form."""
        response = client.get(form_url)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        assert match, "No CSRF token found in rendered form"
        return match.group(1).decode()

    def test_expired_token_rerenders_form_with_values(
        self, app, client: FlaskClient, published_registration_page: RegistrationPage, postgres_session_factory
    ) -> None:
        app.config["WTF_CSRF_ENABLED"] = True

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            initial_count = uow.respondents.count_by_assembly_id(published_registration_page.assembly_id)

        form_url = route_url(
            client, "registration.show_registration_form", url_slug=published_registration_page.url_slug
        )
        response = client.post(
            form_url,
            data={
                "csrf_token": "stale-or-invalid-token",
                "name": "Jo Public",
                "email": "jo@example.com",
            },
        )

        # Form is re-rendered (200), not the generic 400 error page
        assert response.status_code == 200
        # The friendly expiry message is shown
        assert b"open too long" in response.data
        # The submitted values are preserved so the user doesn't lose their work
        assert b'value="Jo Public"' in response.data
        assert b"jo@example.com" in response.data

        # No respondent was created - the route is still protected
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            assert uow.respondents.count_by_assembly_id(published_registration_page.assembly_id) == initial_count

    def test_valid_token_still_creates_respondent(
        self, app, client: FlaskClient, published_registration_page: RegistrationPage, postgres_session_factory
    ) -> None:
        app.config["WTF_CSRF_ENABLED"] = True

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            initial_count = uow.respondents.count_by_assembly_id(published_registration_page.assembly_id)

        form_url = route_url(
            client, "registration.show_registration_form", url_slug=published_registration_page.url_slug
        )
        csrf_token = self._real_csrf_token(client, form_url)

        response = client.post(
            form_url,
            data={
                "csrf_token": csrf_token,
                "name": "Valid User",
                "email": "valid@example.com",
            },
        )

        assert response.status_code == 302
        assert (
            route_url(client, "registration.thank_you", url_slug=published_registration_page.url_slug)
            in response.location
        )

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            assert uow.respondents.count_by_assembly_id(published_registration_page.assembly_id) == initial_count + 1


class TestThankYouPage:
    """Test GET /register/<url_slug>/thank-you route."""

    def test_renders_thank_you_page(self, client: FlaskClient, published_registration_page: RegistrationPage) -> None:
        response = client.get(
            route_url(client, "registration.thank_you", url_slug=published_registration_page.url_slug)
        )
        assert response.status_code == 200
        # A new page shows the standard thank-you page
        assert b"Thank you for registering" in response.data


class TestShortUrlRedirect:
    """Test GET /r/<short_url_slug> route."""

    def test_redirects_to_full_url(self, client: FlaskClient, published_registration_page: RegistrationPage) -> None:
        response = client.get(
            route_url(
                client, "registration.short_url_redirect", short_url_slug=published_registration_page.short_url_slug
            )
        )
        assert response.status_code == 302
        assert (
            route_url(client, "registration.show_registration_form", url_slug=published_registration_page.url_slug)
            in response.location
        )


class TestRegistrationRateLimitByEmailQuestion:
    """A page may call its email question something other than ``email``; the
    per-email rate limit must still count each address on its own."""

    @pytest.fixture
    def page_asking_for_email_address(self, published_registration_page, postgres_session_factory) -> RegistrationPage:
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            uow.respondent_field_definitions.add(
                RespondentFieldDefinition(
                    assembly_id=published_registration_page.assembly_id,
                    field_key="email_address",
                    label="Email address",
                    sort_order=10,
                    field_type=FieldType.EMAIL,
                    on_registration_page=FieldOnRegistrationPage.YES_OPTIONAL,
                )
            )
            uow.commit()
        return published_registration_page

    def _post(self, client: FlaskClient, page: RegistrationPage, data: dict[str, str]) -> int:
        form_url = route_url(client, "registration.show_registration_form", url_slug=page.url_slug)
        response = client.post(form_url, data={"csrf_token": get_csrf_token(client, form_url), **data})
        return response.status_code

    def test_submissions_are_counted_against_the_email_question_answer(
        self, client: FlaskClient, page_asking_for_email_address: RegistrationPage, test_redis_client
    ) -> None:
        data = {"name": "Ada", "email_address": "e2e-rate-limit-ada@example.com"}

        assert self._post(client, page_asking_for_email_address, data) == 302
        assert self._post(client, page_asking_for_email_address, data) == 302

        assert test_redis_client.get(f"{_KEY_PREFIX_EMAIL}e2e-rate-limit-ada@example.com") == "2"
        assert test_redis_client.get(_KEY_PREFIX_EMAIL) is None

    def test_submissions_without_an_address_are_not_counted_by_email(
        self, app, client: FlaskClient, page_asking_for_email_address: RegistrationPage, test_redis_client
    ) -> None:
        app.config["REGISTRATION_RATE_LIMIT_PER_EMAIL"] = 1

        for _ in range(3):
            assert self._post(client, page_asking_for_email_address, {"name": "No email"}) == 302

        assert test_redis_client.get(_KEY_PREFIX_EMAIL) is None


class TestRegistrationRateLimitInTestMode:
    """A project manager testing a page may submit it many times with their own
    address, without using up their allowance on live pages."""

    def test_a_test_mode_page_allows_more_than_the_live_email_limit(
        self, app, client: FlaskClient, test_mode_registration_page: RegistrationPage, test_redis_client
    ) -> None:
        app.config["REGISTRATION_RATE_LIMIT_PER_EMAIL"] = 1
        form_url = route_url(
            client, "registration.show_registration_form", url_slug=test_mode_registration_page.url_slug
        )
        email = "e2e-test-mode-pm@example.com"

        for _ in range(3):
            response = client.post(
                form_url, data={"csrf_token": get_csrf_token(client, form_url), "name": "PM", "email": email}
            )
            assert response.status_code == 302

        assert test_redis_client.get(f"{_KEY_PREFIX_TEST_EMAIL}{email}") == "3"
        assert test_redis_client.get(f"{_KEY_PREFIX_EMAIL}{email}") is None


class TestRegistrationClosedPage:
    """Test GET /registration-closed route."""

    def test_renders_closed_page(self, client: FlaskClient) -> None:
        response = client.get(route_url(client, "registration.registration_closed"))
        assert response.status_code == 200
        assert b"Registration Closed" in response.data
