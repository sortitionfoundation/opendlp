# ABOUTME: Unit tests for the Clone project form's state: defaults, reading what was sent, and the rules between parts
# ABOUTME: Pure functions, no request; the clone service enforces the same rules whatever the form sends

import pytest

from opendlp.domain.value_objects import ProjectType
from opendlp.entrypoints.clone_project_form import (
    CloneForm,
    clone_types,
    copied_summary,
    read_clone_form,
    respondents_offered,
)

SENT = {"shown": "1", "title": "Copy", "project_type": "DUMMY", "targets": "1", "questions": "1", "registration": "1"}


def _read(values, source_type=ProjectType.DUMMY, changed="", may_view_respondents=True) -> CloneForm:
    return read_clone_form(values, source_type, "Suggested", may_view_respondents, changed=changed)


class TestDefaults:
    @pytest.mark.parametrize(
        ("source_type", "clone_type"),
        [
            (ProjectType.LIVE, ProjectType.LIVE),
            (ProjectType.TEMPLATE, ProjectType.LIVE),
            (ProjectType.DUMMY, ProjectType.DUMMY),
        ],
    )
    def test_first_visit(self, source_type, clone_type):
        form = _read({}, source_type)

        assert form == CloneForm(project_type=clone_type, title="Suggested")
        assert (form.targets, form.questions, form.registration, form.team, form.respondents) == (
            True,
            True,
            True,
            False,
            False,
        )


class TestReading:
    def test_unticked_boxes_are_off(self):
        form = _read({**SENT, "targets": ""})

        assert form.targets is False
        assert form.title == "Copy"

    def test_an_unknown_or_unoffered_type_falls_back_to_the_default(self):
        assert _read({**SENT, "project_type": "NOPE"}).project_type is ProjectType.DUMMY
        assert _read({**SENT, "project_type": "TEMPLATE"}).project_type is ProjectType.DUMMY

    def test_options_carry_the_form(self):
        options = _read({**SENT, "team": "1"}).options()

        assert (options.title, options.team, options.project_type) == ("Copy", True, ProjectType.DUMMY)


class TestRules:
    def test_unticking_questions_unticks_what_needs_them(self):
        form = _read({**SENT, "questions": "", "respondents": "1"}, changed="questions")

        assert (form.questions, form.registration, form.respondents) == (False, False, False)

    @pytest.mark.parametrize("part", ["registration", "respondents"])
    def test_ticking_a_part_that_needs_the_questions_ticks_them(self, part):
        form = _read({**SENT, "questions": "", "registration": "", part: "1"}, changed=part)

        assert form.questions is True
        assert getattr(form, part) is True

    def test_without_a_change_named_the_parts_are_as_sent(self):
        """A plain POST: the service refuses what does not fit, and the form says why."""
        form = _read({**SENT, "questions": ""})

        assert (form.questions, form.registration) == (False, True)

    @pytest.mark.parametrize(
        ("source_type", "project_type", "may_view"),
        [
            (ProjectType.LIVE, "DUMMY", True),
            (ProjectType.DUMMY, "LIVE", True),
            (ProjectType.DUMMY, "DUMMY", False),
        ],
    )
    def test_respondents_go_where_they_are_not_offered(self, source_type, project_type, may_view):
        values = {
            **SENT,
            "project_type": project_type,
            "respondents": "1",
            "preserve_respondent_status": "1",
            "confirm_no_personal_data": "1",
        }

        form = _read(values, source_type, may_view_respondents=may_view)

        assert (form.respondents, form.preserve_respondent_status, form.confirm_no_personal_data) == (
            False,
            False,
            False,
        )

    def test_respondents_kept_from_a_demo_into_a_demo(self):
        form = _read({**SENT, "respondents": "1", "confirm_no_personal_data": "1"})

        assert (form.respondents, form.confirm_no_personal_data) == (True, True)


def test_clone_types():
    assert clone_types(ProjectType.LIVE) == list(ProjectType)
    assert ProjectType.TEMPLATE not in clone_types(ProjectType.DUMMY)


def test_respondents_offered():
    assert respondents_offered(ProjectType.DUMMY, ProjectType.DUMMY, True)
    assert not respondents_offered(ProjectType.LIVE, ProjectType.DUMMY, True)


def test_copied_summary():
    assert copied_summary({"targets": 1, "questions": 12, "derived_fields": 2, "registration_pages": 0}) == (
        "1 target, 12 registration questions"
    )
    assert copied_summary({}) == ""
