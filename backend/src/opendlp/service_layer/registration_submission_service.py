"""ABOUTME: Service for handling public registration form submissions.
ABOUTME: Creates respondents from validated form data with appropriate status."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from opendlp.domain import events
from opendlp.domain.registration_page import RegistrationPageStatus
from opendlp.domain.respondent_field_schema import (
    DerivationType,
    FieldOnRegistrationPage,
    FieldType,
    RespondentFieldDefinition,
    registration_email_answer,
)
from opendlp.domain.respondents import Respondent
from opendlp.domain.validators import (
    validate_birth_year,
    validate_choice,
    validate_date_field,
    validate_email_field,
    validate_integer,
)
from opendlp.domain.value_objects import RespondentAction, RespondentSourceType, RespondentStatus
from opendlp.service_layer.derivation_service import apply_derivations, load_mapping_lookups
from opendlp.service_layer.registration_page_service import (
    find_registration_page_by_url_slug,
    resolve_visibility,
)
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import gettext as _


@dataclass(frozen=True)
class RegistrationSubmissionResult:
    """Result of a registration form submission.

    On success: respondent is set, errors are empty.
    On validation failure: respondent is None, errors contain per-field messages.
    """

    respondent: Respondent | None
    values: dict[str, Any] = field(default_factory=dict)
    field_errors: dict[str, list[str]] = field(default_factory=dict)
    form_errors: list[str] = field(default_factory=list)
    is_test: bool = False

    @property
    def is_valid(self) -> bool:
        """True if submission succeeded (no errors)."""
        return self.respondent is not None and not self.field_errors and not self.form_errors


class RegistrationClosedError(Exception):
    """Raised when submitting to a closed registration page."""


class RegistrationNotFoundError(Exception):
    """Raised when the registration page doesn't exist or has no slug."""


def _generate_external_id() -> str:
    """Generate a unique external ID for a form submission."""
    return f"reg-{uuid.uuid4().hex[:12]}"


def _coerce_form_bool(str_value: str, *, required: bool) -> tuple[bool | None, str | None]:
    """Coerce a registration-form bool value. Returns (value, error_message or None).

    A bool on the form is a checkbox: checked -> True, unchecked (absent or a
    falsy value) -> False. A required bool must be checked, so a falsy value is an
    error. Authored markup may submit yes/no radios, so falsy text values are
    parsed rather than treated as truthy.
    """
    lower = str_value.strip().lower()
    if lower in ("yes", "true", "on", "1"):
        return True, None
    if lower in ("no", "false", "0", ""):
        if required:
            return None, "Please tick this box to continue"
        return False, None
    return None, "Please select a valid option"


def _validate_field_value(
    fd: RespondentFieldDefinition,
    value: Any,
    *,
    required: bool,
    is_age_source: bool = False,
) -> tuple[Any, str | None]:
    """Validate a single field value. Returns (cleaned_value, error_message or None).

    A cleaned value of None means "nothing to store" (an optional field left
    blank); the caller skips those. Required fields reject a blank value. A
    number that an age range is worked out from is a year of birth, so it must
    be a plausible one.
    """
    str_value = str(value).strip() if value is not None else ""

    if fd.effective_field_type in (FieldType.BOOL, FieldType.BOOL_OR_NONE):
        return _coerce_form_bool(str_value, required=required)

    if not str_value:
        if required:
            return None, "This field is required"
        return None, None

    if fd.effective_field_type == FieldType.EMAIL:
        return validate_email_field(str_value)

    if fd.effective_field_type in (FieldType.CHOICE_RADIO, FieldType.CHOICE_DROPDOWN):
        valid_values = {opt.value for opt in fd.options} if fd.options else None
        return validate_choice(str_value, valid_values)

    if fd.effective_field_type == FieldType.INTEGER:
        return validate_birth_year(str_value) if is_age_source else validate_integer(str_value)

    if fd.effective_field_type == FieldType.DATE:
        return validate_date_field(str_value)

    return str_value, None


def _date_form_value(form_data: Mapping[str, Any], key: str) -> Any:
    """Resolve a DATE field's raw form value.

    Registration HTML is authored by the organiser, so both shapes must work:
    the GOV.UK three-part inputs (``key-day``/``key-month``/``key-year``) when
    any of them is present, otherwise a single value under the bare key. The
    three parts assemble to ``dd/mm/yyyy`` for the date validator; a partly
    filled trio assembles to something it rejects.
    """
    parts = [str(form_data.get(f"{key}-{suffix}", "")).strip() for suffix in ("day", "month", "year")]
    if any(parts):
        return "/".join(parts)
    if all(f"{key}-{suffix}" in form_data for suffix in ("day", "month", "year")):
        return ""  # three-part inputs present but all blank: treat as no value
    return form_data.get(key, "")


