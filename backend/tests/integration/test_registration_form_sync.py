"""ABOUTME: Integration tests for regenerating generated registration forms when the questions change
ABOUTME: Real database and the application's event handlers, driven through the questions services"""

import uuid

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageHtml
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.service_layer import respondent_field_schema_service
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork

HAND_MADE = "<p>Hand made {{ form_action }} {{ csrf_form_element }}</p>"


@pytest.fixture
def seeded(postgres_session_factory) -> dict[str, uuid.UUID]:
    """An admin, an assembly, and two pages: one generating its form, one edited by hand."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        user = User(email="sync-admin@test.com", global_role=GlobalRole.ADMIN, password_hash="hash123")
        uow.users.add(user)
        assembly = Assembly(
            title="Sync Assembly", question="?", number_to_select=10, allow_multiple_registration_pages=True
        )
        uow.assemblies.add(assembly)
        auto = RegistrationPage(assembly_id=assembly.id, name="auto")
        manual = RegistrationPage(assembly_id=assembly.id, name="manual")
        uow.registration_pages.add(auto)
        uow.registration_pages.add(manual)
        uow.registration_page_html_sources.add(
            RegistrationPageHtml(registration_page_id=auto.id, form_html=HAND_MADE, auto_generate_form=True)
        )
        uow.registration_page_html_sources.add(
            RegistrationPageHtml(registration_page_id=manual.id, form_html=HAND_MADE)
        )
        ids = {"user": user.id, "assembly": assembly.id, "auto": auto.id, "manual": manual.id}
        uow.commit()
    return ids


def _form_html(session_factory, page_id: uuid.UUID) -> str:
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        return uow.registration_page_html_sources.get_by_page_id(page_id).form_html


class TestQuestionChangesRegenerateGeneratedForms:
    def test_adding_a_question_regenerates_the_generated_form(self, postgres_session_factory, seeded):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondent_field_schema_service.add_field(
                uow, seeded["user"], seeded["assembly"], "favourite_colour", label="Favourite colour"
            )
            uow.commit()

        assert 'name="favourite_colour"' in _form_html(postgres_session_factory, seeded["auto"])

    def test_a_hand_edited_form_is_left_alone(self, postgres_session_factory, seeded):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondent_field_schema_service.add_field(uow, seeded["user"], seeded["assembly"], "favourite_colour")
            uow.commit()

        assert _form_html(postgres_session_factory, seeded["manual"]) == HAND_MADE

    def test_adding_a_heading_regenerates_the_generated_form(self, postgres_session_factory, seeded):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondent_field_schema_service.add_content_block(
                uow, seeded["user"], seeded["assembly"], heading="About you"
            )
            uow.commit()

        assert "About you" in _form_html(postgres_session_factory, seeded["auto"])

    def test_a_change_that_rolls_back_leaves_the_form_alone(self, postgres_session_factory, seeded):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            respondent_field_schema_service.add_field(uow, seeded["user"], seeded["assembly"], "favourite_colour")
            uow.rollback()

        assert _form_html(postgres_session_factory, seeded["auto"]) == HAND_MADE
