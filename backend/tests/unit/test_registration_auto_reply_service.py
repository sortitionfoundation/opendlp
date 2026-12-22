"""ABOUTME: Service-level tests for the registration auto-reply over a FakeUnitOfWork.
ABOUTME: Submits a registration then sends the templated auto-reply and checks the record."""

import uuid

import pytest
import structlog.testing

from opendlp.adapters.email import ConsoleEmailAdapter
from opendlp.domain.assembly import Assembly
from opendlp.domain.email_send_record import EmailSendOutcome
from opendlp.domain.email_template import EmailTemplate
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondent_field_schema import (
    FieldOnRegistrationPage,
    FieldType,
    RespondentFieldDefinition,
)
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyStatus, GlobalRole
from opendlp.service_layer.email_send_service import send_registration_auto_reply, send_test_auto_reply
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    EmailTemplateNotFoundError,
    InsufficientPermissions,
    RegistrationPageNotFoundError,
    UserNotFoundError,
)
from opendlp.service_layer.registration_submission_service import submit_registration
from tests.fakes import FakeEmailAdapter, FakeUnitOfWork

_SCHEMA = [
    ("email", FieldType.EMAIL, True, FieldOnRegistrationPage.YES_REQUIRED),
    ("consent", FieldType.BOOL_OR_NONE, True, FieldOnRegistrationPage.YES_REQUIRED),
    ("first_name", FieldType.TEXT, False, FieldOnRegistrationPage.YES_REQUIRED),
]


def _build(uow, status: RegistrationPageStatus) -> tuple[FakeUnitOfWork, str]:
    assembly = Assembly(
        title="Climate Assembly",
        question="What should we do about transport?",
        status=AssemblyStatus.ACTIVE,
        reply_to_name="The Team",
        reply_to_email="team@example.com",
    )
    uow.assemblies.add(assembly)
    template = EmailTemplate(
        assembly_id=assembly.id,
        name="Auto-reply",
        subject="Thanks {{ respondent.first_name_or_friend }}",
        body_html="<p>Hi {{ respondent.first_name_or_friend }}, you registered for {{ assembly.title }}.</p>",
    )
    uow.email_templates.add(template)
    uow.registration_pages.add(
        RegistrationPage(
            assembly_id=assembly.id,
            url_slug="join-us",
            status=status,
            auto_reply_email_template_id=template.id,
        )
    )
    for sort, (key, ftype, is_fixed, on_page) in enumerate(_SCHEMA):
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key=key,
                label=key.replace("_", " ").capitalize(),
                sort_order=(sort + 1) * 10,
                field_type=ftype,
                is_fixed=is_fixed,
                on_registration_page=on_page,
            )
        )
    return uow, "join-us"


def test_live_submission_sends_auto_reply_and_records_it(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    adapter = FakeEmailAdapter()

    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "Ada"},
    )
    assert result.is_valid

    record = send_registration_auto_reply(uow, adapter, respondent=result.respondent)

    assert record is not None
    assert record.outcome is EmailSendOutcome.SENT
    assert record.missing_variables == []
    stored = uow.respondent_email_send_records.list_by_respondent(result.respondent.id)
    assert len(stored) == 1

    kwargs = adapter.sent[-1]
    assert kwargs["to"] == ["ada@example.com"]
    assert kwargs["subject"] == "Thanks Ada"
    assert kwargs["reply_to"] == ("The Team", "team@example.com")
    assert "Hi Ada, you registered for Climate Assembly." in kwargs["html_body"]


def test_autoescapes_untrusted_respondent_name(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    adapter = FakeEmailAdapter()

    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "<script>bad()</script>"},
    )

    send_registration_auto_reply(uow, adapter, respondent=result.respondent)

    html_body = adapter.sent[-1]["html_body"]
    assert "<script>bad()</script>" not in html_body
    assert "&lt;script&gt;" in html_body


def test_console_adapter_send_succeeds_end_to_end(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)

    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "Ada"},
    )

    record = send_registration_auto_reply(uow, ConsoleEmailAdapter(), respondent=result.respondent)

    assert record is not None
    assert record.outcome is EmailSendOutcome.SENT


