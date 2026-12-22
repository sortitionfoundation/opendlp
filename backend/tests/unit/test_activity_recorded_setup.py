"""ABOUTME: Checks the activity recorded when a project's questions, target sources, settings and address check change
ABOUTME: As test_activity_recorded does for the rest: drives the real services and reads the events they record"""

import io

import pytest
from PIL import Image

from opendlp.domain import activity_events as activity
from opendlp.domain.address_check import AddressCheckDecision
from opendlp.domain.registration_content_block import form_item_ref
from opendlp.domain.respondent_derivation import LargeMappingRule
from opendlp.domain.respondent_field_schema import ChoiceOption, DerivationType, FieldType
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.service_layer import respondent_field_schema_service as questions
from opendlp.service_layer import target_source_service as sources
from opendlp.service_layer.address_check_service import (
    disable_address_check,
    enable_address_check,
    set_address_check_questions,
)
from opendlp.service_layer.address_review_service import clear_address_check_decision, decide_address_check
from opendlp.service_layer.assembly_service import (
    add_assembly_gsheet,
    update_assembly_gsheet,
    update_csv_config,
    update_selection_settings,
)
from opendlp.service_layer.derivation_service import recompute_derived_field, upload_large_mapping
from opendlp.service_layer.email_template_service import (
    create_email_template,
    delete_email_template,
    update_email_template,
)
from opendlp.service_layer.form_order import current_form_items
from opendlp.service_layer.invited_address_service import delete_invited_addresses, replace_invited_addresses
from opendlp.service_layer.registration_document_service import (
    add_registration_document,
    delete_registration_document,
    set_registration_document_label,
)
from opendlp.service_layer.registration_image_service import (
    add_registration_image,
    delete_registration_image,
    set_registration_image_alt,
)
from tests.fakes.activity import recorded
from tests.unit.address_check_helpers import add_admin, add_invited, add_project, add_respondent, configure

SHEET_URL = "https://docs.google.com/spreadsheets/d/{}/edit"


@pytest.fixture
def admin(uow):
    return add_admin(uow)


@pytest.fixture
def assembly(uow):
    return add_project(uow)


def _only(uow, event_class):
    """The one activity event since the last look, which must be of this class."""
    (event,) = recorded(uow)
    assert type(event) is event_class
    uow.events.clear()
    return event


