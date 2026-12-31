"""ABOUTME: Service layer for managing assembly-scoped email templates
ABOUTME: Handles CRUD with permission checks, validation and auto-reply assignment"""

import difflib
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any

import structlog

from opendlp.config import get_email_template_body_max_bytes
from opendlp.domain import activity_events
from opendlp.domain.activity_log import changed_values, length_change
from opendlp.domain.assembly import Assembly
from opendlp.domain.email_context import (
    OFFERED_TEMPLATE_VARIABLE_NAMES,
    AssemblyContext,
    build_context,
    sample_respondent_context,
)
from opendlp.domain.email_template import EmailTemplate
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_page import RegistrationPage
from opendlp.domain.respondent_field_schema import FieldOnRegistrationPage, registration_email_field
from opendlp.translations import gettext as _

from .email_send_service import resolve_reply_to
from .exceptions import (
    EmailTemplateInvalid,
    EmailTemplateNotFoundError,
    EmailTemplateRenderError,
    RegistrationPageNotFoundError,
)
from .permissions import (
    require_project_permission_for,
)
from .registration_page_service import change_auto_reply_template, page_for_assembly
from .unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)


class AutoReplyReadinessSeverity(Enum):
    """Severity of an auto-reply configuration readiness problem."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class AutoReplyReadinessProblem:
    """A readiness problem with the auto-reply configuration for display to a manager."""

    severity: AutoReplyReadinessSeverity
    message: str


def _email_field_problems(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> list[AutoReplyReadinessProblem]:
    email_field = registration_email_field(uow.respondent_field_definitions.list_by_assembly(assembly_id))
    if email_field is None:
        return [
            AutoReplyReadinessProblem(
                AutoReplyReadinessSeverity.ERROR,
                _(
                    "The registration page does not collect an email address, so the auto-reply "
                    "can never be sent. Add a required email field to the page."
                ),
            )
        ]
    if email_field.on_registration_page == FieldOnRegistrationPage.YES_OPTIONAL:
        return [
            AutoReplyReadinessProblem(
                AutoReplyReadinessSeverity.WARNING,
                _(
                    "The email address is optional on the registration page, so respondents who "
                    "leave it blank will not receive the auto-reply."
                ),
            )
        ]
    return []


def _template_problems(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, page_id: uuid.UUID
) -> list[AutoReplyReadinessProblem]:
    """What is wrong with or missing from the page's auto-reply itself: whether it
    can be rendered at all, where replies go, the [placeholders] left to replace,
    names it uses that it cannot fill in, and a first assembly date it shows but
    the assembly doesn't have."""
    page = uow.registration_pages.get(page_id)
    if page is None or page.auto_reply_email_template_id is None:
        return []
    template = uow.email_templates.get(page.auto_reply_email_template_id)
    assembly = uow.assemblies.get(assembly_id)
    if template is None or assembly is None:
        return []
    problems: list[AutoReplyReadinessProblem] = []
    if render_problem := _render_problem(uow, template, assembly):
        problems.append(render_problem)
    if resolve_reply_to(template, assembly) is None:
        problems.append(
            AutoReplyReadinessProblem(
                AutoReplyReadinessSeverity.WARNING,
                _(
                    "Replies to the auto-reply will go to the address it is sent from, which may not be "
                    "monitored. Set where replies go so they reach your team."
                ),
            )
        )
    placeholders = template.unfilled_placeholders()
    if placeholders:
        problems.append(
            AutoReplyReadinessProblem(
                AutoReplyReadinessSeverity.WARNING,
                _(
                    "The auto-reply still has text in square brackets for you to replace: %(placeholders)s.",
                    placeholders=", ".join(placeholders),
                ),
            )
        )
    problems.extend(_unknown_variable_problem(name) for name in template.unknown_variables())
    if template.uses_first_assembly_date() and assembly.first_assembly_date is None:
        problems.append(
            AutoReplyReadinessProblem(
                AutoReplyReadinessSeverity.WARNING,
                _(
                    "The auto-reply shows the first event date, but the project does not have one yet, "
                    "so it will be blank. Set it in the project's details."
                ),
            )
        )
    return problems


