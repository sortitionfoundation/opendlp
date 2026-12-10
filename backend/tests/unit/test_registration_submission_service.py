"""ABOUTME: Unit tests for the registration submission service
ABOUTME: Covers the validation-error and success paths for submit_registration_by_assembly_id"""

from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondent_field_schema import (
    ChoiceOption,
    DerivationType,
    FieldOnRegistrationPage,
    FieldType,
    RespondentFieldDefinition,
)
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyStatus, GlobalRole, RespondentAction, RespondentStatus
from opendlp.service_layer.registration_submission_service import (
    registration_page_is_in_test,
    submit_registration_by_assembly_id,
    submitted_email_address,
)
from tests.fakes import FakeUnitOfWork


def _uow_with_assembly(uow) -> tuple[FakeUnitOfWork, Assembly]:
    assembly = Assembly(title="Test Assembly", question="?", status=AssemblyStatus.ACTIVE)
    uow.assemblies.add(assembly)
    return uow, assembly


def _add_field(
    uow: FakeUnitOfWork,
    assembly: Assembly,
    field_key: str,
    *,
    field_type: FieldType = FieldType.TEXT,
    on_registration_page: FieldOnRegistrationPage = FieldOnRegistrationPage.YES_REQUIRED,
    is_fixed: bool = False,
    options: list[ChoiceOption] | None = None,
) -> None:
    uow.respondent_field_definitions.add(
        RespondentFieldDefinition(
            assembly_id=assembly.id,
            field_key=field_key,
            label=field_key.replace("_", " ").capitalize(),
            sort_order=100,
            field_type=field_type,
            is_fixed=is_fixed,
            options=options,
            on_registration_page=on_registration_page,
        )
    )


def _populated_uow_with_text_field(uow) -> tuple[FakeUnitOfWork, Assembly]:
    admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    uow.users.add(admin)
    assembly = Assembly(title="Test Assembly", question="?", status=AssemblyStatus.ACTIVE)
    uow.assemblies.add(assembly)
    uow.respondent_field_definitions.add(
        RespondentFieldDefinition(
            assembly_id=assembly.id,
            field_key="name",
            label="Name",
            sort_order=100,
            field_type=FieldType.TEXT,
        )
    )
    return uow, assembly


class TestSubmitRegistrationValidationErrors:
    """The validation-error result path: invalid form data yields field errors,
    no respondent is created, and the submitted values are echoed back so the
    re-rendered form can preserve what the user typed."""

    def test_missing_required_field_returns_field_errors(self, uow):
        uow, assembly = _populated_uow_with_text_field(uow)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={},
            is_test=True,
        )

        assert result.respondent is None
        assert "name" in result.field_errors
        assert result.is_test is True
        assert result.form_errors == []
        assert not uow.committed

    def test_invalid_field_value_echoed_back_in_values(self, uow):
        uow, assembly = _populated_uow_with_text_field(uow)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"name": ""},
            is_test=True,
        )

        assert result.respondent is None
        assert result.values == {"name": ""}
        assert "name" in result.field_errors


class TestSubmitRegistrationEmail:
    """The respondent's email address comes from the fixed email field or, without it,
    from the page's only question of type Email."""

    def _submit(self, uow, assembly, form_data):
        result = submit_registration_by_assembly_id(uow, assembly_id=assembly.id, form_data=form_data)
        assert result.respondent is not None, result.field_errors
        return result.respondent

    def test_the_fixed_email_field_sets_the_email(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "email", field_type=FieldType.EMAIL, is_fixed=True)

        respondent = self._submit(uow, assembly, {"email": "ada@example.com"})

        assert respondent.email == "ada@example.com"
        assert "email" not in respondent.attributes

    def test_a_sole_email_question_sets_the_email_and_keeps_its_answer(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "email",
            field_type=FieldType.EMAIL,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.NO,
        )
        _add_field(uow, assembly, "contact_address", field_type=FieldType.EMAIL)

        respondent = self._submit(uow, assembly, {"contact_address": "ada@example.com"})

        assert respondent.email == "ada@example.com"
        assert respondent.attributes["contact_address"] == "ada@example.com"

    def test_two_email_questions_set_no_email(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "home_email", field_type=FieldType.EMAIL)
        _add_field(uow, assembly, "work_email", field_type=FieldType.EMAIL)

        respondent = self._submit(uow, assembly, {"home_email": "a@example.com", "work_email": "b@example.com"})

        assert respondent.email == ""