class TestQuestions:
    @pytest.fixture
    def colour(self, uow, admin, assembly):
        field = questions.add_field(
            uow,
            admin.id,
            assembly.id,
            "colour",
            field_type=FieldType.CHOICE_RADIO,
            options=[ChoiceOption("Red"), ChoiceOption("Blue")],
        )
        uow.events.clear()
        return field

    def test_added_and_deleted(self, uow, admin, assembly):
        field = questions.add_field(uow, admin.id, assembly.id, "colour")
        questions.delete_field(uow, admin.id, assembly.id, field.id)
        assert recorded(uow) == [
            activity.RespondentFieldAdded(assembly.id, field_id=field.id, field_key="colour"),
            activity.RespondentFieldDeleted(assembly.id, field_id=field.id, field_key="colour"),
        ]

    def test_changed(self, uow, admin, assembly, colour):
        for _ in range(2):
            questions.update_field(uow, admin.id, assembly.id, colour.id, label="Favourite colour", help_text="Any")
        event = _only(uow, activity.RespondentFieldChanged)
        assert event.changes == {"label": ["Colour", "Favourite colour"], "help_text": ["", "Any"]}

    def test_options_changed_one_at_a_time(self, uow, admin, assembly, colour):
        questions.add_choice_option(uow, admin.id, assembly.id, colour.id, "Green")
        assert _only(uow, activity.RespondentFieldChanged).changes == {"options": ["Red, Blue", "Red, Blue, Green"]}
        questions.update_choice_option(uow, admin.id, assembly.id, colour.id, "Green", "Green", "Like grass")
        assert _only(uow, activity.RespondentFieldChanged).changes == {"option_help_text": None}
        questions.update_choice_option(uow, admin.id, assembly.id, colour.id, "Red", "Crimson")
        assert _only(uow, activity.RespondentFieldChanged).changes == {
            "options": ["Red, Blue, Green", "Crimson, Blue, Green"]
        }
        questions.remove_choice_option(uow, admin.id, assembly.id, colour.id, "Blue")
        assert _only(uow, activity.RespondentFieldChanged).changes == {
            "options": ["Crimson, Blue, Green", "Crimson, Green"]
        }

    def test_added_for_a_csv(self, uow, assembly):
        for _ in range(2):
            questions.update_schema_from_headers(uow, assembly.id, ["id", "postcode", "town", "age"], "id")
        assert _only(uow, activity.RespondentFieldsAdded).field_keys == ("town", "age")

    def test_the_standard_ones_added(self, uow, admin):
        assembly = add_project(uow, questions=False)
        for _ in range(2):
            questions.initialise_empty_schema(uow, admin.id, assembly.id)
        assert "email" in _only(uow, activity.RespondentFieldsAdded).field_keys

    def test_types_guessed(self, uow, admin, assembly):
        add_respondent(uow, assembly, "12")
        questions.guess_field_types(uow, admin.id, assembly.id)
        assert _only(uow, activity.FieldTypesGuessed).types["line1"] is FieldType.INTEGER

    def test_put_in_another_order(self, uow, admin, assembly):
        refs = [form_item_ref(item) for item in current_form_items(uow, assembly.id)]
        for _ in range(2):
            questions.reorder_form_items(uow, admin.id, assembly.id, refs[::-1])
        _only(uow, activity.FormItemsReordered)
        for _ in range(2):
            questions.move_form_item(uow, admin.id, assembly.id, refs[1], "top")
        _only(uow, activity.FormItemsReordered)

    def test_text_among_them(self, uow, admin, assembly):
        block = questions.add_content_block(uow, admin.id, assembly.id, heading="You", body_html="<p>Hi</p>")
        for _ in range(2):
            questions.update_content_block(uow, admin.id, assembly.id, block.id, "About you", "<p>Hello</p>")
        questions.delete_content_block(uow, admin.id, assembly.id, block.id)
        assert recorded(uow) == [
            activity.ContentBlockAdded(assembly.id, block_id=block.id, heading="You"),
            activity.ContentBlockChanged(
                assembly.id,
                block_id=block.id,
                heading="About you",
                changes={"heading": ["You", "About you"], "body_html": {"old_length": 9, "new_length": 12}},
            ),
            activity.ContentBlockDeleted(assembly.id, block_id=block.id, heading="About you"),
        ]


class TestTargetSources:
    @pytest.fixture
    def region(self, uow, assembly):
        category = TargetCategory(assembly_id=assembly.id, name="region")
        category.values = [TargetValue("North", 1, 2), TargetValue("South", 1, 2)]
        uow.target_categories.add(category)
        return category

    def test_a_question_with_the_targets_own_values(self, uow, admin, assembly, region):
        named = {"category_id": region.id, "target_name": "region"}
        (field,), _report = sources.configure_target_source(
            uow, admin.id, assembly.id, region.id, sources.ExactCopySpec()
        )
        sources.resync_from_target(uow, admin.id, assembly.id, region.id)
        for _ in range(2):
            sources.unlink(uow, admin.id, assembly.id, region.id)
        for _ in range(2):
            sources.adopt_field(uow, admin.id, assembly.id, region.id, field.id)
        assert recorded(uow) == [
            activity.TargetSourceConfigured(assembly.id, **named, field_key="region", derivation=None),
            activity.TargetResynced(assembly.id, **named, field_key="region"),
            activity.TargetSourceUnlinked(assembly.id, **named),
            activity.FieldAdopted(assembly.id, **named, field_key="region"),
        ]

    def test_a_mapping_file(self, uow, admin, assembly, region):
        add_respondent(uow, assembly, "12 High St")
        postcode = uow.respondent_field_definitions.get_by_assembly_and_key(assembly.id, "postcode")
        spec = sources.LargeMappingSpec(
            rule=LargeMappingRule(), source=sources.SourceFieldSpec(reuse_field_id=postcode.id)
        )
        fields, _report = sources.configure_target_source(uow, admin.id, assembly.id, region.id, spec)
        assert _only(uow, activity.TargetSourceConfigured).derivation is DerivationType.LARGE_MAPPING

        derived = fields[-1]
        entered = uow.respondents.get_by_assembly_id(assembly.id)[0].attributes["postcode"]
        upload_large_mapping(uow, admin.id, assembly.id, derived.id, f"postcode,region\n{entered},North\n")
        assert _only(uow, activity.LargeMappingUploaded).count == 1
        recompute_derived_field(uow, admin.id, assembly.id, derived.id)
        assert _only(uow, activity.DerivedFieldRecomputed).count == 1