def _validate_form_data(
    form_data: Mapping[str, Any],
    field_definitions: list[RespondentFieldDefinition],
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Validate form data against field definitions.

    Returns (cleaned_data, field_errors).
    Iterates over all field definitions to handle missing fields (e.g. unchecked
    checkboxes which don't appear in form_data at all). Fields not on the
    registration page are skipped; required-ness comes from the field's
    on_registration_page enum.
    """
    cleaned: dict[str, Any] = {}
    errors: dict[str, list[str]] = {}
    age_source_keys = {
        key
        for fd in field_definitions
        if fd.derivation_type == DerivationType.AGE_BRACKET
        for key in fd.derived_from or []
    }

    for fd in field_definitions:
        if fd.on_registration_page == FieldOnRegistrationPage.NO:
            continue
        key = fd.field_key
        required = fd.on_registration_page == FieldOnRegistrationPage.YES_REQUIRED
        if fd.effective_field_type == FieldType.DATE:
            value = _date_form_value(form_data, key)
        else:
            value = form_data.get(key, "")

        cleaned_value, error = _validate_field_value(fd, value, required=required, is_age_source=key in age_source_keys)
        if error:
            errors.setdefault(key, []).append(error)
        elif cleaned_value is not None:
            cleaned[key] = cleaned_value

    return cleaned, errors


def _create_and_save_respondent(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    cleaned_data: dict[str, Any],
    is_test: bool,
    field_definitions: list[RespondentFieldDefinition],
    registration_page_id: uuid.UUID | None = None,
) -> Respondent:
    """Build a Respondent from cleaned form data, derive, persist, and return a detached copy.

    ``field_definitions`` is the already-loaded schema — both callers have it
    in hand for validation, so it is passed down rather than re-queried.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    respondent_status = RespondentStatus.TEST_SUBMISSION if is_test else RespondentStatus.POOL

    # A page without the fixed email field may ask for the address in a question
    # of its own. The answer stays in that question's attribute as well.
    email = registration_email_answer(cleaned_data, field_definitions)
    cleaned_data.pop("email", None)
    consent = cleaned_data.pop("consent", None)
    eligible = cleaned_data.pop("eligible", None)
    can_attend = cleaned_data.pop("can_attend", None)
    stay_on_db = cleaned_data.pop("stay_on_db", None)

    external_id = _generate_external_id()
    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=external_id,
        email=email,
        consent=consent,
        eligible=eligible,
        can_attend=can_attend,
        stay_on_db=stay_on_db,
        attributes=cleaned_data,
        source_type=RespondentSourceType.REGISTRATION_FORM,
        selection_status=respondent_status,
        registration_page_id=registration_page_id,
    )

    comment_text = "Created via registration form"
    if is_test:
        comment_text += " (test submission — page in TEST status)"

    system_author_id = uuid.UUID("00000000-0000-0000-0000-000000000000")
    respondent.add_comment(
        text=comment_text,
        author_id=system_author_id,
        action=RespondentAction.CREATE,
    )

    apply_derivations(respondent, field_definitions, load_mapping_lookups(uow, field_definitions))

    uow.respondents.add(respondent)
    uow.commit()
    uow.record(events.RespondentsChanged(assembly_id))

    return respondent.create_detached_copy()


def submit_registration(
    uow: AbstractUnitOfWork,
    *,
    url_slug: str,
    form_data: Mapping[str, Any],
) -> RegistrationSubmissionResult:
    """Submit a registration form and create a respondent.

    Args:
        uow: Unit of work for database access
        url_slug: The registration page's URL slug
        form_data: Form data as submitted (typically request.form)

    Returns:
        RegistrationSubmissionResult with the created respondent or validation errors.

    Raises:
        RegistrationNotFoundError: If the page doesn't exist or has no slug
        RegistrationClosedError: If the page is closed

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Convert form_data to a plain dict for storage in result
    submitted_values = dict(form_data)

    # Look up the registration page
    page = find_registration_page_by_url_slug(uow, url_slug)

    if page is None:
        raise RegistrationNotFoundError(f"Registration page not found: {url_slug}")

    visibility = resolve_visibility(page)

    if not visibility.is_visible:
        if page.status == RegistrationPageStatus.CLOSED:
            raise RegistrationClosedError("Registration is closed")
        raise RegistrationNotFoundError(f"Registration page not available: {url_slug}")

    is_test = visibility.is_test

    # A template never holds respondents, so its test pages take no test
    # submissions either: the page can be tried out, but nothing is saved.
    assembly = uow.assemblies.get(page.assembly_id)
    if assembly is not None and not assembly.takes_respondents():
        return RegistrationSubmissionResult(
            respondent=None,
            values=submitted_values,
            field_errors={},
            form_errors=[
                _(
                    "This registration page belongs to a project template, which never takes registrations, "
                    "not even test ones. Nothing was saved."
                )
            ],
            is_test=is_test,
        )

    # Get field definitions for validation
    field_definitions = uow.respondent_field_definitions.list_by_assembly(page.assembly_id)

    # Validate form data
    cleaned_data, field_errors = _validate_form_data(form_data, field_definitions)

    if field_errors:
        return RegistrationSubmissionResult(
            respondent=None,
            values=submitted_values,
            field_errors=field_errors,
            form_errors=[],
            is_test=is_test,
        )

    respondent = _create_and_save_respondent(uow, page.assembly_id, cleaned_data, is_test, field_definitions, page.id)

    return RegistrationSubmissionResult(
        respondent=respondent,
        values=submitted_values,
        field_errors={},
        form_errors=[],
        is_test=is_test,
    )


def submitted_email_address(
    uow: AbstractUnitOfWork,
    *,
    url_slug: str,
    form_data: Mapping[str, Any],
) -> str:
    """The email address a registration form submission gives, before it is validated.

    Found the way the respondent's email is: the fixed ``email`` field, or else
    the page's one question of type Email. Lets the bot protection count
    submissions per address whatever the page calls its email question. The
    empty string when the page is not found or no address was given.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    page = find_registration_page_by_url_slug(uow, url_slug)
    if page is None:
        return ""
    field_definitions = uow.respondent_field_definitions.list_by_assembly(page.assembly_id)
    return registration_email_answer(form_data, field_definitions)


def registration_page_is_in_test(uow: AbstractUnitOfWork, *, url_slug: str) -> bool:
    """Whether the registration page at ``url_slug`` is in test mode.

    Its submissions are test submissions, which no selection includes, so the
    bot protection can afford to be looser with it. False when the page is not
    found.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    page = find_registration_page_by_url_slug(uow, url_slug)
    return page is not None and resolve_visibility(page).is_test


def submit_registration_by_assembly_id(
    uow: AbstractUnitOfWork,
    *,
    assembly_id: uuid.UUID,
    form_data: Mapping[str, Any],
    is_test: bool = False,
) -> RegistrationSubmissionResult:
    """Submit a registration form directly by assembly ID.

    This is a convenience function for testing via service-docs.
    It bypasses the URL slug lookup and page status check.

    Args:
        uow: Unit of work for database access
        assembly_id: The assembly to submit to
        form_data: Form data as submitted
        is_test: If True, creates TEST_SUBMISSION respondent; otherwise POOL

    Returns:
        RegistrationSubmissionResult with the created respondent or validation errors.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    submitted_values = dict(form_data)

    # Verify assembly exists
    assembly = uow.assemblies.get(assembly_id)
    if assembly is None:
        return RegistrationSubmissionResult(
            respondent=None,
            values=submitted_values,
            field_errors={},
            form_errors=["Project not found"],
            is_test=is_test,
        )

    # Get field definitions for validation
    field_definitions = uow.respondent_field_definitions.list_by_assembly(assembly_id)

    # Validate form data
    cleaned_data, field_errors = _validate_form_data(form_data, field_definitions)

    if field_errors:
        return RegistrationSubmissionResult(
            respondent=None,
            values=submitted_values,
            field_errors=field_errors,
            form_errors=[],
            is_test=is_test,
        )

    respondent = _create_and_save_respondent(uow, assembly_id, cleaned_data, is_test, field_definitions)

    return RegistrationSubmissionResult(
        respondent=respondent,
        values=submitted_values,
        field_errors={},
        form_errors=[],
        is_test=is_test,
    )
