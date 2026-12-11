"""ABOUTME: What a project's type allows - the checks the services run before respondents can arrive
ABOUTME: A template never holds respondents; demo or training projects publish only once confirmed"""

from opendlp.domain.assembly import Assembly
from opendlp.domain.value_objects import ProjectType

from .exceptions import DemoPublishNeedsConfirmation, TemplateTakesNoRespondents


def refuse_if_template(assembly: Assembly) -> None:
    """Raise TemplateTakesNoRespondents if the project is a template.

    Called by every service that would bring respondents into a project:
    importing them, adding one, loading them from a Google Sheet, running a
    selection or replacement, publishing or reopening a registration page, and
    a test submission on one of its test pages.
    """
    if not assembly.takes_respondents():
        raise TemplateTakesNoRespondents()


def refuse_to_go_live_unconfirmed(assembly: Assembly, confirmed_demo: bool) -> None:
    """Raise if a registration page of this project may not go live as asked.

    A template's pages never go live (TemplateTakesNoRespondents). A demo or
    training project's do, once the person publishing confirms that the page
    will not collect real personal data (DemoPublishNeedsConfirmation).
    """
    refuse_if_template(assembly)
    if assembly.project_type is ProjectType.DUMMY and not confirmed_demo:
        raise DemoPublishNeedsConfirmation()