class TestSettings:
    def test_google_sheet(self, uow, admin, assembly):
        add_assembly_gsheet(uow, assembly.id, admin.id, SHEET_URL.format("one"))
        assert _only(uow, activity.GSheetConfigured).spreadsheet_id == "one"
        for _ in range(2):
            update_assembly_gsheet(
                uow, assembly.id, admin.id, url=SHEET_URL.format("two"), select_targets_tab="Quotas", id_column="ref"
            )
        assert recorded(uow) == [
            activity.GSheetConfigChanged(
                assembly.id,
                changes={
                    "url": [SHEET_URL.format("one"), SHEET_URL.format("two")],
                    "select_targets_tab": ["Categories", "Quotas"],
                },
            ),
            activity.SelectionSettingsChanged(assembly.id, changes={"id_column": ["external_id", "ref"]}),
        ]

    def test_selection_settings(self, uow, admin, assembly):
        for _ in range(2):
            update_selection_settings(uow, admin.id, assembly.id, columns_to_keep=["town", "age"])
        assert _only(uow, activity.SelectionSettingsChanged).changes == {"columns_to_keep": ["", "town, age"]}

    def test_csv_settings_leave_out_the_last_import(self, uow, admin, assembly):
        update_csv_config(uow, admin.id, assembly.id, last_import_filename="people.csv")
        assert recorded(uow) == []
        update_csv_config(uow, admin.id, assembly.id, csv_id_column="ref")
        assert _only(uow, activity.CSVConfigChanged).changes == {"csv_id_column": ["external_id", "ref"]}