def test_a_template_that_cannot_render_is_recorded_as_failed_and_not_sent(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    assembly = next(iter(uow.assemblies.all()))
    (template,) = uow.email_templates.list_by_assembly(assembly.id)
    template.update(body_html="<p>{{ recipient.first_name() }}</p>")
    adapter = FakeEmailAdapter()
    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "Ada"},
    )

    with structlog.testing.capture_logs() as logs:
        record = send_registration_auto_reply(uow, adapter, respondent=result.respondent)

    assert adapter.sent == []
    assert record is not None
    assert record.outcome is EmailSendOutcome.FAILED
    assert record.to_email == "ada@example.com"
    assert record.reply_to_email == "team@example.com"
    assert record.subject == ""
    assert uow.respondent_email_send_records.list_by_respondent(result.respondent.id) == [record]
    warnings = [log for log in logs if log["event"] == "Email template could not be rendered; not sent"]
    assert len(warnings) == 1
    assert warnings[0]["respondent_id"] == str(result.respondent.id)
    assert warnings[0]["template_id"] == str(template.id)
    assert "'recipient.first_name' is undefined" in warnings[0]["error"]


def _page(uow) -> RegistrationPage:
    return next(p for p in uow.registration_pages._items)


def _admin(uow) -> User:
    user = User(email=f"admin-{uuid.uuid4()}@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    uow.users.add(user)
    return user


def test_test_send_uses_sample_respondent_and_writes_no_record(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    adapter = FakeEmailAdapter()

    result = send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=_page(uow).id, to_email="manager@example.com")

    assert result.sent is True
    assert result.missing_variables == []
    kwargs = adapter.sent[-1]
    assert kwargs["to"] == ["manager@example.com"]
    assert kwargs["subject"] == "Thanks Alex"
    assert kwargs["reply_to"] == ("The Team", "team@example.com")
    assert kwargs["on_behalf_of"] == "The Team"
    assert "Hi Alex, you registered for Climate Assembly." in kwargs["html_body"]
    assert uow.respondent_email_send_records._items == []


def test_test_send_uses_template_reply_to(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    page = _page(uow)
    template = uow.email_templates.get(page.auto_reply_email_template_id)
    template.update(reply_to_name="Page Team", reply_to_email="page@example.com")
    adapter = FakeEmailAdapter()

    send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=page.id, to_email="manager@example.com")

    assert adapter.sent[-1]["reply_to"] == ("Page Team", "page@example.com")
    assert adapter.sent[-1]["on_behalf_of"] == "Page Team"


def test_test_send_reports_missing_variables(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    page = _page(uow)
    template = uow.email_templates.get(page.auto_reply_email_template_id)
    template.subject = "Hi {{ nonexistent_variable }}"
    adapter = FakeEmailAdapter()

    result = send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=page.id, to_email="manager@example.com")

    assert result.sent is True
    assert result.missing_variables == ["nonexistent_variable"]


def test_test_send_reports_adapter_failure(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    adapter = FakeEmailAdapter(succeed=False)

    result = send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=_page(uow).id, to_email="manager@example.com")

    assert result.sent is False


def test_test_send_requires_manage_permission(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    user = User(email="plain@example.com", global_role=GlobalRole.USER, password_hash="hash")
    uow.users.add(user)
    adapter = FakeEmailAdapter()

    with pytest.raises(InsufficientPermissions):
        send_test_auto_reply(uow, adapter, user_id=user.id, page_id=_page(uow).id, to_email="manager@example.com")
    assert adapter.sent == []


def test_test_send_with_unknown_user_or_page_raises(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    adapter = FakeEmailAdapter()

    with pytest.raises(UserNotFoundError):
        send_test_auto_reply(uow, adapter, user_id=uuid.uuid4(), page_id=_page(uow).id, to_email="m@example.com")
    with pytest.raises(RegistrationPageNotFoundError):
        send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=uuid.uuid4(), to_email="m@example.com")
    assert adapter.sent == []


def test_test_send_with_missing_assembly_raises(uow) -> None:
    admin = _admin(uow)
    orphan = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="orphan-page")
    uow.registration_pages.add(orphan)

    with pytest.raises(AssemblyNotFoundError):
        send_test_auto_reply(uow, FakeEmailAdapter(), user_id=admin.id, page_id=orphan.id, to_email="m@example.com")


def test_test_send_with_dangling_template_id_raises(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    page = _page(uow)
    page.auto_reply_email_template_id = uuid.uuid4()

    with pytest.raises(EmailTemplateNotFoundError):
        send_test_auto_reply(uow, FakeEmailAdapter(), user_id=admin.id, page_id=page.id, to_email="m@example.com")


def test_test_send_survives_adapter_exception(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    adapter = FakeEmailAdapter(error=RuntimeError("smtp down"))

    result = send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=_page(uow).id, to_email="m@example.com")

    assert result.sent is False


def test_test_send_without_template_raises(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    page = _page(uow)
    page.auto_reply_email_template_id = None
    adapter = FakeEmailAdapter()

    with pytest.raises(EmailTemplateNotFoundError):
        send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=page.id, to_email="manager@example.com")
    assert adapter.sent == []


def test_test_submission_sends_auto_reply(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.TEST)
    adapter = FakeEmailAdapter()

    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "Ada"},
    )

    record = send_registration_auto_reply(uow, adapter, respondent=result.respondent)

    assert record is not None
    assert record.outcome is EmailSendOutcome.SENT
    assert len(adapter.sent) == 1