def _render_problem(
    uow: AbstractUnitOfWork, template: EmailTemplate, assembly: Assembly
) -> AutoReplyReadinessProblem | None:
    """An error when the auto-reply cannot be rendered, tried with the same made-up
    respondent a test send uses. Such an email is never sent to anyone."""
    respondent = sample_respondent_context(uow.respondent_field_definitions.list_by_assembly(assembly.id))
    try:
        template.render(build_context(AssemblyContext.from_assembly(assembly), respondent))
    except EmailTemplateRenderError as exc:
        return AutoReplyReadinessProblem(AutoReplyReadinessSeverity.ERROR, exc.user_msg())
    return None


def _unknown_variable_problem(name: str) -> AutoReplyReadinessProblem:
    """A warning that the email uses a name it cannot fill in, with the nearest name it can as a suggestion."""
    close = difflib.get_close_matches(name, OFFERED_TEMPLATE_VARIABLE_NAMES, n=1)
    if close:
        message = _(
            "The auto-reply uses '%(name)s', which the email cannot fill in, so it will be blank. "
            "Did you mean '%(suggestion)s'?",
            name=name,
            suggestion=close[0],
        )
    else:
        message = _(
            "The auto-reply uses '%(name)s', which the email cannot fill in, so it will be blank. "
            "It can use %(names)s.",
            name=name,
            names=", ".join(f"'{offered}'" for offered in OFFERED_TEMPLATE_VARIABLE_NAMES),
        )
    return AutoReplyReadinessProblem(AutoReplyReadinessSeverity.WARNING, message)


def _auto_reply_readiness_problems(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, page_id: uuid.UUID | None = None
) -> list[AutoReplyReadinessProblem]:
    if page_id is not None:
        page = uow.registration_pages.get(page_id)
        if page is not None and not page.auto_reply_enabled:
            return []
    problems = _email_field_problems(uow, assembly_id)
    if page_id is not None:
        problems.extend(_template_problems(uow, assembly_id, page_id))
    return problems


def auto_reply_readiness_problems(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, page_id: uuid.UUID | None = None
) -> list[AutoReplyReadinessProblem]:
    """Readiness problems for sending an auto-reply.

    Checks how the page collects email: an ERROR when no email is collected (the
    auto-reply can never send), a WARNING when email is optional. Given a page_id,
    also warns when the page's auto-reply has nowhere for replies to go - no
    reply-to on its template or on the assembly - when it still has [placeholders]
    to replace, when it uses a name it cannot fill in, and when it shows a first
    assembly date the assembly doesn't have.
    Returns every problem found, or none at all for a page whose auto-reply is
    turned off: an email that will not be sent has nothing to stop it.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return _auto_reply_readiness_problems(uow, assembly_id, page_id)


def _validate(template: EmailTemplate) -> None:
    problems = template.validation_problems()
    max_bytes = get_email_template_body_max_bytes()
    if len(template.body_html.encode("utf-8")) > max_bytes:
        problems.append(_("The email body must be at most %(max_bytes)s bytes", max_bytes=max_bytes))
    if problems:
        raise EmailTemplateInvalid(problems)


def _load_template(uow: AbstractUnitOfWork, template_id: uuid.UUID) -> EmailTemplate:
    template: EmailTemplate | None = uow.email_templates.get(template_id)
    if template is None:
        raise EmailTemplateNotFoundError(f"Email template {template_id} not found")
    return template


def create_email_template(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    *,
    name: str,
    subject: str,
    body_html: str,
    reply_to_name: str = "",
    reply_to_email: str = "",
) -> EmailTemplate:
    """Create an email template for an assembly. Raises EmailTemplateInvalid on bad input.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    template = EmailTemplate(
        assembly_id=assembly_id,
        name=name,
        subject=subject,
        body_html=body_html,
        reply_to_name=reply_to_name,
        reply_to_email=reply_to_email,
    )
    _validate(template)
    uow.email_templates.add(template)
    uow.record(activity_events.EmailTemplateCreated(assembly_id, template_id=template.id, template_name=template.name))
    return template.create_detached_copy()


