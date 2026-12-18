"""ABOUTME: The Clone project form's state: its defaults, the values it was sent, and the rules between its parts
ABOUTME: Pure, so the rules the form shows as it changes are tested without a request; the clone service enforces them"""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from opendlp.service_layer.assembly_clone_service import CloneOptions
from opendlp.translations import gettext as _
from opendlp.translations import ngettext

# The parts a person ticks, in the order the form shows them.
PARTS = ("targets", "questions", "registration", "team", "respondents", "preserve_respondent_status")

# Sent by every rendering of the form, so a refresh can tell an unticked box
# from a first visit, which takes the defaults.
SHOWN = "shown"


def respondents_offered(may_view_respondents: bool, respondent_count: int) -> bool:
    """Respondents are offered to whoever may see them, when the project has any."""
    return may_view_respondents and respondent_count > 0


@dataclass(frozen=True)
class CloneForm:
    title: str
    targets: bool = True
    questions: bool = True
    registration: bool = True
    team: bool = False
    respondents: bool = False
    preserve_respondent_status: bool = False
    confirm_no_personal_data: bool = False

    def options(self) -> CloneOptions:
        return CloneOptions(
            title=self.title,
            targets=self.targets,
            questions=self.questions,
            registration=self.registration,
            respondents=self.respondents,
            preserve_respondent_status=self.preserve_respondent_status,
            team=self.team,
            confirm_no_personal_data=self.confirm_no_personal_data,
        )


def read_clone_form(
    values: Mapping[str, str],
    suggested_title: str,
    offer_respondents: bool,
    changed: str = "",
) -> CloneForm:
    """The form as sent, with the rules between its parts applied; its defaults on a first visit.

    ``changed`` names the field the person just changed (htmx sends it as
    HX-Trigger-Name), so a part that needs another switches with it: ticking
    the registration pages or the respondents ticks the questions, and
    unticking the questions unticks both. Respondents go when they are not
    offered, and keeping their statuses and the personal data confirmation go
    with them.
    """
    if SHOWN not in values:
        return CloneForm(title=suggested_title)

    form = CloneForm(
        title=values.get("title", ""),
        confirm_no_personal_data=values.get("confirm_no_personal_data") == "1",
        **{part: values.get(part) == "1" for part in PARTS},
    )

    if changed == "questions" and not form.questions:
        form = replace(form, registration=False, respondents=False)
    elif changed in ("registration", "respondents") and getattr(form, changed):
        form = replace(form, questions=True)

    if not offer_respondents:
        form = replace(form, respondents=False)
    if not form.respondents:
        form = replace(form, preserve_respondent_status=False, confirm_no_personal_data=False)
    return form


def copied_summary(counts: Mapping[str, int]) -> str:
    """What a clone copied, for the message on the new project's page: "4 targets, 12 registration questions"."""
    labels = [
        ("targets", ngettext("%(num)d target", "%(num)d targets", counts.get("targets", 0))),
        (
            "questions",
            ngettext("%(num)d registration question", "%(num)d registration questions", counts.get("questions", 0)),
        ),
        (
            "registration_pages",
            ngettext("%(num)d registration page", "%(num)d registration pages", counts.get("registration_pages", 0)),
        ),
        ("respondents", ngettext("%(num)d respondent", "%(num)d respondents", counts.get("respondents", 0))),
        ("team_members", ngettext("%(num)d team member", "%(num)d team members", counts.get("team_members", 0))),
    ]
    return ", ".join(label for key, label in labels if counts.get(key))


def translated_copy_title(source_title: str, number: int) -> str:
    """The Nth copy title in the request's language: "Climate (copy)", "Climate (copy 2)"."""
    if number == 1:
        return _("%(title)s (copy)", title=source_title)
    return _("%(title)s (copy %(number)d)", title=source_title, number=number)
