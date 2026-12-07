"""ABOUTME: Unit tests for the handlers of RegistrationQuestionsChanged
ABOUTME: Stamping when the questions changed, regenerating generated forms, and the order the handlers run in"""

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.events import RegistrationQuestionsChanged
from opendlp.domain.registration_content_block import RegistrationContentBlock
from opendlp.domain.registration_page import (
    RegistrationPage,
    RegistrationPageHtml,
    generate_starter_form_html,
    generate_starter_form_html_govuk,
)
from opendlp.domain.respondent_field_schema import RespondentFieldDefinition
from opendlp.domain.value_objects import ContentStyle
from opendlp.service_layer import form_order, handlers, registration_form_sync
from tests.fakes import FakeUnitOfWork


@pytest.fixture
def uow():
    with FakeUnitOfWork() as entered:
        yield entered


@pytest.fixture
def assembly(uow) -> Assembly:
    project = Assembly(title="Test Assembly", number_to_select=40)
    uow.assemblies.add(project)
    return project


def _page(
    uow, assembly: Assembly, name: str, *, auto: bool, style: ContentStyle = ContentStyle.GOVUK
) -> RegistrationPageHtml:
    page = RegistrationPage(assembly_id=assembly.id, name=name)
    uow.registration_pages.add(page)
    source = RegistrationPageHtml(
        registration_page_id=page.id, form_html="<p>Hand made</p>", content_style=style, auto_generate_form=auto
    )
    uow.registration_page_html_sources.add(source)
    return source


def _question(uow, assembly: Assembly, key: str = "first_name") -> RespondentFieldDefinition:
    field = RespondentFieldDefinition(assembly_id=assembly.id, field_key=key, label="First name", sort_order=10)
    uow.respondent_field_definitions.add(field)
    return field


class TestMarkQuestionsChanged:
    def test_stamps_the_assembly(self, uow, assembly):
        """The "form is behind" warning compares the form against this stamp."""
        form_order.mark_questions_changed(RegistrationQuestionsChanged(assembly.id), uow)

        assert uow.assemblies.get(assembly.id).questions_updated_at is not None

    def test_a_missing_assembly_is_ignored(self, uow):
        other = Assembly(title="Not stored")

        form_order.mark_questions_changed(RegistrationQuestionsChanged(other.id), uow)


class TestRegenerateGeneratedForms:
    def test_regenerates_a_page_that_generates_its_form(self, uow, assembly):
        source = _page(uow, assembly, "auto", auto=True)
        field = _question(uow, assembly)

        registration_form_sync.regenerate_generated_forms(RegistrationQuestionsChanged(assembly.id), uow)

        assert source.form_html == generate_starter_form_html_govuk([field])

    def test_leaves_a_hand_edited_page_alone(self, uow, assembly):
        source = _page(uow, assembly, "manual", auto=False)
        _question(uow, assembly)

        registration_form_sync.regenerate_generated_forms(RegistrationQuestionsChanged(assembly.id), uow)

        assert source.form_html == "<p>Hand made</p>"

    def test_each_page_gets_its_own_style(self, uow, assembly):
        accessible = _page(uow, assembly, "accessible", auto=True)
        plain = _page(uow, assembly, "plain", auto=True, style=ContentStyle.PLAIN)
        field = _question(uow, assembly)

        registration_form_sync.regenerate_generated_forms(RegistrationQuestionsChanged(assembly.id), uow)

        assert accessible.form_html == generate_starter_form_html_govuk([field])
        assert plain.form_html == generate_starter_form_html([field])

    def test_headings_among_the_questions_are_included(self, uow, assembly):
        source = _page(uow, assembly, "auto", auto=True)
        uow.registration_content_blocks.add(
            RegistrationContentBlock(assembly_id=assembly.id, sort_order=5, heading="About you")
        )

        registration_form_sync.regenerate_generated_forms(RegistrationQuestionsChanged(assembly.id), uow)

        assert "About you" in source.form_html

    def test_other_assemblies_are_left_alone(self, uow, assembly):
        other = Assembly(title="Other")
        uow.assemblies.add(other)
        source = _page(uow, other, "auto", auto=True)
        _question(uow, assembly)

        registration_form_sync.regenerate_generated_forms(RegistrationQuestionsChanged(assembly.id), uow)

        assert source.form_html == "<p>Hand made</p>"


class TestRegistration:
    def test_the_stamp_runs_first(self, task_runner):
        """Stamping before regenerating leaves a regenerated form no older than the questions."""
        registered = handlers.build_event_handlers(task_runner)[RegistrationQuestionsChanged]

        assert registered == [form_order.mark_questions_changed, registration_form_sync.regenerate_generated_forms]

    def test_recording_the_event_with_the_application_handlers_stamps_the_assembly(self, task_runner):
        with FakeUnitOfWork(event_handlers=handlers.build_event_handlers(task_runner)) as uow:
            assembly = Assembly(title="Test Assembly")
            uow.assemblies.add(assembly)

            uow.record(RegistrationQuestionsChanged(assembly.id))

            assert uow.assemblies.get(assembly.id).questions_updated_at is not None

    def test_recording_the_event_with_the_application_handlers_regenerates_the_form(self, task_runner):
        """A regenerated form is no older than the questions, so the "form is behind" warning stays quiet."""
        with FakeUnitOfWork(event_handlers=handlers.build_event_handlers(task_runner)) as uow:
            assembly = Assembly(title="Test Assembly")
            uow.assemblies.add(assembly)
            source = _page(uow, assembly, "auto", auto=True)
            field = _question(uow, assembly)

            uow.record(RegistrationQuestionsChanged(assembly.id))

            assert source.form_html == generate_starter_form_html_govuk([field])
            assert source.form_updated_at >= uow.assemblies.get(assembly.id).questions_updated_at
