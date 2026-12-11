"""ABOUTME: Unit tests for the pure parts of cloning a project
ABOUTME: Option validation, the clone's type and what it decides, the respondent status reset, and the title"""

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, ProjectType, RespondentStatus
from opendlp.service_layer.assembly_clone_service import (
    CloneOptions,
    choose_clone_title,
    clone_status,
    cloned_project_type,
    copies_demo_details,
    copies_reply_to,
    default_clone_type,
    suggest_clone_title,
    validate_clone_options,
)
from opendlp.service_layer.exceptions import AssemblyTitleTaken, InvalidCloneOptions


class TestValidateCloneOptions:
    def test_defaults_are_valid(self):
        validate_clone_options(CloneOptions())

    @pytest.mark.parametrize(
        "options",
        [
            CloneOptions(questions=False),
            CloneOptions(questions=False, registration=False, respondents=True),
            CloneOptions(respondents=True, project_type=ProjectType.TEMPLATE),
            CloneOptions(respondents=True, project_type=ProjectType.LIVE),
            CloneOptions(preserve_respondent_status=True),
        ],
        ids=[
            "registration-without-questions",
            "respondents-without-questions",
            "respondents-into-a-template",
            "respondents-into-a-live-project",
            "preserve-without-respondents",
        ],
    )
    def test_forbidden_combinations(self, options):
        with pytest.raises(InvalidCloneOptions):
            validate_clone_options(options)

    def test_respondents_are_valid_options(self):
        """Whether the source's respondents may be cloned is its type's say, checked in clone_assembly."""
        validate_clone_options(CloneOptions(respondents=True))

    def test_respondents_into_a_demo_are_valid(self):
        validate_clone_options(CloneOptions(respondents=True, project_type=ProjectType.DUMMY))

    def test_targets_without_questions_is_valid(self):
        validate_clone_options(CloneOptions(questions=False, registration=False))


class TestClonedProjectType:
    @pytest.mark.parametrize(
        ("source", "clone"),
        [
            (ProjectType.LIVE, ProjectType.LIVE),
            (ProjectType.TEMPLATE, ProjectType.LIVE),
            (ProjectType.DUMMY, ProjectType.DUMMY),
        ],
    )
    def test_default_follows_the_source_but_a_template_gives_a_live_project(self, source, clone):
        assert default_clone_type(source) is clone
        assert cloned_project_type(source, None) is clone

    @pytest.mark.parametrize(
        ("source", "requested"),
        [
            (ProjectType.LIVE, ProjectType.TEMPLATE),
            (ProjectType.LIVE, ProjectType.DUMMY),
            (ProjectType.TEMPLATE, ProjectType.TEMPLATE),
            (ProjectType.TEMPLATE, ProjectType.DUMMY),
            (ProjectType.DUMMY, ProjectType.LIVE),
        ],
    )
    def test_any_type_may_be_asked_for(self, source, requested):
        assert cloned_project_type(source, requested) is requested

    def test_a_demo_is_never_saved_as_a_template(self):
        with pytest.raises(InvalidCloneOptions):
            cloned_project_type(ProjectType.DUMMY, ProjectType.TEMPLATE)


class TestWhatTheTypeDecides:
    @pytest.mark.parametrize(
        ("clone_type", "demo_details", "reply_to"),
        [
            (ProjectType.LIVE, False, True),
            (ProjectType.TEMPLATE, False, True),
            (ProjectType.DUMMY, True, False),
        ],
    )
    def test_by_type(self, clone_type, demo_details, reply_to):
        assert copies_demo_details(clone_type) is demo_details
        assert copies_reply_to(clone_type) is reply_to


class TestCloneStatus:
    @pytest.mark.parametrize(
        ("original", "reset"),
        [
            (RespondentStatus.POOL, RespondentStatus.POOL),
            (RespondentStatus.SELECTED, RespondentStatus.POOL),
            (RespondentStatus.CONFIRMED, RespondentStatus.POOL),
            (RespondentStatus.WITHDRAWN, RespondentStatus.POOL),
            (RespondentStatus.TEST_SUBMISSION, RespondentStatus.TEST_SUBMISSION),
        ],
    )
    def test_reset(self, original, reset):
        assert clone_status(original, preserve=False) == reset

    @pytest.mark.parametrize("status", [s for s in RespondentStatus if s != RespondentStatus.DELETED])
    def test_preserve(self, status):
        assert clone_status(status, preserve=True) == status


class TestChooseCloneTitle:
    @pytest.fixture
    def organiser(self, uow):
        user = User(email="organiser@example.com", global_role=GlobalRole.ORGANISER, password_hash="hash")
        uow.users.add(user)
        return user

    @staticmethod
    def _own(uow, user, title):
        assembly = Assembly(title=title)
        uow.assemblies.add(assembly)
        user.assembly_roles.append(
            UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)
        )

    def test_default_is_copy(self, uow, organiser):
        self._own(uow, organiser, "Climate")

        assert choose_clone_title(uow, organiser.id, "Climate", "") == "Climate (copy)"

    def test_takes_the_first_free_copy_number(self, uow, organiser):
        for title in ("Climate", "Climate (copy)", "climate (COPY 2)"):
            self._own(uow, organiser, title)

        assert choose_clone_title(uow, organiser.id, "Climate", "") == "Climate (copy 3)"

    def test_fails_when_every_copy_title_is_taken(self, uow, organiser):
        for title in ["Climate (copy)"] + [f"Climate (copy {n})" for n in range(2, 10)]:
            self._own(uow, organiser, title)

        with pytest.raises(AssemblyTitleTaken):
            choose_clone_title(uow, organiser.id, "Climate", "")

    def test_requested_title_is_stripped(self, uow, organiser):
        assert choose_clone_title(uow, organiser.id, "Climate", "  Demo  ") == "Demo"

    def test_requested_title_that_is_taken_fails(self, uow, organiser):
        self._own(uow, organiser, "Demo")

        with pytest.raises(AssemblyTitleTaken):
            choose_clone_title(uow, organiser.id, "Climate", "demo ")

    def test_a_translated_copy_title_is_used(self, uow, organiser):
        self._own(uow, organiser, "Climate (másolat)")

        def hungarian(title, number):
            return f"{title} (másolat)" if number == 1 else f"{title} ({number}. másolat)"

        assert choose_clone_title(uow, organiser.id, "Climate", "", hungarian) == "Climate (2. másolat)"

    def test_suggestion_is_empty_when_every_copy_title_is_taken(self, uow, organiser):
        for title in ["Climate (copy)"] + [f"Climate (copy {n})" for n in range(2, 10)]:
            self._own(uow, organiser, title)

        assert suggest_clone_title(uow, organiser.id, "Climate") == ""