def test_no_auto_reply_when_the_page_has_it_turned_off(uow) -> None:
    """The template is kept but nothing is sent and nothing is recorded."""
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    _page(uow).set_auto_reply_enabled(False)
    adapter = FakeEmailAdapter()

    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "Ada"},
    )
    record = send_registration_auto_reply(uow, adapter, respondent=result.respondent)

    assert record is None
    assert adapter.sent == []
    assert uow.respondent_email_send_records.list_by_respondent(result.respondent.id) == []


def test_test_send_still_works_with_the_auto_reply_turned_off(uow) -> None:
    """A manager can check the email before turning it back on."""
    _build(uow, RegistrationPageStatus.TEST)
    _page(uow).set_auto_reply_enabled(False)
    admin = _admin(uow)
    adapter = FakeEmailAdapter()

    result = send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=_page(uow).id, to_email="manager@example.com")

    assert result.sent is True
    assert len(adapter.sent) == 1


def _use_reply_to_email_in_body(uow) -> EmailTemplate:
    template = uow.email_templates.get(_page(uow).auto_reply_email_template_id)
    template.body_html = "<p>Write to {{ reply_to_email }}.</p>"
    return template


def _register_and_send(uow, slug: str, adapter: FakeEmailAdapter) -> None:
    result = submit_registration(
        uow,
        url_slug=slug,
        form_data={"email": "ada@example.com", "consent": "yes", "first_name": "Ada"},
    )
    send_registration_auto_reply(uow, adapter, respondent=result.respondent)


def test_reply_to_email_is_the_templates_reply_to(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    _use_reply_to_email_in_body(uow).update(reply_to_name="Page Team", reply_to_email="page@example.com")
    adapter = FakeEmailAdapter(sender="noreply@example.com")

    _register_and_send(uow, slug, adapter)

    assert "<p>Write to page@example.com.</p>" in adapter.sent[0]["html_body"]


def test_reply_to_email_falls_back_to_the_projects_reply_to(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    _use_reply_to_email_in_body(uow)
    adapter = FakeEmailAdapter(sender="noreply@example.com")

    _register_and_send(uow, slug, adapter)

    assert "<p>Write to team@example.com.</p>" in adapter.sent[0]["html_body"]


def test_reply_to_email_falls_back_to_the_sending_address(uow) -> None:
    _, slug = _build(uow, RegistrationPageStatus.PUBLISHED)
    _use_reply_to_email_in_body(uow)
    assembly = next(a for a in uow.assemblies._items)
    assembly.reply_to_email = ""
    adapter = FakeEmailAdapter(sender="noreply@example.com")

    _register_and_send(uow, slug, adapter)

    sent = adapter.sent[0]
    assert sent["reply_to"] is None
    assert "<p>Write to noreply@example.com.</p>" in sent["html_body"]


def test_test_send_reply_to_email_is_the_templates_reply_to(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    _use_reply_to_email_in_body(uow).update(reply_to_email="page@example.com")
    adapter = FakeEmailAdapter(sender="noreply@example.com")

    result = send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=_page(uow).id, to_email="m@example.com")

    assert result.missing_variables == []
    assert "<p>Write to page@example.com.</p>" in adapter.sent[0]["html_body"]


def test_test_send_reply_to_email_falls_back_to_the_sending_address(uow) -> None:
    _build(uow, RegistrationPageStatus.TEST)
    admin = _admin(uow)
    _use_reply_to_email_in_body(uow)
    assembly = next(a for a in uow.assemblies._items)
    assembly.reply_to_email = ""
    adapter = FakeEmailAdapter(sender="noreply@example.com")

    send_test_auto_reply(uow, adapter, user_id=admin.id, page_id=_page(uow).id, to_email="m@example.com")

    assert "<p>Write to noreply@example.com.</p>" in adapter.sent[0]["html_body"]