class TestSubmittedEmailAddress:
    """The address the bot protection counts submissions against is found the way
    the respondent's email is, whatever the page calls its email question."""

    def _page(self, uow, assembly) -> RegistrationPage:
        page = RegistrationPage(assembly_id=assembly.id, url_slug="a-page", status=RegistrationPageStatus.PUBLISHED)
        uow.registration_pages.add(page)
        return page

    def test_reads_the_fixed_email_field(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        self._page(uow, assembly)
        _add_field(uow, assembly, "email", field_type=FieldType.EMAIL, is_fixed=True)

        assert submitted_email_address(uow, url_slug="a-page", form_data={"email": "ada@example.com"}) == (
            "ada@example.com"
        )

    def test_reads_a_sole_email_question_under_another_name(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        self._page(uow, assembly)
        _add_field(
            uow,
            assembly,
            "email",
            field_type=FieldType.EMAIL,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.NO,
        )
        _add_field(uow, assembly, "email_address", field_type=FieldType.EMAIL)

        assert submitted_email_address(uow, url_slug="a-page", form_data={"email_address": "ada@example.com"}) == (
            "ada@example.com"
        )

    def test_no_address_given_is_blank(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        self._page(uow, assembly)
        _add_field(uow, assembly, "email_address", field_type=FieldType.EMAIL)

        assert submitted_email_address(uow, url_slug="a-page", form_data={"name": "Ada"}) == ""

    def test_unknown_page_is_blank(self, uow):
        assert submitted_email_address(uow, url_slug="no-such-page", form_data={"email": "ada@example.com"}) == ""


class TestRegistrationPageIsInTest:
    def _page(self, uow, status: RegistrationPageStatus) -> None:
        uow, assembly = _uow_with_assembly(uow)
        uow.registration_pages.add(RegistrationPage(assembly_id=assembly.id, url_slug="a-page", status=status))

    def test_a_page_in_test_mode_is_in_test(self, uow):
        self._page(uow, RegistrationPageStatus.TEST)

        assert registration_page_is_in_test(uow, url_slug="a-page") is True

    def test_a_published_page_is_not_in_test(self, uow):
        self._page(uow, RegistrationPageStatus.PUBLISHED)

        assert registration_page_is_in_test(uow, url_slug="a-page") is False

    def test_an_unknown_page_is_not_in_test(self, uow):
        assert registration_page_is_in_test(uow, url_slug="no-such-page") is False


class TestSubmitRegistrationCreateComment:
    """A successful submission records a CREATE comment whose text makes clear,
    for test submissions, that the page was in TEST status (Q13)."""

    def test_live_submission_records_create_comment(self, uow):
        uow, assembly = _populated_uow_with_text_field(uow)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"name": "Ada"},
            is_test=False,
        )

        assert result.respondent is not None
        assert result.respondent.selection_status == RespondentStatus.POOL
        create_comments = [c for c in result.respondent.comments if c.action == RespondentAction.CREATE]
        assert len(create_comments) == 1
        assert create_comments[0].text == "Created via registration form"

    def test_test_submission_comment_flags_test_status(self, uow):
        uow, assembly = _populated_uow_with_text_field(uow)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"name": "Ada"},
            is_test=True,
        )

        assert result.respondent is not None
        assert result.respondent.selection_status == RespondentStatus.TEST_SUBMISSION
        create_comments = [c for c in result.respondent.comments if c.action == RespondentAction.CREATE]
        assert len(create_comments) == 1
        assert create_comments[0].text == "Created via registration form (test submission — page in TEST status)"
        # the test-ness must be visible in the comment, not only in the status field
        assert "TEST status" in create_comments[0].text


