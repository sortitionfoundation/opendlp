"""ABOUTME: Unit tests for the registration page service layer
ABOUTME: Covers management functions, public lookup and visibility resolution"""

import uuid

import pytest
from jinja2 import UndefinedError

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_content_block import RegistrationContentBlock
from opendlp.domain.registration_page import (
    STARTER_THANK_YOU_HTML,
    RegistrationPage,
    RegistrationPageAction,
    RegistrationPageSource,
    RegistrationPageStatus,
    generate_initial_intro_html,
    generate_starter_form_html,
    generate_starter_form_html_govuk,
)
from opendlp.domain.respondent_field_schema import (
    FieldType,
    RespondentFieldDefinition,
)
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, AssemblyStatus, ContentStyle, GlobalRole
from opendlp.service_layer import registration_page_service as service
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    InsufficientPermissions,
    ProjectArchived,
    RegistrationPageNotFoundError,
    RegistrationPageNotReady,
    SlugError,
    UserNotFoundError,
)
from opendlp.service_layer.registration_page_service import page_for_assembly
from tests.fakes import FakeUnitOfWork

READY_HTML = "<form>{{ csrf_form_element }} {{ form_action }}</form>"


def _admin(uow: FakeUnitOfWork) -> User:
    user = User(email=f"admin-{uuid.uuid4()}@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    uow.users.add(user)
    return user


def _assembly(uow: FakeUnitOfWork) -> Assembly:
    assembly = Assembly(title="Test Assembly", question="?", status=AssemblyStatus.ACTIVE)
    uow.assemblies.add(assembly)
    return assembly


def _viewer(uow: FakeUnitOfWork, assembly: Assembly) -> User:
    """A user who can view the assembly but not manage it."""
    user = User(email=f"viewer-{uuid.uuid4()}@example.com", global_role=GlobalRole.USER, password_hash="hash")
    user.assembly_roles.append(
        UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.CONFIRMATION_CALLER)
    )
    uow.users.add(user)
    return user


def _page_id(uow: FakeUnitOfWork, assembly: Assembly) -> uuid.UUID:
    """The id of the assembly's single registration page."""
    page = page_for_assembly(uow, assembly.id)
    assert page is not None
    return page.id


def _create_published_page(uow: FakeUnitOfWork, user: User, assembly: Assembly) -> RegistrationPage:
    service.create_registration_page(uow, user.id, assembly.id, name="Registration page")
    service.set_auto_generate_form(uow, user.id, _page_id(uow, assembly), False)
    service.update_registration_page_html(uow, user.id, _page_id(uow, assembly), READY_HTML)
    service.update_registration_page(uow, user.id, _page_id(uow, assembly), url_slug="a-page")
    return service.publish_registration_page(uow, user.id, _page_id(uow, assembly))


class TestRegistrationPageNotReadyExport:
    def test_exception_carries_problem_list(self):
        exc = RegistrationPageNotReady(["a problem", "another"])
        assert exc.problems == ["a problem", "another"]


