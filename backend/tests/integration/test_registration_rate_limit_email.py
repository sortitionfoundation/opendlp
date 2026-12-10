"""ABOUTME: Integration tests for rate limiting registrations by email question and by page mode
ABOUTME: Reads the page and questions from Postgres and counts submissions in Redis"""

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondent_field_schema import (
    FieldOnRegistrationPage,
    FieldType,
    RespondentFieldDefinition,
)
from opendlp.domain.value_objects import AssemblyStatus
from opendlp.service_layer.exceptions import RateLimitExceeded
from opendlp.service_layer.registration_bot_protection_service import (
    _KEY_PREFIX_EMAIL,
    _KEY_PREFIX_IP,
    check_registration_rate_limit,
    record_registration_submission,
)
from opendlp.service_layer.registration_submission_service import (
    registration_page_is_in_test,
    submitted_email_address,
)

pytestmark = pytest.mark.requires_redis

SLUG = "rate-limit-email-question"


@pytest.fixture(autouse=True)
def clean_redis(test_redis_client):
    test_redis_client.flushdb()
    yield
    test_redis_client.flushdb()


@pytest.fixture
def page_asking_for_email_address(sql_uow):
    """A published page whose only email question is called ``email_address``."""
    return _page(sql_uow, RegistrationPageStatus.PUBLISHED)


@pytest.fixture
def test_mode_page_asking_for_email_address(sql_uow):
    """The same page, still in test mode."""
    return _page(sql_uow, RegistrationPageStatus.TEST)


def _page(sql_uow, status: RegistrationPageStatus) -> str:
    assembly = Assembly(title="Rate Limit Assembly", question="?", status=AssemblyStatus.ACTIVE)
    sql_uow.assemblies.add(assembly)
    sql_uow.registration_pages.add(RegistrationPage(assembly_id=assembly.id, url_slug=SLUG, status=status))
    for sort_order, (key, on_page) in enumerate((
        ("email", FieldOnRegistrationPage.NO),
        ("email_address", FieldOnRegistrationPage.YES_REQUIRED),
    )):
        sql_uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key=key,
                label=key,
                sort_order=sort_order * 10,
                field_type=FieldType.EMAIL,
                is_fixed=key == "email",
                on_registration_page=on_page,
            )
        )
    sql_uow.commit()
    return SLUG


def _submit(sql_uow, test_redis_client, form_data: dict[str, str], ip_address: str) -> None:
    """Check and then count one submission, as the registration route does."""
    email = submitted_email_address(sql_uow, url_slug=SLUG, form_data=form_data)
    is_test_page = registration_page_is_in_test(sql_uow, url_slug=SLUG)
    check_registration_rate_limit(
        ip_address, email, max_per_email=2, redis_client=test_redis_client, is_test_page=is_test_page
    )
    record_registration_submission(ip_address, email, redis_client=test_redis_client, is_test_page=is_test_page)


def test_submissions_are_limited_by_the_email_question_answer(
    sql_uow, test_redis_client, page_asking_for_email_address
) -> None:
    form_data = {"email_address": "ada@example.com"}
    _submit(sql_uow, test_redis_client, form_data, "10.0.0.1")
    _submit(sql_uow, test_redis_client, form_data, "10.0.0.2")

    with pytest.raises(RateLimitExceeded):
        _submit(sql_uow, test_redis_client, form_data, "10.0.0.3")
    # Someone else is still let through
    _submit(sql_uow, test_redis_client, {"email_address": "grace@example.com"}, "10.0.0.4")


def test_submissions_without_an_address_are_not_limited_by_email(
    sql_uow, test_redis_client, page_asking_for_email_address
) -> None:
    for i in range(5):
        _submit(sql_uow, test_redis_client, {"name": "No email"}, f"10.0.1.{i}")

    assert test_redis_client.keys(f"{_KEY_PREFIX_EMAIL}*") == []


def test_a_test_mode_page_allows_ten_times_as_many_and_leaves_the_live_counters_alone(
    sql_uow, test_redis_client, test_mode_page_asking_for_email_address
) -> None:
    form_data = {"email_address": "pm@example.com"}
    for _ in range(20):
        _submit(sql_uow, test_redis_client, form_data, "10.0.2.1")

    with pytest.raises(RateLimitExceeded):
        _submit(sql_uow, test_redis_client, form_data, "10.0.2.1")
    assert test_redis_client.keys(f"{_KEY_PREFIX_EMAIL}*") == []
    assert test_redis_client.keys(f"{_KEY_PREFIX_IP}*") == []