class TestEnumDrivenValidation:
    """The on_registration_page enum drives which fields are collected and how
    strictly they are validated."""

    def test_no_field_is_ignored(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "internal_note", on_registration_page=FieldOnRegistrationPage.NO)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"internal_note": "dropped"},
            is_test=False,
        )

        assert result.respondent is not None
        assert "internal_note" not in result.respondent.attributes
        assert result.field_errors == {}

    def test_optional_non_bool_blank_is_accepted_and_not_stored(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "nickname", on_registration_page=FieldOnRegistrationPage.YES_OPTIONAL)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={},
            is_test=False,
        )

        assert result.respondent is not None
        assert "nickname" not in result.respondent.attributes
        assert result.field_errors == {}

    def test_required_checkbox_unchecked_returns_error(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "consent",
            field_type=FieldType.BOOL_OR_NONE,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={},
            is_test=False,
        )

        assert result.respondent is None
        assert "consent" in result.field_errors

    def test_required_checkbox_explicit_no_returns_error(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "consent",
            field_type=FieldType.BOOL_OR_NONE,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"consent": "no"},
            is_test=False,
        )

        assert result.respondent is None
        assert "consent" in result.field_errors

    def test_required_checkbox_checked_is_true(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "consent",
            field_type=FieldType.BOOL_OR_NONE,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"consent": "yes"},
            is_test=False,
        )

        assert result.respondent is not None
        assert result.respondent.consent is True

    def test_optional_checkbox_unchecked_is_false(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "stay_on_db",
            field_type=FieldType.BOOL_OR_NONE,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.YES_OPTIONAL,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={},
            is_test=False,
        )

        assert result.respondent is not None
        assert result.respondent.stay_on_db is False

    def test_optional_checkbox_explicit_no_is_false(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "stay_on_db",
            field_type=FieldType.BOOL_OR_NONE,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.YES_OPTIONAL,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"stay_on_db": "no"},
            is_test=False,
        )

        assert result.respondent is not None
        assert result.respondent.stay_on_db is False

    def test_unexpected_bool_value_returns_error(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "stay_on_db",
            field_type=FieldType.BOOL_OR_NONE,
            is_fixed=True,
            on_registration_page=FieldOnRegistrationPage.YES_OPTIONAL,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"stay_on_db": "maybe"},
            is_test=False,
        )

        assert result.respondent is None
        assert "stay_on_db" in result.field_errors

    def test_required_choice_unselected_returns_error(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "gender",
            field_type=FieldType.CHOICE_RADIO,
            options=[ChoiceOption(value="female"), ChoiceOption(value="male")],
            on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={},
            is_test=False,
        )

        assert result.respondent is None
        assert "gender" in result.field_errors


