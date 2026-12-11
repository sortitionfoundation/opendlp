"""ABOUTME: The Clone project form's state: its defaults, the values it was sent, and the rules between its parts
ABOUTME: Pure, so the rules the form shows as it changes are tested without a request; the clone service enforces them"""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from opendlp.domain.value_objects import ProjectType
from opendlp.service_layer.assembly_clone_service import CloneOptions, default_clone_type
from opendlp.translations import gettext as _
from opendlp.translations import lazy_gettext as _l
from opendlp.translations import ngettext

# The parts a person ticks, in the order the form shows them.
PARTS = ("targets", "questions", "registration", "team", "respondents", "preserve_respondent_status")

# Sent by every rendering of the form, so a refresh can tell an unticked box
# from a first visit, which takes the defaults.
SHOWN = "shown"


# What each type of copy takes, beside its radio. The rules are the clone
# service's (copies_demo_details, copies_reply_to).
CLONE_TYPE_HELP = {
    ProjectType.LIVE: _l("A real project. The framing question, first event date and panel size are left to fill in."),
    ProjectType.TEMPLATE: _l("A starting point for live projects. It never holds respondents."),
    ProjectType.DUMMY: _l(
        "Ready for a demo or training, question and dates included. Never use real personal data in it; its "
        "emails have no reply-to address."
    ),
}


def clone_types(source_type: ProjectType) -> list[ProjectType]:
    """The types a copy of this project may be: any, but a demo or training project is never saved as a template."""
    return [t for t in ProjectType if not (source_type is ProjectType.DUMMY and t is ProjectType.TEMPLATE)]


def respondents_offered(source_type: ProjectType, clone_type: ProjectType, may_view_respondents: bool) -> bool:
    """Respondents are offered only from a demo or training project, into another one, to whoever may see them."""
    return may_view_respondents and source_type is ProjectType.DUMMY and clone_type is ProjectType.DUMMY


@dataclass(frozen=True)
class CloneForm:
    project_type: ProjectType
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
            project_type=self.project_type,
        )


def read_clone_form(
    values: Mapping[str, str],
    source_type: ProjectType,
    suggested_title: str,
    may_view_respondents: bool,
    changed: str = "",
) -> CloneForm:
    """The form as sent, with the rules between its parts applied; its defaults on a first visit.

    ``changed`` names the field the person just changed (htmx sends it as
    HX-Trigger-Name), so a part that needs another switches with it: ticking
    the registration pages or the respondents ticks the questions, and
    unticking the questions unticks both. Respondents go when the copy's type
    or the source does not take them, and keeping their statuses and the
    personal data confirmation go with them.
    """
    if SHOWN not in values:
        return CloneForm(project_type=default_clone_type(source_type), title=suggested_title)

    try:
        project_type = ProjectType[values.get("project_type", "")]
    except KeyError:
        project_type = default_clone_type(source_type)
    if project_type not in clone_types(source_type):
        project_type = default_clone_type(source_type)

    form = CloneForm(
        project_type=project_type,
        title=values.get("title", ""),
        confirm_no_personal_data=values.get("confirm_no_personal_data") == "1",
        **{part: values.get(part) == "1" for part in PARTS},
    )

    if changed == "questions" and not form.questions:
        form = replace(form, registration=False, respondents=False)
    elif changed in ("registration", "respondents") and getattr(form, changed):
        form = replace(form, questions=True)

    if not respondents_offered(source_type, form.project_type, may_view_respondents):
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
