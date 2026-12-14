# ABOUTME: Unit tests for the Clone project form's state: defaults, reading what was sent, and the rules between parts
# ABOUTME: Pure functions, no request; the clone service enforces the same rules whatever the form sends

import pytest

from opendlp.entrypoints.clone_project_form import (
    CloneForm,
    copied_summary,
    read_clone_form,
    respondents_offered,
)

SENT = {"shown": "1", "title": "Copy", "targets": "1", "questions": "1", "registration": "1"}


def _read(values, changed="", offer_respondents=True) -> CloneForm:
    return read_clone_form(values, "Suggested", offer_respondents, changed=changed)


class TestDefaults:
    def test_first_visit(self):
        form = _read({})

        assert form == CloneForm(title="Suggested")
        assert (form.targets, form.questions, form.registration, form.team, form.respondents) == (
            True,
            True,
            True,
            False,
            False,
        )

    def test_the_defaults_clone_no_respondents(self):
        options = _read({}).options()

        assert (options.respondents, options.confirm_no_personal_data) == (False, False)


class TestReading:
    def test_unticked_boxes_are_off(self):
        form = _read({**SENT, "targets": ""})

        assert form.targets is False
        assert form.title == "Copy"

    def test_options_carry_the_form(self):
        options = _read({**SENT, "team": "1"}).options()

        assert (options.title, options.team, options.respondents) == ("Copy", True, False)

    def test_options_carry_the_personal_data_confirmation(self):
        options = _read({**SENT, "respondents": "1", "confirm_no_personal_data": "1"}).options()

        assert (options.respondents, options.confirm_no_personal_data) == (True, True)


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

    def test_respondents_go_where_they_are_not_offered(self):
        values = {**SENT, "respondents": "1", "preserve_respondent_status": "1", "confirm_no_personal_data": "1"}

        form = _read(values, offer_respondents=False)

        assert (form.respondents, form.preserve_respondent_status, form.confirm_no_personal_data) == (
            False,
            False,
            False,
        )

    def test_unticking_respondents_drops_the_confirmation(self):
        form = _read({**SENT, "preserve_respondent_status": "1", "confirm_no_personal_data": "1"})

        assert (form.preserve_respondent_status, form.confirm_no_personal_data) == (False, False)

    def test_respondents_kept_when_offered(self):
        form = _read({**SENT, "respondents": "1", "confirm_no_personal_data": "1"})

        assert (form.respondents, form.confirm_no_personal_data) == (True, True)


@pytest.mark.parametrize(
    ("may_view", "count", "offered"),
    [(True, 2, True), (True, 0, False), (False, 2, False)],
)
def test_respondents_offered(may_view, count, offered):
    assert respondents_offered(may_view, count) is offered


def test_copied_summary():
    assert copied_summary({"targets": 1, "questions": 12, "derived_fields": 2, "registration_pages": 0}) == (
        "1 target, 12 registration questions"
    )
    assert copied_summary({}) == ""
