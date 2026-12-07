"""ABOUTME: E2E smoke tests for bot protection on the public registration page
ABOUTME: Verifies honeypot and normal submission behaviour against real DB and Redis"""

from datetime import UTC, datetime, timedelta

import pytest
from flask.testing import FlaskClient

from opendlp.domain.registration_page import RegistrationPage
from opendlp.domain.value_objects import RespondentStatus
from opendlp.feature_flags import reload_flags
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.registration_page_service import (
    create_registration_page_with_slugs,
    page_for_assembly,
    publish_registration_page,
    set_auto_generate_form,
    update_registration_page_html,
)
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.e2e.helpers import get_csrf_token, route_url


def _page_id(uow, assembly_id):  # type: ignore[no-untyped-def]
    """The id of the assembly's single registration page."""
    page = page_for_assembly(uow, assembly_id)
    assert page is not None
    return page.id


# Minimal valid form HTML — no honeypot or timing fields needed in the author
# HTML because {{ csrf_form_element }} injects them automatically.
MINIMAL_FORM_HTML = """
<form method="post" action="{{ form_action }}">
    {{ csrf_form_element }}
    {{ form_errors() }}
    <div class="govuk-form-group">
        <label class="govuk-label" for="name">Name</label>
        <input class="govuk-input" id="name" name="name" type="text" value="{{ value('name') }}">
    </div>
    <div class="govuk-form-group">
        <label class="govuk-label" for="email">Email</label>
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
    """Create a published registration page for bot-protection smoke tests."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assembly = create_assembly(
            uow=uow,
            title="Bot Protection Test Assembly",
            created_by_user_id=admin_user.id,
            question="Test question?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
        )
        assembly_id = assembly.id

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        create_registration_page_with_slugs(uow, admin_user.id, assembly_id, name="Registration page")

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        set_auto_generate_form(uow, admin_user.id, _page_id(uow, assembly_id), False)
        update_registration_page_html(uow, admin_user.id, _page_id(uow, assembly_id), MINIMAL_FORM_HTML)

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        return publish_registration_page(uow, admin_user.id, _page_id(uow, assembly_id))


class TestBotProtectionSmoke:
    """Smoke tests that verify bot protection with a real database and real Redis.

    The timing-token check is gated on REGISTRATION_TIMING_CHECK_ENABLED, which
    is False in the test config, so this test does not need to supply a timing
    token — it covers the happy path through the real Redis rate-limit calls.
    """

    def test_normal_submission_succeeds(
        self,
        client: FlaskClient,
        published_registration_page: RegistrationPage,
        postgres_session_factory,
    ) -> None:
        """A valid submission should redirect to thank-you and persist a POOL respondent."""
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            initial_count = uow.respondents.count_by_assembly_id(published_registration_page.assembly_id)

        form_url = route_url(
            client, "registration.show_registration_form", url_slug=published_registration_page.url_slug
        )
        csrf_token = get_csrf_token(client, form_url)

        response = client.post(
            form_url,
            data={
                "csrf_token": csrf_token,
                "name": "Normal Bot User",
                "email": "normal@example.com",
            },
        )

        assert response.status_code == 302

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondents = uow.respondents.get_by_assembly_id(
                published_registration_page.assembly_id, status=RespondentStatus.POOL
            )
            assert len(respondents) == initial_count + 1
