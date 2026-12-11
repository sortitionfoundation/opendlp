"""ABOUTME: What a project's type allows - the checks the services run before respondents can arrive
ABOUTME: A template never holds respondents; demo or training projects publish only once confirmed"""

from opendlp.domain.assembly import Assembly
from opendlp.domain.value_objects import ProjectType

from .exceptions import DemoPublishNeedsConfirmation


def refuse_to_go_live_unconfirmed(assembly: Assembly, confirmed_demo: bool) -> None:
    """Raise if a registration page of this project may not go live as asked.

    A demo or training project's page goes live once the person publishing
    confirms that it will not collect real personal data
    (DemoPublishNeedsConfirmation).
    """
    if assembly.project_type is ProjectType.DUMMY and not confirmed_demo:
        raise DemoPublishNeedsConfirmation()