class TestAssets:
    def test_images(self, uow, admin, assembly):
        content = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(content, "PNG")
        image = add_registration_image(uow, admin.id, assembly.id, content.getvalue(), alt="A red square")
        for _ in range(2):
            set_registration_image_alt(uow, admin.id, assembly.id, image.id, "Red")
        add_registration_image(uow, admin.id, assembly.id, content.getvalue(), alt="A square")
        delete_registration_image(uow, admin.id, assembly.id, image.id)
        assert recorded(uow) == [
            activity.RegistrationImageAdded(assembly.id, image_id=image.id),
            activity.RegistrationImageAltTextChanged(assembly.id, image_id=image.id),
            activity.RegistrationImageAltTextChanged(assembly.id, image_id=image.id),
            activity.RegistrationImageDeleted(assembly.id, image_id=image.id),
        ]

    def test_documents(self, uow, admin, assembly):
        content = b"%PDF-1.7\nbody\n%%EOF\n"
        document = add_registration_document(uow, admin.id, assembly.id, content, label="Pack")
        for _ in range(2):
            set_registration_document_label(uow, admin.id, assembly.id, document.id, "Information pack")
        add_registration_document(uow, admin.id, assembly.id, content, label="Pack")
        delete_registration_document(uow, admin.id, assembly.id, document.id)
        ref = {"document_id": document.id}
        assert recorded(uow) == [
            activity.RegistrationDocumentAdded(assembly.id, **ref, label="Pack"),
            activity.RegistrationDocumentRelabelled(assembly.id, **ref, label="Information pack", old_label="Pack"),
            activity.RegistrationDocumentRelabelled(assembly.id, **ref, label="Pack", old_label="Information pack"),
            activity.RegistrationDocumentDeleted(assembly.id, **ref, label="Pack"),
        ]

    def test_emails_never_say_who_replies_go_to(self, uow, admin, assembly):
        template = create_email_template(
            uow, admin.id, assembly.id, name="Thanks", subject="Thanks", body_html="<p>Ta</p>"
        )
        for _ in range(2):
            update_email_template(
                uow,
                admin.id,
                template.id,
                subject="Thank you",
                body_html="<p>Thanks</p>",
                reply_to_name="Sam",
                reply_to_email="sam@example.com",
            )
        delete_email_template(uow, admin.id, template.id)
        named = {"template_id": template.id, "template_name": "Thanks"}
        assert recorded(uow) == [
            activity.EmailTemplateCreated(assembly.id, **named),
            activity.EmailTemplateChanged(
                assembly.id,
                **named,
                changes={
                    "subject": ["Thanks", "Thank you"],
                    "email_body": {"old_length": 9, "new_length": 13},
                    "reply_to_name": None,
                    "reply_to_email": None,
                },
            ),
            activity.EmailTemplateDeleted(assembly.id, **named),
        ]


class TestAddressCheck:
    def test_turned_on_and_off(self, uow, admin, assembly):
        configure(assembly)
        add_invited(uow, assembly, "12 HIGH STREET")
        add_respondent(uow, assembly, "12 High St")
        for switch in (enable_address_check, disable_address_check):
            for _ in range(2):
                switch(uow, admin.id, assembly.id)
        assert recorded(uow) == [
            activity.AddressCheckTurnedOn(
                assembly.id, recheck={"ok": 1, "check": 0, "changed": 1, "bad_decisions_cleared": 0}
            ),
            activity.AddressCheckTurnedOff(assembly.id),
        ]

    def test_questions_chosen(self, uow, admin, assembly):
        for _ in range(2):
            set_address_check_questions(uow, admin.id, assembly.id, "postcode", ["line1"])
        assert recorded(uow) == [
            activity.AddressCheckQuestionsChanged(
                assembly.id, postcode_field_key="postcode", address_line_field_keys=("line1",), recheck=None
            )
        ]

    def test_invited_addresses(self, uow, admin, assembly):
        replace_invited_addresses(uow, admin.id, assembly.id, "AB1 2CD,12 HIGH STREET\nAB1 2CD,14 HIGH STREET\n")
        replace_invited_addresses(uow, admin.id, assembly.id, "AB1 2CD,12 HIGH STREET\n")
        for _ in range(2):
            delete_invited_addresses(uow, admin.id, assembly.id)
        assert recorded(uow) == [
            activity.InvitedAddressesReplaced(assembly.id, count=2, added=2, removed=0, recheck=None),
            activity.InvitedAddressesReplaced(assembly.id, count=1, added=0, removed=1, recheck=None),
            activity.InvitedAddressesDeleted(assembly.id, count=1),
        ]

    def test_a_decision_leaves_out_the_reviewers_note(self, uow, admin, assembly):
        configure(assembly, enabled=True)
        respondent = add_respondent(uow, assembly, "12 High St")
        decide_address_check(uow, admin.id, assembly.id, respondent.id, AddressCheckDecision.BAD, note="Moved away")
        for _ in range(2):
            clear_address_check_decision(uow, admin.id, assembly.id, respondent.id)
        assert recorded(uow) == [
            activity.AddressCheckDecided(assembly.id, respondent_id=respondent.id, decision=AddressCheckDecision.BAD),
            activity.AddressCheckDecisionCleared(assembly.id, respondent_id=respondent.id),
        ]