def _template_changes(before: EmailTemplate, after: EmailTemplate) -> dict[str, Any]:
    """What changed: the name and subject by value, the body by length, and only that where replies go changed."""
    changes = changed_values(
        {"name": before.name, "subject": before.subject}, {"name": after.name, "subject": after.subject}
    )
    if before.body_html != after.body_html:
        changes["email_body"] = length_change(before.body_html, after.body_html)
    if before.reply_to_name != after.reply_to_name:
        changes["reply_to_name"] = None
    if before.reply_to_email != after.reply_to_email:
        changes["reply_to_email"] = None
    return changes


def update_email_template(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    template_id: uuid.UUID,
    *,
    name: str | None = None,
    subject: str | None = None,
    body_html: str | None = None,
    reply_to_name: str | None = None,
    reply_to_email: str | None = None,
) -> EmailTemplate:
    """Update an email template. Raises EmailTemplateInvalid on bad input.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    template = _load_template(uow, template_id)
    require_project_permission_for(uow, user_id, template.assembly_id, ProjectPermission.EDIT_REGISTRATION)
    before = template.create_detached_copy()
    template.update(
        name=name,
        subject=subject,
        body_html=body_html,
        reply_to_name=reply_to_name,
        reply_to_email=reply_to_email,
    )
    _validate(template)
    if changes := _template_changes(before, template):
        uow.record(
            activity_events.EmailTemplateChanged(
                template.assembly_id, template_id=template.id, template_name=template.name, changes=changes
            )
        )
    return template.create_detached_copy()


def get_email_template(uow: AbstractUnitOfWork, user_id: uuid.UUID, template_id: uuid.UUID) -> EmailTemplate:
    """Get an email template if the user may view its assembly.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    template = _load_template(uow, template_id)
    require_project_permission_for(uow, user_id, template.assembly_id, ProjectPermission.VIEW_PROJECT)
    return template.create_detached_copy()


def list_email_templates(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> list[EmailTemplate]:
    """List the email templates for an assembly the user may view.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    return [t.create_detached_copy() for t in uow.email_templates.list_by_assembly(assembly_id)]


def delete_email_template(uow: AbstractUnitOfWork, user_id: uuid.UUID, template_id: uuid.UUID) -> None:
    """Delete an email template. The registration-page FK is cleared by ON DELETE SET NULL.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    template = _load_template(uow, template_id)
    require_project_permission_for(uow, user_id, template.assembly_id, ProjectPermission.EDIT_REGISTRATION)
    uow.email_templates.delete(template)
    uow.record(
        activity_events.EmailTemplateDeleted(template.assembly_id, template_id=template.id, template_name=template.name)
    )


def assign_auto_reply_template(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    template_id: uuid.UUID | None,
    *,
    page_id: uuid.UUID | None = None,
) -> RegistrationPage:
    """Set (or clear, with None) a registration page's auto-reply template.

    Targets the page_id when given, else the assembly's oldest page. Returns the
    updated page so callers can see which page was targeted.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    if page_id is not None:
        page = uow.registration_pages.get(page_id)
        if page is None or page.assembly_id != assembly_id:
            raise RegistrationPageNotFoundError(f"Registration page {page_id} not found for this assembly")
    else:
        page = page_for_assembly(uow, assembly_id)
        if page is None:
            raise RegistrationPageNotFoundError(f"Assembly {assembly_id} does not have a registration page")
    if template_id is not None:
        template = uow.email_templates.get(template_id)
        if template is None or template.assembly_id != assembly_id:
            raise EmailTemplateNotFoundError(f"Email template {template_id} not found for this assembly")
    change_auto_reply_template(uow, page, template_id)
    if template_id is not None:
        # Advisory only - never block configuring the auto-reply. The config UI
        # surfaces these via auto_reply_readiness_problems().
        for problem in _auto_reply_readiness_problems(uow, assembly_id, page.id):
            logger.warning(
                "Auto-reply readiness (%s) for assembly %s: %s",
                problem.severity.value,
                assembly_id,
                problem.message,
            )
    return page.create_detached_copy()