class TestDateFields:
    """DATE fields accept the GOV.UK three-part day/month/year inputs and a
    single value under the bare key, storing an ISO string either way."""

    def test_three_part_input_is_assembled_and_stored_as_iso(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth-day": "7", "date_of_birth-month": "3", "date_of_birth-year": "1985"},
            is_test=False,
        )

        assert result.field_errors == {}
        assert result.respondent is not None
        assert result.respondent.attributes["date_of_birth"] == "1985-03-07"

    def test_single_iso_value_under_the_bare_key(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth": "1985-03-07"},
            is_test=False,
        )

        assert result.field_errors == {}
        assert result.respondent is not None
        assert result.respondent.attributes["date_of_birth"] == "1985-03-07"

    def test_single_uk_format_value_is_canonicalised(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth": "07/03/1985"},
            is_test=False,
        )

        assert result.field_errors == {}
        assert result.respondent is not None
        assert result.respondent.attributes["date_of_birth"] == "1985-03-07"

    def test_invalid_date_attaches_error_to_the_bare_key(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth-day": "31", "date_of_birth-month": "2", "date_of_birth-year": "1985"},
            is_test=False,
        )

        assert result.respondent is None
        assert "date_of_birth" in result.field_errors

    def test_required_date_missing_entirely_returns_error(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={},
            is_test=False,
        )

        assert result.respondent is None
        assert "date_of_birth" in result.field_errors

    def test_optional_date_left_blank_is_accepted(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(
            uow,
            assembly,
            "date_of_birth",
            field_type=FieldType.DATE,
            on_registration_page=FieldOnRegistrationPage.YES_OPTIONAL,
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth-day": "", "date_of_birth-month": "", "date_of_birth-year": ""},
            is_test=False,
        )

        assert result.field_errors == {}
        assert result.respondent is not None
        assert "date_of_birth" not in result.respondent.attributes

    def test_partial_three_part_input_returns_error(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth-day": "7", "date_of_birth-month": "", "date_of_birth-year": "1985"},
            is_test=False,
        )

        assert result.respondent is None
        assert "date_of_birth" in result.field_errors


class TestYearOfBirthFeedingAnAgeRange:
    """A number an age range is worked out from is a year of birth, so a typo'd year is refused."""

    def _age_from(self, uow, assembly, source_key: str) -> None:
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key="Age",
                label="Age",
                sort_order=10,
                is_derived=True,
                derived_from=[source_key],
                derivation_type=DerivationType.AGE_BRACKET,
                derivation_config={
                    "as_of_date": "2026-05-13",
                    "brackets": [{"from_age": 16, "label": "16+"}],
                    "fallback": "UNKNOWN",
                },
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="16+"), ChoiceOption(value="UNKNOWN")],
            )
        )

    def test_a_typo_d_year_is_refused(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "year_of_birth", field_type=FieldType.INTEGER)
        self._age_from(uow, assembly, "year_of_birth")

        result = submit_registration_by_assembly_id(
            uow, assembly_id=assembly.id, form_data={"year_of_birth": "1880"}, is_test=False
        )

        assert result.respondent is None
        [error] = result.field_errors["year_of_birth"]
        assert error.startswith("The year must be between")

    def test_a_plausible_year_is_stored_and_derived(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "year_of_birth", field_type=FieldType.INTEGER)
        self._age_from(uow, assembly, "year_of_birth")

        result = submit_registration_by_assembly_id(
            uow, assembly_id=assembly.id, form_data={"year_of_birth": "1980"}, is_test=False
        )

        assert result.field_errors == {}
        assert result.respondent.attributes["Age"] == "16+"

    def test_a_number_feeding_no_age_range_is_not_range_checked(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "household_size", field_type=FieldType.INTEGER)
        _add_field(uow, assembly, "year_of_birth", field_type=FieldType.INTEGER)
        self._age_from(uow, assembly, "year_of_birth")

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"household_size": "3000", "year_of_birth": "1980"},
            is_test=False,
        )

        assert result.field_errors == {}
        assert result.respondent.attributes["household_size"] == 3000


class TestDerivedFieldsOnSubmission:
    def test_submission_computes_derived_fields(self, uow):
        uow, assembly = _uow_with_assembly(uow)
        _add_field(uow, assembly, "date_of_birth", field_type=FieldType.DATE)
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id,
                field_key="age_bracket",
                label="Age bracket",
                sort_order=10,
                is_derived=True,
                derived_from=["date_of_birth"],
                derivation_type=DerivationType.AGE_BRACKET,
                derivation_config={
                    "as_of_date": "2026-05-13",
                    "brackets": [
                        {"from_age": 16, "label": "16-21"},
                        {"from_age": 22, "label": "22-29"},
                        {"from_age": 30, "label": "30-54"},
                        {"from_age": 55, "label": "55+"},
                    ],
                    "fallback": "UNKNOWN",
                },
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="30-54"), ChoiceOption(value="UNKNOWN")],
            )
        )

        result = submit_registration_by_assembly_id(
            uow,
            assembly_id=assembly.id,
            form_data={"date_of_birth": "1990-06-15"},
            is_test=False,
        )

        assert result.field_errors == {}
        assert result.respondent is not None
        assert result.respondent.attributes["age_bracket"] == "30-54"
