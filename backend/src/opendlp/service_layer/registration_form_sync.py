"""ABOUTME: Keeps the form HTML of registration pages that generate it in step with the questions
ABOUTME: The handler for RegistrationQuestionsChanged, and the regeneration the page services call directly"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import uuid

    from opendlp.domain.events import RegistrationQuestionsChanged
    from opendlp.domain.registration_page import RegistrationPageHtml
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


def regenerate_form(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, source: RegistrationPageHtml) -> bool:
    """Rebuild one page's form from the assembly's questions as they now stand. Returns whether it changed."""
    fields = uow.respondent_field_definitions.list_by_assembly(assembly_id)
    blocks = uow.registration_content_blocks.list_by_assembly(assembly_id)
    return source.regenerate_form(fields, blocks)


def regenerate_generated_forms(event: RegistrationQuestionsChanged, uow: AbstractUnitOfWork) -> None:
    """Rebuild the form of every page of the assembly that generates its form from the questions.

    Runs in the caller's transaction, so the rebuilt forms commit or roll back
    with the change to the questions. Pages whose form is edited by hand are
    left alone.
    """
    sources = [
        source
        for page in uow.registration_pages.list_by_assembly_id(event.assembly_id)
        if (source := uow.registration_page_html_sources.get_by_page_id(page.id)) is not None
        and source.auto_generate_form
    ]
    if not sources:
        return
    fields = uow.respondent_field_definitions.list_by_assembly(event.assembly_id)
    blocks = uow.registration_content_blocks.list_by_assembly(event.assembly_id)
    for source in sources:
        source.regenerate_form(fields, blocks)
