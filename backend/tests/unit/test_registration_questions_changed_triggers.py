"""ABOUTME: Checks that every service that changes the registration questions records RegistrationQuestionsChanged
ABOUTME: The block, delete, edit, move and seed writes are covered in test_form_items_service; this covers the rest"""

from datetime import date

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.events import RegistrationQuestionsChanged
from opendlp.domain.registration_content_block import RegistrationContentBlock, form_item_ref
from opendlp.domain.respondent_derivation import AgeBracket, AgeBracketRule
from opendlp.domain.respondent_field_schema import ChoiceOption, FieldType, RespondentFieldDefinition
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.service_layer.respondent_field_schema_service import (
    ReconciliationDiff,
    add_choice_option,
    add_field,
    apply_reconciliation,
    guess_field_types,
    populate_schema_from_headers,
    remove_choice_option,
    reorder_form_items,
    update_choice_option,
    update_content_block,
)
from opendlp.service_layer.target_source_service import (
    AgeBracketSpec,
    ExactCopySpec,
    SourceFieldSpec,
    configure_target_source,
    resync_from_target,
)
from tests.fakes import FakeUnitOfWork
from tests.fakes.activity import was_recorded


@pytest.fixture
def uow():
    with FakeUnitOfWork() as entered:
        yield entered


@pytest.fixture
def user(uow) -> User:
    admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    uow.users.add(admin)
    return admin


@pytest.fixture
def assembly(uow) -> Assembly:
    project = Assembly(title="Test Assembly", number_to_select=40)
    uow.assemblies.add(project)
    return project


def _choice_field(
    uow, assembly: Assembly, field_key: str = "colour", sort_order: int = 10
) -> RespondentFieldDefinition:
    field = RespondentFieldDefinition(
        assembly_id=assembly.id,
        field_key=field_key,
        label=field_key.capitalize(),
        sort_order=sort_order,
        field_type=FieldType.CHOICE_RADIO,
        options=[ChoiceOption(value="Red"), ChoiceOption(value="Blue")],
    )
    uow.respondent_field_definitions.add(field)
    return field


def _category(uow, assembly: Assembly, name: str, values: list[str]) -> TargetCategory:
    category = TargetCategory(
        assembly_id=assembly.id, name=name, values=[TargetValue(value=value, min=1, max=5) for value in values]
    )
    uow.target_categories.add(category)
    return category


def _recorded(uow, assembly: Assembly) -> bool:
    return was_recorded(uow, RegistrationQuestionsChanged, assembly.id)


class TestQuestionWritesRecordTheEvent:
    def test_populate_schema_from_headers(self, uow, assembly):
        populate_schema_from_headers(uow, assembly.id, ["id", "colour"], "id")
        assert _recorded(uow, assembly)

    def test_add_field(self, uow, user, assembly):
        add_field(uow, user.id, assembly.id, "colour")
        assert _recorded(uow, assembly)

    def test_guess_field_types(self, uow, user, assembly):
        """A text field named after a target becomes a choice of the target's values."""
        uow.respondent_field_definitions.add(
            RespondentFieldDefinition(
                assembly_id=assembly.id, field_key="colour", label="Colour", sort_order=10, field_type=FieldType.TEXT
            )
        )
        _category(uow, assembly, "colour", ["Red", "Blue"])

        assert guess_field_types(uow, user.id, assembly.id)
        assert _recorded(uow, assembly)

    def test_guess_field_types_that_changes_nothing_records_nothing(self, uow, user, assembly):
        _choice_field(uow, assembly)

        assert guess_field_types(uow, user.id, assembly.id) == {}
        assert not _recorded(uow, assembly)

    def test_add_choice_option(self, uow, user, assembly):
        field = _choice_field(uow, assembly)
        add_choice_option(uow, user.id, assembly.id, field.id, "Green")
        assert _recorded(uow, assembly)

    def test_update_choice_option(self, uow, user, assembly):
        field = _choice_field(uow, assembly)
        update_choice_option(uow, user.id, assembly.id, field.id, "Red", "Crimson")
        assert _recorded(uow, assembly)

    def test_remove_choice_option(self, uow, user, assembly):
        field = _choice_field(uow, assembly)
        remove_choice_option(uow, user.id, assembly.id, field.id, "Red")
        assert _recorded(uow, assembly)

    def test_reorder_form_items(self, uow, user, assembly):
        first = _choice_field(uow, assembly, "colour", 10)
        second = _choice_field(uow, assembly, "shape", 20)
        reorder_form_items(uow, user.id, assembly.id, [form_item_ref(second), form_item_ref(first)])
        assert _recorded(uow, assembly)

    def test_update_content_block(self, uow, user, assembly):
        block = RegistrationContentBlock(assembly_id=assembly.id, sort_order=10, heading="About you")
        uow.registration_content_blocks.add(block)
        update_content_block(uow, user.id, assembly.id, block.id, heading="About yourself")
        assert _recorded(uow, assembly)

    def test_apply_reconciliation(self, uow, assembly):
        apply_reconciliation(uow, assembly.id, ReconciliationDiff(assembly_id=assembly.id, new_keys=["shape"]))
        assert _recorded(uow, assembly)


class TestTargetSourceWritesRecordTheEvent:
    def test_configuring_an_exact_copy_adds_a_question(self, uow, user, assembly):
        category = _category(uow, assembly, "Gender", ["Male", "Female"])
        configure_target_source(uow, user.id, assembly.id, category.id, ExactCopySpec())
        assert _recorded(uow, assembly)

    def test_configuring_a_derivation_adds_its_source_question(self, uow, user, assembly):
        """The date of birth is asked on the form; the age bracket derived from it is not."""
        category = _category(uow, assembly, "Age bracket", ["16-29", "30-99"])
        rule = AgeBracketRule(as_of_date=date(2026, 5, 13), brackets=(AgeBracket(16, "16-29"), AgeBracket(30, "30-99")))
        spec = AgeBracketSpec(rule=rule, source=SourceFieldSpec(field_key="date_of_birth", field_type=FieldType.DATE))

        configure_target_source(uow, user.id, assembly.id, category.id, spec)

        assert _recorded(uow, assembly)

    def test_resyncing_an_exact_copy_changes_its_options(self, uow, user, assembly):
        category = _category(uow, assembly, "Gender", ["Male", "Female"])
        field = _choice_field(uow, assembly, "Gender")
        field.options = [ChoiceOption(value="Male"), ChoiceOption(value="Female")]
        field.target_category_id = category.id
        category.add_value(TargetValue(value="Other", min=0, max=5))

        resync_from_target(uow, user.id, assembly.id, category.id)

        assert _recorded(uow, assembly)