class TestCreateRegistrationPage:
    def test_create_makes_page_and_html_source(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        assert page.assembly_id == assembly.id
        assert page.source_type is RegistrationPageSource.HTML
        assert page_for_assembly(uow, assembly.id) is not None
        assert uow.registration_page_html_sources.get_by_page_id(page.id) is not None

    def test_create_starts_on_the_standard_thank_you_page(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        assert page.thank_you_use_default is True
        assert page.thank_you_html == ""

    def test_create_generates_the_form_from_the_questions(self, uow):
        """A new page has a form from the moment it exists, and it follows the questions."""
        admin, assembly = _admin(uow), _assembly(uow)
        field = RespondentFieldDefinition(
            assembly_id=assembly.id, field_key="first_name", label="First name", sort_order=10
        )
        uow.respondent_field_definitions.add(field)

        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        source = uow.registration_page_html_sources.get_by_page_id(page.id)
        assert source.auto_generate_form is True
        assert source.form_html == generate_starter_form_html_govuk([field])

    def test_create_with_slugs_generates_the_form_from_the_questions(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        page = service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Registration page")

        source = uow.registration_page_html_sources.get_by_page_id(page.id)
        assert source.auto_generate_form is True
        assert "{{ form_action }}" in source.form_html

    def test_create_seeds_the_intro_with_the_assembly_title_and_question(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        source = uow.registration_page_html_sources.get_by_page_id(page.id)
        assert source is not None
        assert source.intro_html == generate_initial_intro_html(assembly.title, assembly.question)

    def test_create_appends_create_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        assert len(page.activity) == 1
        entry = page.activity[0]
        assert entry.action is RegistrationPageAction.CREATE
        assert entry.author_id == admin.id
        assert entry.text

    def test_create_raises_if_already_exists(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(ValueError, match="already has a registration page"):
            service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

    def test_create_requires_manage_permission(self, uow):
        assembly = _assembly(uow)
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.create_registration_page(uow, viewer.id, assembly.id, name="Registration page")

    def test_create_raises_assembly_not_found(self, uow):
        admin = _admin(uow)

        with pytest.raises(AssemblyNotFoundError):
            service.create_registration_page(uow, admin.id, uuid.uuid4(), name="Registration page")

    def test_create_raises_user_not_found(self, uow):
        assembly = _assembly(uow)

        with pytest.raises(UserNotFoundError):
            service.create_registration_page(uow, uuid.uuid4(), assembly.id, name="Registration page")


class TestGetRegistrationPage:
    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.get_registration_page(uow, admin.id, uuid.uuid4())

    def test_returns_page_when_created(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        created = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.get_registration_page(uow, admin.id, _page_id(uow, assembly))
        assert page is not None
        assert page.id == created.id

    def test_viewer_can_read(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        assert service.get_registration_page(uow, viewer.id, _page_id(uow, assembly)) is not None

    def test_stranger_cannot_read(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        stranger = User(email="s@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(stranger)

        with pytest.raises(RegistrationPageNotFoundError):
            service.get_registration_page(uow, stranger.id, _page_id(uow, assembly))


class TestGetRegistrationPageBySlug:
    def test_returns_the_assembly_page_with_that_slug(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        assembly.allow_multiple_registration_pages = True
        service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="English")
        spanish = service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Spanish", language="es")

        page = service.get_registration_page_by_slug(uow, admin.id, assembly.id, spanish.url_slug)
        assert page.id == spanish.id

    def test_raises_for_an_unknown_slug(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.get_registration_page_by_slug(uow, admin.id, assembly.id, "nope")

    def test_raises_when_the_slug_belongs_to_another_assembly(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        other = _assembly(uow)
        foreign = service.create_registration_page_with_slugs(uow, admin.id, other.id, name="English")

        with pytest.raises(RegistrationPageNotFoundError):
            service.get_registration_page_by_slug(uow, admin.id, assembly.id, foreign.url_slug)

    def test_stranger_cannot_read(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="English")
        stranger = User(email="s2@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(stranger)

        with pytest.raises(RegistrationPageNotFoundError):
            service.get_registration_page_by_slug(uow, stranger.id, assembly.id, page.url_slug)


class TestGetRegistrationPageWithSource:
    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.get_registration_page_with_source(uow, admin.id, uuid.uuid4())

    def test_returns_page_and_source(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)

        result = service.get_registration_page_with_source(uow, admin.id, _page_id(uow, assembly))
        assert result is not None
        page, source = result
        assert page.assembly_id == assembly.id
        assert source.readiness_problems() == []


class TestUpdateRegistrationPage:
    def test_update_slugs_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_registration_page(
            uow, admin.id, _page_id(uow, assembly), url_slug="my-page", short_url_slug="mp"
        )
        assert page.url_slug == "my-page"
        assert page.short_url_slug == "mp"

    def test_update_slug_rejects_duplicate_url_slug(self, uow):
        admin = _admin(uow)
        assembly_a, assembly_b = _assembly(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly_a.id, name="Registration page")
        service.create_registration_page(uow, admin.id, assembly_b.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly_a), url_slug="taken")

        with pytest.raises(SlugError, match="already in use") as exc:
            service.update_registration_page(uow, admin.id, _page_id(uow, assembly_b), url_slug="taken")
        assert exc.value.field == "url_slug"
        assert exc.value.reason == "taken"

    def test_update_slug_rejects_duplicate_short_url_slug(self, uow):
        admin = _admin(uow)
        assembly_a, assembly_b = _assembly(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly_a.id, name="Registration page")
        service.create_registration_page(uow, admin.id, assembly_b.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly_a), short_url_slug="tk")

        with pytest.raises(SlugError, match="already in use") as exc:
            service.update_registration_page(uow, admin.id, _page_id(uow, assembly_b), short_url_slug="tk")
        assert exc.value.field == "short_url_slug"
        assert exc.value.reason == "taken"

    def test_update_slug_raises_slug_error_on_reserved_value(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(SlugError) as exc:
            service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="admin")
        assert exc.value.field == "url_slug"
        assert exc.value.reason == "reserved"

    def test_update_slug_raises_slug_error_on_malformed_value(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(SlugError) as exc:
            service.update_registration_page(uow, admin.id, _page_id(uow, assembly), short_url_slug="Bad Slug")
        assert exc.value.field == "short_url_slug"
        assert exc.value.reason == "malformed"

    def test_update_slug_allows_same_page_keeping_its_own_slug(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="keep-me")

        page = service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="keep-me")
        assert page.url_slug == "keep-me"

    def test_update_slug_rejected_while_published(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)

        with pytest.raises(ValueError, match="published or closed"):
            service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="new-slug")

    def test_update_slug_allowed_after_unpublish_back_to_test(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        service.unpublish_registration_page(uow, admin.id, _page_id(uow, assembly))

        page = service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="new-slug")
        assert page.url_slug == "new-slug"

    def test_update_slug_appends_edit_with_description(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="my-page")
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert len(edits) == 1
        assert "url_slug" in edits[0].text
        assert "my-page" in edits[0].text
        assert edits[0].author_id == admin.id

    def test_update_slug_no_op_no_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug=None)
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert edits == []

    def test_update_slug_both_changed_one_combined_entry(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_registration_page(
            uow, admin.id, _page_id(uow, assembly), url_slug="my-page", short_url_slug="mp"
        )
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert len(edits) == 1
        assert "url_slug" in edits[0].text
        assert "short_url_slug" in edits[0].text

    def test_update_slug_cleared_logs_old_value(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="my-page")

        page = service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="")
        last_edit = [a for a in page.activity if a.action is RegistrationPageAction.EDIT][-1]
        assert "Cleared url_slug" in last_edit.text
        assert "'my-page'" in last_edit.text

    def test_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.update_registration_page(uow, viewer.id, _page_id(uow, assembly), url_slug="my-page")

    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.update_registration_page(uow, admin.id, uuid.uuid4(), url_slug="my-page")


class TestUpdateThankYouHtml:
    def test_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_thank_you_html(uow, admin.id, _page_id(uow, assembly), "<p>thanks</p>")
        assert page.thank_you_html == "<p>thanks</p>"
        assert page.thank_you_use_default is False

    def test_saves_the_flag_and_keeps_the_html_on_the_standard_page(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        page_id = _page_id(uow, assembly)
        service.update_thank_you_html(uow, admin.id, page_id, "<p>mine</p>")

        page = service.update_thank_you_html(uow, admin.id, page_id, "<p>mine</p>", use_default=True)

        assert page.thank_you_use_default is True
        assert page.thank_you_html == "<p>mine</p>"
        assert page.activity[-1].text == "Switched to the standard thank-you page"

    def test_records_switching_to_its_own_page(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_thank_you_html(uow, admin.id, _page_id(uow, assembly), "<p>mine</p>")

        texts = [a.text for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert texts == ["Updated thank-you HTML", "Switched to its own thank-you page"]

    def test_refuses_broken_own_html(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(ValueError, match=r"\{\{ name \}\}"):
            service.update_thank_you_html(uow, admin.id, _page_id(uow, assembly), "<p>{{ name }}</p>")
        assert page_for_assembly(uow, assembly.id).thank_you_html == ""

    def test_broken_html_can_be_kept_while_the_standard_page_is_used(self, uow):
        """An author can always get back to a working thank-you page."""
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_thank_you_html(
            uow, admin.id, _page_id(uow, assembly), "<p>{{ name }}</p>", use_default=True
        )

        assert page.thank_you_html == "<p>{{ name }}</p>"

    def test_rejects_oversized_html(self, uow, temp_env_vars):
        temp_env_vars(REGISTRATION_THANK_YOU_HTML_MAX_BYTES="1024")
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(ValueError, match="at most 1024 bytes"):
            service.update_thank_you_html(uow, admin.id, _page_id(uow, assembly), "<p>" + "x" * 1100 + "</p>")

    def test_appends_edit_when_changed(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_thank_you_html(
            uow, admin.id, _page_id(uow, assembly), "<p>different</p>", use_default=True
        )
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert len(edits) == 1
        assert "thank-you HTML" in edits[0].text

    def test_no_op_no_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.update_thank_you_html(uow, admin.id, _page_id(uow, assembly), "", use_default=True)
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert edits == []

    def test_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.update_thank_you_html(uow, viewer.id, _page_id(uow, assembly), "<p>thanks</p>")

    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.update_thank_you_html(uow, admin.id, uuid.uuid4(), "<p>thanks</p>")


class TestUpdateRegistrationPageHtml:
    def test_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        source = service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)
        assert source.form_html == READY_HTML

    def test_rejects_oversized_html(self, uow, temp_env_vars):
        temp_env_vars(REGISTRATION_FORM_HTML_MAX_BYTES="1024")
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        with pytest.raises(ValueError, match="at most 1024 bytes"):
            service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML + "x" * 1100)

    def test_appends_edit_when_changed(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)
        page = page_for_assembly(uow, assembly.id)
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert edits[-1].text == "Updated form HTML"

    def test_no_op_no_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)

        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)
        page = page_for_assembly(uow, assembly.id)
        edits = [a for a in page.activity if a.text == "Updated form HTML"]
        assert len(edits) == 1

    def test_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        with pytest.raises(InsufficientPermissions):
            service.update_registration_page_html(uow, viewer.id, _page_id(uow, assembly), READY_HTML)

    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.update_registration_page_html(uow, admin.id, uuid.uuid4(), READY_HTML)


class TestPublishAndUnpublish:
    def test_publish_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = _create_published_page(uow, admin, assembly)
        assert page.status is RegistrationPageStatus.PUBLISHED
        last = page.activity[-1]
        assert last.action is RegistrationPageAction.PUBLISH
        assert last.author_id == admin.id

    def test_publish_accepts_optional_text(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="a-page")

        page = service.publish_registration_page(uow, admin.id, _page_id(uow, assembly), text="going live")
        assert page.activity[-1].text == "going live"

    def test_publish_raises_not_ready_with_problems(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(RegistrationPageNotReady) as exc_info:
            service.publish_registration_page(uow, admin.id, _page_id(uow, assembly))
        assert exc_info.value.problems == ["The registration page needs a URL slug before it can be published"]

    def test_unpublish_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)

        page = service.unpublish_registration_page(uow, admin.id, _page_id(uow, assembly))
        assert page.status is RegistrationPageStatus.TEST
        assert page.activity[-1].action is RegistrationPageAction.UNPUBLISH

    def test_publish_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.publish_registration_page(uow, viewer.id, _page_id(uow, assembly))

    def test_publish_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.publish_registration_page(uow, admin.id, uuid.uuid4())

    def test_unpublish_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.unpublish_registration_page(uow, admin.id, uuid.uuid4())


class TestCloseAndReopen:
    def test_close_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)

        page = service.close_registration_page(uow, admin.id, _page_id(uow, assembly), text="sortition done")
        assert page.status is RegistrationPageStatus.CLOSED
        last = page.activity[-1]
        assert last.action is RegistrationPageAction.CLOSE
        assert last.text == "sortition done"
        assert last.author_id == admin.id

    def test_close_raises_from_test(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(ValueError, match="TEST"):
            service.close_registration_page(uow, admin.id, _page_id(uow, assembly))

    def test_close_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.close_registration_page(uow, viewer.id, _page_id(uow, assembly))

    def test_close_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.close_registration_page(uow, admin.id, uuid.uuid4())

    def test_reopen_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        service.close_registration_page(uow, admin.id, _page_id(uow, assembly))

        page = service.reopen_registration_page(uow, admin.id, _page_id(uow, assembly), text="resuming")
        assert page.status is RegistrationPageStatus.PUBLISHED
        last = page.activity[-1]
        assert last.action is RegistrationPageAction.REOPEN
        assert last.text == "resuming"

    def test_reopen_runs_readiness(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        service.close_registration_page(uow, admin.id, _page_id(uow, assembly))
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), "")

        with pytest.raises(RegistrationPageNotReady):
            service.reopen_registration_page(uow, admin.id, _page_id(uow, assembly))

    def test_reopen_raises_from_published(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)

        with pytest.raises(ValueError, match="PUBLISHED"):
            service.reopen_registration_page(uow, admin.id, _page_id(uow, assembly))

    def test_reopen_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        service.close_registration_page(uow, admin.id, _page_id(uow, assembly))
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.reopen_registration_page(uow, viewer.id, _page_id(uow, assembly))

    def test_reopen_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.reopen_registration_page(uow, admin.id, uuid.uuid4())


class TestArchivedProjectKeepsItsPagesShut:
    """While a project is archived, none of its pages is put live; unarchiving lifts the refusal."""

    def _ready_test_page(self, uow, admin, assembly) -> uuid.UUID:
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(uow, admin.id, _page_id(uow, assembly), READY_HTML)
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="a-page")
        return _page_id(uow, assembly)

    def test_publish_is_refused(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._ready_test_page(uow, admin, assembly)
        assembly.archive()

        with pytest.raises(ProjectArchived) as exc_info:
            service.publish_registration_page(uow, admin.id, page_id)

        assert uow.registration_pages.get(page_id).status is RegistrationPageStatus.TEST
        assert exc_info.value.permission is ProjectPermission.PUBLISH_REGISTRATION

    def test_reopen_is_refused(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        service.close_registration_page(uow, admin.id, _page_id(uow, assembly))
        assembly.archive()

        with pytest.raises(ProjectArchived):
            service.reopen_registration_page(uow, admin.id, _page_id(uow, assembly))

        assert uow.registration_pages.get(_page_id(uow, assembly)).status is RegistrationPageStatus.CLOSED

    def test_unpublish_is_refused(self, uow):
        """Back in test mode a page would take test submissions, which an archived project does not."""
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        assembly.archive()

        with pytest.raises(ProjectArchived):
            service.unpublish_registration_page(uow, admin.id, _page_id(uow, assembly))

        assert uow.registration_pages.get(_page_id(uow, assembly)).status is RegistrationPageStatus.PUBLISHED

    def test_close_is_still_allowed(self, uow):
        """A page that is somehow live on an archived project can be shut without unarchiving."""
        admin, assembly = _admin(uow), _assembly(uow)
        _create_published_page(uow, admin, assembly)
        assembly.archive()

        service.close_registration_page(uow, admin.id, _page_id(uow, assembly))

        assert uow.registration_pages.get(_page_id(uow, assembly)).status is RegistrationPageStatus.CLOSED

    def test_a_non_manager_still_hears_about_permissions_first(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._ready_test_page(uow, admin, assembly)
        viewer = _viewer(uow, assembly)
        assembly.archive()

        with pytest.raises(InsufficientPermissions):
            service.publish_registration_page(uow, viewer.id, page_id)

    def test_unarchiving_lets_the_page_be_published(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._ready_test_page(uow, admin, assembly)
        assembly.archive()
        assembly.reactivate()

        page = service.publish_registration_page(uow, admin.id, page_id)

        assert page.status is RegistrationPageStatus.PUBLISHED


class TestPublicLookup:
    def test_find_by_url_slug_hit(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="public-page")

        page = service.find_registration_page_by_url_slug(uow, "public-page")
        assert page is not None
        assert page.assembly_id == assembly.id

    def test_find_by_url_slug_miss(self, uow):
        assert service.find_registration_page_by_url_slug(uow, "nope") is None

    def test_find_by_url_slug_empty_input(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        assert service.find_registration_page_by_url_slug(uow, "") is None

    def test_find_by_short_url_slug_hit(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), short_url_slug="pp")

        page = service.find_registration_page_by_short_url_slug(uow, "pp")
        assert page is not None
        assert page.assembly_id == assembly.id

    def test_find_by_short_url_slug_miss(self, uow):
        assert service.find_registration_page_by_short_url_slug(uow, "no") is None

    def test_find_by_short_url_slug_empty_input(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        assert service.find_registration_page_by_short_url_slug(uow, "") is None


class TestResolveVisibility:
    def test_none_page_is_not_found(self):
        result = service.resolve_visibility(None)
        assert result.state is service.RegistrationPageVisibilityState.NOT_FOUND
        assert result.is_visible is False
        assert result.is_test is False
        assert result.page is None

    def test_published_is_live(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page", status=RegistrationPageStatus.PUBLISHED)
        result = service.resolve_visibility(page)
        assert result.state is service.RegistrationPageVisibilityState.LIVE
        assert result.is_visible is True
        assert result.is_test is False

    def test_test_status_is_test_state(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page", status=RegistrationPageStatus.TEST)
        result = service.resolve_visibility(page)
        assert result.state is service.RegistrationPageVisibilityState.TEST
        assert result.is_visible is True
        assert result.is_test is True

    def test_empty_url_slug_is_not_found(self):
        # A freshly created page is TEST with no slug; it must not be visible.
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="", status=RegistrationPageStatus.TEST)
        result = service.resolve_visibility(page)
        assert result.state is service.RegistrationPageVisibilityState.NOT_FOUND
        assert result.is_visible is False

    def test_empty_url_slug_is_not_found_even_when_published(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="", status=RegistrationPageStatus.PUBLISHED)
        result = service.resolve_visibility(page)
        assert result.state is service.RegistrationPageVisibilityState.NOT_FOUND
        assert result.is_visible is False

    def test_closed_is_closed(self):
        page = RegistrationPage(
            assembly_id=uuid.uuid4(),
            url_slug="a-page",
            status=RegistrationPageStatus.CLOSED,
        )
        result = service.resolve_visibility(page)
        assert result.state is service.RegistrationPageVisibilityState.CLOSED
        assert result.is_visible is False
        assert result.is_test is False


class TestRenderRegistrationForm:
    def test_renders_with_assembly_and_form_context(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(
            uow,
            admin.id,
            _page_id(uow, assembly),
            '<form action="{{ form_action }}">{{ csrf_form_element }}'
            "<h1>{{ assembly_title }}</h1>"
            '<input name="name" value="{{ value(\'name\') }}"></form>',
        )
        page = page_for_assembly(uow, assembly.id)

        rendered = service.render_registration_form(
            uow,
            page,
            csrf_form_element="<csrf>",
            form_action="/r/submit",
            values={"name": "Ada"},
        )

        assert "<csrf>" in rendered
        assert 'action="/r/submit"' in rendered
        assert "Test Assembly" in rendered  # assembly_title from the loaded assembly
        assert 'value="Ada"' in rendered  # submitted values passed through

    def test_does_not_expose_csp_nonce(self, uow):
        # The render context omits csp_nonce, so author HTML referencing it
        # raises (StrictUndefined) rather than receiving the request nonce -
        # the security boundary that stops author HTML whitelisting inline JS.
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, _page_id(uow, assembly), False)
        service.update_registration_page_html(
            uow,
            admin.id,
            _page_id(uow, assembly),
            '<form action="{{ form_action }}">{{ csrf_form_element }}<script nonce="{{ csp_nonce }}">x</script></form>',
        )
        page = page_for_assembly(uow, assembly.id)

        with pytest.raises(UndefinedError):
            service.render_registration_form(uow, page, csrf_form_element="<csrf>", form_action="/r/submit")


class TestFillEmptyThankYouHtml:
    def test_fills_the_starter_and_shows_it(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page = service.fill_empty_thank_you_html(uow, admin.id, _page_id(uow, assembly))

        assert page.thank_you_html == STARTER_THANK_YOU_HTML
        assert page.thank_you_use_default is False

    def test_refuses_a_page_that_has_html(self, uow):
        """The button only shows while the HTML is blank, so HTML here means a stale request."""
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        page_id = _page_id(uow, assembly)
        service.update_thank_you_html(uow, admin.id, page_id, "<p>mine</p>", use_default=True)

        with pytest.raises(ValueError, match="already has HTML"):
            service.fill_empty_thank_you_html(uow, admin.id, page_id)
        page = page_for_assembly(uow, assembly.id)
        assert page.thank_you_html == "<p>mine</p>"
        assert page.thank_you_use_default is True

    def test_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(InsufficientPermissions):
            service.fill_empty_thank_you_html(uow, _viewer(uow, assembly).id, _page_id(uow, assembly))


class TestRenderThankYouHtml:
    def test_fills_the_variables_from_the_assembly(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_thank_you_html(
            uow, admin.id, _page_id(uow, assembly), '<p>{{ assembly_title }}</p><a href="{{ restart_url }}">x</a>'
        )
        page = page_for_assembly(uow, assembly.id)

        rendered = service.render_thank_you_html(uow, page, restart_url="https://example.com/register/x")

        assert '<p class="govuk-body">Test Assembly</p>' in rendered
        assert 'href="https://example.com/register/x"' in rendered

    def test_follows_the_intro_style(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        page_id = _page_id(uow, assembly)
        service.update_registration_page_intro_html(uow, admin.id, page_id, "", content_style=ContentStyle.PLAIN)
        service.update_thank_you_html(uow, admin.id, page_id, "<p>thanks</p>")

        assert service.render_thank_you_html(uow, page_for_assembly(uow, assembly.id), restart_url="") == (
            "<p>thanks</p>"
        )

    def test_is_empty_on_the_standard_page(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        assert service.render_thank_you_html(uow, page_for_assembly(uow, assembly.id), restart_url="") == ""

    def _kept_behind_the_standard_page(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        page_id = _page_id(uow, assembly)
        service.update_registration_page_intro_html(uow, admin.id, page_id, "", content_style=ContentStyle.PLAIN)
        service.update_thank_you_html(uow, admin.id, page_id, "<p>thanks</p>", use_default=True)
        return assembly, page_for_assembly(uow, assembly.id)

    def test_someone_who_can_view_the_assembly_can_see_the_own_html_behind_the_standard_page(self, uow):
        assembly, page = self._kept_behind_the_standard_page(uow)
        viewer = _viewer(uow, assembly)

        rendered = service.render_thank_you_html(uow, page, restart_url="", use_default=False, viewer_id=viewer.id)

        assert rendered == "<p>thanks</p>"

    def test_without_a_viewer_the_choice_stands(self, uow):
        """Own HTML behind the standard page may be a draft, so the public never sees it."""
        _assembly, page = self._kept_behind_the_standard_page(uow)

        assert service.render_thank_you_html(uow, page, restart_url="", use_default=False) == ""

    def test_someone_who_cannot_view_the_assembly_gets_the_choice(self, uow):
        _assembly, page = self._kept_behind_the_standard_page(uow)
        outsider = User(email="outsider@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(outsider)

        rendered = service.render_thank_you_html(uow, page, restart_url="", use_default=False, viewer_id=outsider.id)

        assert rendered == ""

    def test_a_viewer_can_ask_for_the_standard_page_while_own_html_is_chosen(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_thank_you_html(uow, admin.id, _page_id(uow, assembly), "<p>thanks</p>")
        page = page_for_assembly(uow, assembly.id)

        assert service.render_thank_you_html(uow, page, restart_url="", use_default=True, viewer_id=admin.id) == ""

    def test_a_broken_page_raises_for_the_caller_to_handle(self, uow):
        """Saved before the check existed, or set by other means."""
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        page = uow.registration_pages.get(_page_id(uow, assembly))
        page.thank_you_html = "{{ name }}"
        page.thank_you_use_default = False

        with pytest.raises(UndefinedError):
            service.render_thank_you_html(uow, page, restart_url="")


def _add_field(uow: FakeUnitOfWork, assembly_id: uuid.UUID, field_key: str, sort_order: int = 0) -> None:
    uow.respondent_field_definitions.add(
        RespondentFieldDefinition(
            assembly_id=assembly_id,
            field_key=field_key,
            label=field_key.replace("_", " ").title(),
            sort_order=sort_order,
            field_type=FieldType.TEXT,
        )
    )


class TestGenerateStarterFormHtml:
    def test_happy_path_includes_field_names(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name", sort_order=0)
        _add_field(uow, assembly.id, "last_name", sort_order=10)

        html = service.generate_starter_form_html(uow, admin.id, assembly.id)

        assert 'name="first_name"' in html
        assert 'name="last_name"' in html
        assert "{{ csrf_form_element }}" in html
        assert "{{ form_action }}" in html

    def test_includes_the_headings_and_text_in_place(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name", sort_order=10)
        _add_field(uow, assembly.id, "consent", sort_order=30)
        uow.registration_content_blocks.add(
            RegistrationContentBlock(assembly_id=assembly.id, sort_order=20, heading="The small print")
        )

        html = service.generate_starter_form_html(uow, admin.id, assembly.id)

        assert html.find('name="first_name"') < html.find("<h2>The small print</h2>") < html.find('name="consent"')

    def test_requires_manage_permission(self, uow):
        _admin(uow)
        assembly = _assembly(uow)
        _add_field(uow, assembly.id, "first_name")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.generate_starter_form_html(uow, viewer.id, assembly.id)

    def test_assembly_not_found(self, uow):
        admin = _admin(uow)

        with pytest.raises(AssemblyNotFoundError):
            service.generate_starter_form_html(uow, admin.id, uuid.uuid4())

    def test_user_not_found(self, uow):
        assembly = _assembly(uow)

        with pytest.raises(UserNotFoundError):
            service.generate_starter_form_html(uow, uuid.uuid4(), assembly.id)

    def test_empty_schema_returns_minimal_form(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        html = service.generate_starter_form_html(uow, admin.id, assembly.id)

        assert "{{ csrf_form_element }}" in html
        assert "{{ form_action }}" in html
        assert '<button type="submit">Register</button>' in html

    def test_only_returns_fields_for_target_assembly(self, uow):
        admin = _admin(uow)
        assembly_a, assembly_b = _assembly(uow), _assembly(uow)
        _add_field(uow, assembly_a.id, "alpha")
        _add_field(uow, assembly_b.id, "beta")

        html = service.generate_starter_form_html(uow, admin.id, assembly_a.id)

        assert 'name="alpha"' in html
        assert 'name="beta"' not in html

    def test_does_not_commit(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name")

        service.generate_starter_form_html(uow, admin.id, assembly.id)

        assert uow.committed is False


class TestUpdateRegistrationPageIntroHtml:
    def test_happy_path(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        form_before = uow.registration_page_html_sources.get_by_page_id(_page_id(uow, assembly)).form_html

        source = service.update_registration_page_intro_html(uow, admin.id, _page_id(uow, assembly), "<h1>Hi</h1>")
        assert source.intro_html == "<h1>Hi</h1>"
        assert source.form_html == form_before

    def test_rejects_oversized_html(self, uow, temp_env_vars):
        """The intro has its own limit, and the error names the intro."""
        temp_env_vars(REGISTRATION_INTRO_HTML_MAX_BYTES="1024")
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(ValueError, match="intro HTML must be at most 1024 bytes"):
            service.update_registration_page_intro_html(uow, admin.id, _page_id(uow, assembly), "x" * 1100)

    def test_appends_edit_when_changed(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        service.update_registration_page_intro_html(uow, admin.id, _page_id(uow, assembly), "<h1>Hi</h1>")
        page = page_for_assembly(uow, assembly.id)
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert len(edits) == 1
        assert "intro HTML" in edits[0].text

    def test_no_op_no_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page_intro_html(uow, admin.id, _page_id(uow, assembly), "<h1>Hi</h1>")

        service.update_registration_page_intro_html(uow, admin.id, _page_id(uow, assembly), "<h1>Hi</h1>")
        page = page_for_assembly(uow, assembly.id)
        edits = [a for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert len(edits) == 1

    def test_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.update_registration_page_intro_html(uow, viewer.id, _page_id(uow, assembly), "<h1>Hi</h1>")

    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.update_registration_page_intro_html(uow, admin.id, uuid.uuid4(), "<h1>Hi</h1>")


class TestUpdateRegistrationPageContentStyle:
    def test_new_pages_start_with_the_govuk_style(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        source = service.update_registration_page_intro_html(uow, admin.id, _page_id(uow, assembly), "")
        assert source.content_style == ContentStyle.GOVUK

    def test_sets_the_style_with_the_intro(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        source = service.update_registration_page_intro_html(
            uow, admin.id, _page_id(uow, assembly), "<h1>Hi</h1>", content_style=ContentStyle.PLAIN
        )
        assert source.content_style == ContentStyle.PLAIN
        assert source.intro_html == "<h1>Hi</h1>"

    def test_leaves_the_style_alone_when_none_is_given(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        page_id = _page_id(uow, assembly)
        service.update_registration_page_intro_html(uow, admin.id, page_id, "", content_style=ContentStyle.PLAIN)

        source = service.update_registration_page_intro_html(uow, admin.id, page_id, "<h1>Hi</h1>")
        assert source.content_style == ContentStyle.PLAIN

    def test_records_a_style_change_in_the_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page_id = _page_id(uow, assembly)
        source = uow.registration_page_html_sources.get_by_page_id(page_id)
        assert source is not None
        # The saved intro, so only the style can count as a change.
        service.update_registration_page_intro_html(
            uow, admin.id, page_id, source.intro_html, content_style=ContentStyle.PLAIN
        )
        page = page_for_assembly(uow, assembly.id)
        edits = [a.text for a in page.activity if a.action is RegistrationPageAction.EDIT]
        assert edits == ["Changed the intro style to plain"]

    def test_unchanged_style_records_nothing(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        page_id = _page_id(uow, assembly)
        source = uow.registration_page_html_sources.get_by_page_id(page_id)
        assert source is not None
        # The saved intro, so only the style can count as a change.
        service.update_registration_page_intro_html(
            uow, admin.id, page_id, source.intro_html, content_style=ContentStyle.GOVUK
        )
        page = page_for_assembly(uow, assembly.id)
        assert [a for a in page.activity if a.action is RegistrationPageAction.EDIT] == []


class TestGenerateStarterFormHtmlVariants:
    def test_happy_path_includes_field_names_in_both_variants(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name", sort_order=0)

        variants = service.generate_starter_form_html_variants(uow, admin.id, assembly.id)

        assert 'name="first_name"' in variants.plain
        assert 'name="first_name"' in variants.govuk

    def test_both_variants_include_the_headings(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name")
        uow.registration_content_blocks.add(
            RegistrationContentBlock(assembly_id=assembly.id, sort_order=5, heading="Your name")
        )

        variants = service.generate_starter_form_html_variants(uow, admin.id, assembly.id)

        assert "<h2>Your name</h2>" in variants.plain
        assert '<h2 class="govuk-heading-l">Your name</h2>' in variants.govuk

    def test_govuk_variant_uses_govuk_classes_plain_does_not(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name")

        variants = service.generate_starter_form_html_variants(uow, admin.id, assembly.id)

        assert 'class="govuk-input"' in variants.govuk
        assert 'class="govuk-input"' not in variants.plain

    def test_forms_do_not_carry_the_assembly_copy(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name")

        variants = service.generate_starter_form_html_variants(uow, admin.id, assembly.id)

        assert "{{ assembly_title }}" not in variants.plain
        assert "{{ assembly_title }}" not in variants.govuk

    def test_requires_manage_permission(self, uow):
        _admin(uow)
        assembly = _assembly(uow)
        _add_field(uow, assembly.id, "first_name")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.generate_starter_form_html_variants(uow, viewer.id, assembly.id)

    def test_assembly_not_found(self, uow):
        admin = _admin(uow)

        with pytest.raises(AssemblyNotFoundError):
            service.generate_starter_form_html_variants(uow, admin.id, uuid.uuid4())

    def test_user_not_found(self, uow):
        assembly = _assembly(uow)

        with pytest.raises(UserNotFoundError):
            service.generate_starter_form_html_variants(uow, uuid.uuid4(), assembly.id)

    def test_does_not_commit(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        _add_field(uow, assembly.id, "first_name")

        service.generate_starter_form_html_variants(uow, admin.id, assembly.id)

        assert uow.committed is False


class TestSlugify:
    def test_simple_text(self):
        assert service._slugify("Hello World") == "hello-world"

    def test_removes_apostrophes(self):
        assert service._slugify("Citizens' Assembly") == "citizens-assembly"

    def test_removes_special_chars(self):
        assert service._slugify("Dublin 2026!") == "dublin-2026"

    def test_collapses_multiple_hyphens(self):
        assert service._slugify("One -- Two --- Three") == "one-two-three"

    def test_strips_leading_trailing_hyphens(self):
        assert service._slugify("---leading-trailing---") == "leading-trailing"

    def test_handles_underscores(self):
        assert service._slugify("with_underscores") == "with-underscores"

    def test_empty_string(self):
        assert service._slugify("") == ""

    def test_only_special_chars(self):
        assert service._slugify("!@#$%") == ""


class TestGenerateUrlSlugFromName:
    def test_simple_name(self):
        assert service.generate_url_slug_from_name("Test Assembly") == "test-assembly"

    def test_truncates_to_max_length(self):
        slug = service.generate_url_slug_from_name("Dublin Citizens Assembly on Housing 2026", max_length=25)
        assert len(slug) <= 25
        assert slug == "dublin-citizens-assembly"

    def test_truncates_long_first_word(self):
        slug = service.generate_url_slug_from_name("supercalifragilisticexpialidocious", max_length=25)
        assert len(slug) == 25
        assert slug == "supercalifragilisticexpial"[:25]

    def test_empty_name(self):
        assert service.generate_url_slug_from_name("") == ""

    def test_special_chars_only_returns_empty(self):
        assert service.generate_url_slug_from_name("!@#$%") == ""

    def test_keeps_full_words_within_limit(self):
        # "dublin-citizens" = 15 chars, adding "-assembly" = 24 chars (OK)
        slug = service.generate_url_slug_from_name("Dublin Citizens Assembly on Housing", max_length=25)
        assert slug == "dublin-citizens-assembly"


class TestGenerateShortUrlSlug:
    def test_returns_6_digit_string(self):
        slug = service.generate_short_url_slug()
        assert len(slug) == 6
        assert slug.isdigit()

    def test_returns_different_values(self):
        slugs = {service.generate_short_url_slug() for _ in range(10)}
        assert len(slugs) > 1  # Very unlikely to get all the same


class TestGenerateUniqueUrlSlug:
    def test_returns_base_slug_when_available(self, uow):
        slug = service.generate_unique_url_slug(uow, "my-assembly")
        assert slug == "my-assembly"

    def test_appends_suffix_on_collision(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug="taken-slug")

        slug = service.generate_unique_url_slug(uow, "taken-slug")
        assert slug == "taken-slug-2"

    def test_increments_suffix_on_multiple_collisions(self, uow):
        admin = _admin(uow)
        # Create multiple assemblies with sequential slugs
        for i in range(1, 4):
            assembly = _assembly(uow)
            service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
            slug = "popular-name" if i == 1 else f"popular-name-{i}"
            service.update_registration_page(uow, admin.id, _page_id(uow, assembly), url_slug=slug)

        slug = service.generate_unique_url_slug(uow, "popular-name")
        assert slug == "popular-name-4"

    def test_generates_random_fallback_when_empty(self, uow):
        slug = service.generate_unique_url_slug(uow, "")
        assert slug.startswith("assembly-")
        assert len(slug) > 10  # assembly- + 6 digits


class TestGenerateUniqueShortUrlSlug:
    def test_returns_unique_6_digit_slug(self, uow):
        slug = service.generate_unique_short_url_slug(uow)
        assert len(slug) == 6
        assert slug.isdigit()

    def test_retries_on_collision(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, _page_id(uow, assembly), short_url_slug="123456")

        # Should still be able to generate a unique one
        slug = service.generate_unique_short_url_slug(uow)
        assert slug != "123456"
        assert len(slug) == 6


class TestCreateRegistrationPageWithSlugs:
    def test_creates_page_with_auto_generated_slugs(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Dublin Citizens Assembly", question="?", status=AssemblyStatus.ACTIVE)
        uow.assemblies.add(assembly)

        page = service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Registration page")

        assert page.url_slug != ""
        assert page.short_url_slug != ""
        assert len(page.short_url_slug) == 6
        assert page.url_slug == "dublin-citizens-assembly"

    def test_seeds_the_intro_with_the_assembly_title_and_question(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Dublin Citizens Assembly", question="What next?", status=AssemblyStatus.ACTIVE)
        uow.assemblies.add(assembly)

        page = service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Registration page")

        source = uow.registration_page_html_sources.get_by_page_id(page.id)
        assert source is not None
        assert "<h1>Dublin Citizens Assembly</h1>" in source.intro_html
        assert "<p>What next?</p>" in source.intro_html

    def test_generates_unique_slug_on_collision(self, uow):
        admin = _admin(uow)

        # Create first assembly with same-ish name
        assembly1 = Assembly(title="Test Assembly", question="?", status=AssemblyStatus.ACTIVE)
        uow.assemblies.add(assembly1)
        page1 = service.create_registration_page_with_slugs(uow, admin.id, assembly1.id, name="Registration page")

        # Create second assembly with same name
        assembly2 = Assembly(title="Test Assembly", question="?", status=AssemblyStatus.ACTIVE)
        uow.assemblies.add(assembly2)
        page2 = service.create_registration_page_with_slugs(uow, admin.id, assembly2.id, name="Registration page")

        assert page1.url_slug == "test-assembly"
        assert page2.url_slug == "test-assembly-2"

    def test_rejects_a_duplicate_page_name(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Registration page")

        with pytest.raises(ValueError, match="already has a registration page"):
            service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Registration page")

    def test_requires_manage_permission(self, uow):
        assembly = _assembly(uow)
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.create_registration_page_with_slugs(uow, viewer.id, assembly.id, name="Registration page")

    def test_appends_create_activity(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        page = service.create_registration_page_with_slugs(uow, admin.id, assembly.id, name="Registration page")

        assert len(page.activity) == 1
        assert page.activity[0].action is RegistrationPageAction.CREATE


def _question(uow: FakeUnitOfWork, assembly: Assembly, key: str = "first_name") -> RespondentFieldDefinition:
    field = RespondentFieldDefinition(assembly_id=assembly.id, field_key=key, label=key, sort_order=10)
    uow.respondent_field_definitions.add(field)
    return field


def _source(uow: FakeUnitOfWork, page_id: uuid.UUID):
    return uow.registration_page_html_sources.get_by_page_id(page_id)


class TestSetAutoGenerateForm:
    def test_turning_it_off_keeps_the_generated_html(self, uow):
        """The generated form is where editing by hand starts."""
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        generated = _source(uow, page.id).form_html

        source = service.set_auto_generate_form(uow, admin.id, page.id, False)

        assert source.auto_generate_form is False
        assert source.form_html == generated

    def test_turning_it_on_discards_edits_and_regenerates(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, page.id, False)
        service.update_registration_page_html(uow, admin.id, page.id, READY_HTML)
        field = _question(uow, assembly)

        source = service.set_auto_generate_form(uow, admin.id, page.id, True)

        assert source.auto_generate_form is True
        assert source.form_html == generate_starter_form_html_govuk([field])

    def test_switching_is_logged(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        service.set_auto_generate_form(uow, admin.id, page.id, False)
        service.set_auto_generate_form(uow, admin.id, page.id, True)

        texts = [a.text for a in page_for_assembly(uow, assembly.id).activity]
        assert texts[-2:] == ["Form now edited by hand", "Form now generated from the questions"]

    def test_setting_it_to_what_it_already_is_logs_nothing(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        before = len(page_for_assembly(uow, assembly.id).activity)

        service.set_auto_generate_form(uow, admin.id, page.id, True)

        assert len(page_for_assembly(uow, assembly.id).activity) == before

    def test_requires_manage_permission(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        viewer = _viewer(uow, assembly)

        with pytest.raises(InsufficientPermissions):
            service.set_auto_generate_form(uow, viewer.id, page.id, False)

    def test_raises_for_an_unknown_page(self, uow):
        admin = _admin(uow)

        with pytest.raises(RegistrationPageNotFoundError):
            service.set_auto_generate_form(uow, admin.id, uuid.uuid4(), False)


class TestUpdateRegistrationPageHtmlWhileGenerated:
    def test_is_refused(self, uow):
        """A stale tab must not save HTML that the next change to the questions would throw away."""
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        generated = _source(uow, page.id).form_html

        with pytest.raises(ValueError, match="Turn off automatic generation"):
            service.update_registration_page_html(uow, admin.id, page.id, READY_HTML)
        assert _source(uow, page.id).form_html == generated


class TestIntroStyleChangeRegeneratesTheForm:
    def test_a_generated_form_follows_the_style(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        field = _question(uow, assembly)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")

        source = service.update_registration_page_intro_html(
            uow, admin.id, page.id, "<h1>Hi</h1>", content_style=ContentStyle.PLAIN
        )

        assert source.form_html == generate_starter_form_html([field])

    def test_a_hand_edited_form_is_left_alone(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.set_auto_generate_form(uow, admin.id, page.id, False)
        service.update_registration_page_html(uow, admin.id, page.id, READY_HTML)

        source = service.update_registration_page_intro_html(
            uow, admin.id, page.id, "<h1>Hi</h1>", content_style=ContentStyle.PLAIN
        )

        assert source.form_html == READY_HTML


class TestGoingLiveRegeneratesTheForm:
    """A generated form that missed a change to the questions is caught up before the page goes live."""

    def _stale_page(self, uow, admin, assembly) -> uuid.UUID:
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
        service.update_registration_page(uow, admin.id, page.id, url_slug="a-page")
        _question(uow, assembly)
        return page.id

    def test_publishing(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._stale_page(uow, admin, assembly)

        service.publish_registration_page(uow, admin.id, page_id)

        assert 'name="first_name"' in _source(uow, page_id).form_html

    def test_reopening(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._stale_page(uow, admin, assembly)
        service.publish_registration_page(uow, admin.id, page_id)
        service.close_registration_page(uow, admin.id, page_id)
        _question(uow, assembly, "last_name")

        service.reopen_registration_page(uow, admin.id, page_id)

        assert 'name="last_name"' in _source(uow, page_id).form_html

    def test_bulk_publishing(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._stale_page(uow, admin, assembly)

        service.publish_all_registration_pages(uow, admin.id, assembly.id)

        assert 'name="first_name"' in _source(uow, page_id).form_html

    def test_a_hand_edited_form_is_left_alone(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        page_id = self._stale_page(uow, admin, assembly)
        service.set_auto_generate_form(uow, admin.id, page_id, False)
        service.update_registration_page_html(uow, admin.id, page_id, READY_HTML)

        service.publish_registration_page(uow, admin.id, page_id)

        assert _source(uow, page_id).form_html == READY_HTML


class TestDuplicateCopiesAutoGenerateForm:
    @pytest.mark.parametrize("auto", [True, False])
    def test_the_copy_keeps_the_switch(self, uow, auto):
        admin, assembly = _admin(uow), _assembly(uow)
        assembly.allow_multiple_registration_pages = True
        page = service.create_registration_page(uow, admin.id, assembly.id, name="Original")
        service.set_auto_generate_form(uow, admin.id, page.id, auto)

        copy = service.duplicate_registration_page(uow, admin.id, page.id, name="Copy")

        assert _source(uow, copy.id).auto_generate_form is auto


class TestGeneratedFormPages:
    def test_no_pages(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)

        assert service.generated_form_pages(uow, admin.id, assembly.id) == service.GeneratedFormPages(0, 0, 0)

    def test_counts_pages_following_the_questions_and_the_published_ones(self, uow):
        admin, assembly = _admin(uow), _assembly(uow)
        assembly.allow_multiple_registration_pages = True
        published = service.create_registration_page(uow, admin.id, assembly.id, name="Published")
        service.update_registration_page(uow, admin.id, published.id, url_slug="published")
        service.publish_registration_page(uow, admin.id, published.id)
        service.create_registration_page(uow, admin.id, assembly.id, name="Test")
        manual = service.create_registration_page(uow, admin.id, assembly.id, name="Manual")
        service.set_auto_generate_form(uow, admin.id, manual.id, False)

        counts = service.generated_form_pages(uow, admin.id, assembly.id)

        assert counts == service.GeneratedFormPages(pages_total=3, following=2, published_following=1)

    def test_requires_view_permission(self, uow):
        assembly = _assembly(uow)
        outsider = User(email="outsider@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(outsider)

        with pytest.raises(InsufficientPermissions):
            service.generated_form_pages(uow, outsider.id, assembly.id)
