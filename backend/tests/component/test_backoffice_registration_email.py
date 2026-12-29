# ABOUTME: Component tests for the backoffice auto-reply email editor route and its context loading
# ABOUTME: Drives the real Flask route + email_template_service over a FakeUnitOfWork via a logged-in client

import re
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from opendlp.domain.email_template import EmailTemplate
from opendlp.domain.registration_page import (
    RegistrationPage,
    RegistrationPageHtml,
    RegistrationPageStatus,
)
from opendlp.domain.respondent_field_schema import RespondentFieldDefinition
from opendlp.entrypoints.blueprints import backoffice_registration as be_reg
from opendlp.service_layer.exceptions import EmailTemplateNotFoundError
from opendlp.service_layer.registration_page_service import page_for_assembly
from tests.fakes import FakeUnitOfWork


def _seed_page(
    fake_store,
    assembly_id,
    *,
    url_slug="my-slug",
    form_html="<p>form</p>",
    auto_reply_template_id=None,
    auto_reply_enabled=True,
) -> RegistrationPage:
    page = RegistrationPage(
        assembly_id=assembly_id,
        url_slug=url_slug,
        status=RegistrationPageStatus.TEST,
        auto_reply_email_template_id=auto_reply_template_id,
        auto_reply_enabled=auto_reply_enabled,
    )
    html = RegistrationPageHtml(registration_page_id=page.id, form_html=form_html)
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.registration_pages.add(page)
        uow.registration_page_html_sources.add(html)
        uow.commit()
    return page


def _seed_template(
    fake_store,
    assembly_id,
    *,
    name="Registration auto-reply",
    subject="Hi {{ respondent.first_name_or_friend }}",
    body_html="<p>Body</p>",
) -> EmailTemplate:
    template = EmailTemplate(assembly_id=assembly_id, name=name, subject=subject, body_html=body_html)
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.email_templates.add(template)
        uow.commit()
    return template


def _get_page(fake_store, assembly_id) -> RegistrationPage:
    with FakeUnitOfWork(store=fake_store) as uow:
        return page_for_assembly(uow, assembly_id).create_detached_copy()


def _get_template(fake_store, template_id) -> EmailTemplate | None:
    with FakeUnitOfWork(store=fake_store) as uow:
        template = uow.email_templates.get(template_id)
        return template.create_detached_copy() if template else None


def _list_templates(fake_store, assembly_id) -> list[EmailTemplate]:
    with FakeUnitOfWork(store=fake_store) as uow:
        return [t.create_detached_copy() for t in uow.email_templates.list_by_assembly(assembly_id)]


def _patch_current_user(user_id):
    return patch(
        "opendlp.entrypoints.blueprints.backoffice_registration.current_user",
        SimpleNamespace(id=user_id),
    )


@pytest.fixture
def assembly_id(existing_assembly):
    return existing_assembly.id


class TestCreateAction:
    """action=create seeds a default template, assigns it, and drops the user in edit mode."""

    def test_creates_template_with_default_content_and_assigns_it(self, logged_in_admin, fake_store, assembly_id):
        _seed_page(fake_store, assembly_id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={"action": "create"},
        )

        assert response.status_code == 302
        # Lands in edit mode on the email step so the manager can customise straight away.
        assert "section=email" in response.location
        assert "edit=1" in response.location

        templates = _list_templates(fake_store, assembly_id)
        assert len(templates) == 1
        template = templates[0]
        assert template.name  # non-empty default name
        assert "{{ project.title }}" in template.subject
        assert "{{ respondent.first_name_or_friend }}" in template.body_html

        page = _get_page(fake_store, assembly_id)
        assert page.auto_reply_email_template_id == template.id


class TestEditFormMarkup:
    """The edit form must not carry a hidden name="action" input.

    Regression: a hidden <input name="action" value="save"> alongside the submit
    buttons (Save / Save-and-next) is sent as a duplicate. request.form.get("action")
    returns the first entry, so the hidden always wins and Save-and-next silently
    behaves like plain Save (no advance to the preview step). The submit buttons
    already carry the action name/value; no fallback needed.
    """

    def test_edit_mode_form_has_no_hidden_action_input(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.get(f"/backoffice/project/{assembly_id}/registration/my-slug?section=email&edit=1")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        # The Save and Save-and-next submit buttons render as <button name="action" value="…">.
        # A hidden <input> with the same name would be sent as a duplicate and win over the
        # button value in Werkzeug's form.get(). Other forms on the page have hidden action
        # inputs with different values (create/enable/disable/publish) — those are OK because
        # their surrounding forms don't have a submit button carrying name="action".
        assert '<input type="hidden" name="action" value="save"' not in html, (
            "hidden action=save would win over the Save-and-next button "
            "(browsers send both fields; Werkzeug's form.get() returns the first)"
        )


class TestSaveAction:
    """action=save updates fields on the existing template; save_and_next also advances step."""

    def test_save_updates_subject_and_body_without_touching_name(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id, name="Original name")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_subject": "New subject",
                "template_body_html": "<p>New body</p>",
            },
        )

        assert response.status_code == 302
        assert "section=email" in response.location
        assert "edit=1" not in response.location

        saved = _get_template(fake_store, template.id)
        assert saved.subject == "New subject"
        assert saved.body_html == "<p>New body</p>"
        # Name is deliberately NOT overwritten from the form — the UI doesn't expose it.
        assert saved.name == "Original name"

    def test_save_and_next_redirects_to_preview(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save_and_next",
                "template_subject": "Updated subject",
                "template_body_html": "<p>Updated body</p>",
            },
        )

        assert response.status_code == 302
        assert "section=preview" in response.location
        assert "edit=1" in response.location
        # save_and_next still saves the data.
        saved = _get_template(fake_store, template.id)
        assert saved.subject == "Updated subject"

    def test_save_and_close_saves_and_lands_on_the_pages_list(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "return_to": "list",
                "template_subject": "Closing subject",
                "template_body_html": "<p>Closing body</p>",
            },
        )

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{assembly_id}/registration")
        assert _get_template(fake_store, template.id).subject == "Closing subject"

    def test_save_ignores_posted_template_id(self, logged_in_admin, fake_store, assembly_id):
        # Save always targets the page's assigned template. A posted template_id is
        # never trusted — honouring it would let a request update a template that
        # belongs to a different assembly.
        assigned = _seed_template(fake_store, assembly_id)
        other = _seed_template(fake_store, assembly_id, name="Other", subject="Other subject")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=assigned.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_id": str(other.id),
                "template_subject": "Updated subject",
                "template_body_html": "<p>Updated body</p>",
            },
        )

        assert response.status_code == 302
        assert _get_template(fake_store, assigned.id).subject == "Updated subject"
        assert _get_template(fake_store, other.id).subject == "Other subject"

    def test_save_with_no_template_flashes_warning(self, logged_in_admin, fake_store, assembly_id):
        # Page exists but no email template exists yet — save is a no-op with a hint.
        _seed_page(fake_store, assembly_id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_subject": "Nope",
                "template_body_html": "<p>Nope</p>",
            },
        )

        assert response.status_code == 302
        assert "section=email" in response.location
        assert _list_templates(fake_store, assembly_id) == []


class TestTurningTheAutoReplyOff:
    """The auto-reply is turned on and off with the step's checkbox, saved with the
    rest of the form. There are no separate enable/disable actions."""

    def test_save_does_not_assign_an_unassigned_template(self, logged_in_admin, fake_store, assembly_id):
        # An unassigned template can only mean a partially-failed create (the data
        # migration backfilled everything else). Save must not quietly repair it —
        # it redirects with the set-one-up-first hint and changes nothing.
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=None)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_subject": "Should not be saved",
                "template_body_html": "<p>Should not be saved</p>",
            },
        )

        assert response.status_code == 302
        assert "section=email" in response.location
        assert _get_template(fake_store, template.id).subject != "Should not be saved"
        assert _get_page(fake_store, assembly_id).auto_reply_email_template_id is None

    def test_legacy_toggle_actions_are_rejected_without_changes(self, logged_in_admin, fake_store, assembly_id):
        # The removed enable/disable actions (or any unknown action) must not fall
        # through to the save handler — they redirect back with nothing changed.
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        for action in ("disable", "enable"):
            response = logged_in_admin.post(
                f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
                data={"action": action, "template_id": str(template.id)},
            )

            assert response.status_code == 302
            assert "section=email" in response.location
            assert _get_page(fake_store, assembly_id).auto_reply_email_template_id == template.id
            saved = _get_template(fake_store, template.id)
            assert saved.subject == template.subject
            assert saved.body_html == template.body_html

    def _checkbox(self, html: str) -> tuple[str, str]:
        """The checkbox's input tag, and the opening of the label wrapped around it."""
        before, after = html.split('name="auto_reply_enabled"', 1)
        return after.split(">", 1)[0], before.rsplit("<label", 1)[1]

    def _save(self, client, assembly_id, **extra):
        return client.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={"action": "save", "template_subject": "Subject", "template_body_html": "<p>Body</p>", **extra},
        )

    def test_view_mode_shows_a_read_only_checkbox_ticked_when_on(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        html = _email_step(logged_in_admin, assembly_id, edit=False)

        checkbox, label = self._checkbox(html)
        assert "checked" in checkbox
        assert "disabled" in checkbox
        assert "checkbox-readonly" in label
        assert 'name="auto_reply_enabled_shown"' not in html

    def test_view_mode_shows_it_unticked_when_off(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id, auto_reply_enabled=False)

        checkbox, _label = self._checkbox(_email_step(logged_in_admin, assembly_id, edit=False))

        assert "checked" not in checkbox
        assert "disabled" in checkbox

    def test_edit_mode_offers_a_checkbox_that_can_be_changed(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        html = _email_step(logged_in_admin, assembly_id, edit=True)

        checkbox, _label = self._checkbox(html)
        assert "checked" in checkbox
        assert "disabled" not in checkbox
        assert 'name="auto_reply_enabled_shown" value="1"' in html

    def test_saving_it_unticked_turns_the_auto_reply_off(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = self._save(logged_in_admin, assembly_id, auto_reply_enabled_shown="1")

        assert response.status_code == 302
        page = _get_page(fake_store, assembly_id)
        assert page.auto_reply_enabled is False
        assert page.auto_reply_email_template_id == template.id
        assert page.activity[-1].text == "Turned the auto-reply off"

    def test_saving_it_ticked_turns_the_auto_reply_back_on(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id, auto_reply_enabled=False)

        self._save(logged_in_admin, assembly_id, auto_reply_enabled_shown="1", auto_reply_enabled="1")

        assert _get_page(fake_store, assembly_id).auto_reply_enabled is True

    def test_a_save_without_the_checkbox_leaves_the_setting_alone(self, logged_in_admin, fake_store, assembly_id):
        """A form from before the checkbox could be changed must not turn the auto-reply off."""
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = self._save(logged_in_admin, assembly_id)

        assert response.status_code == 302
        assert _get_page(fake_store, assembly_id).auto_reply_enabled is True
        assert _get_template(fake_store, template.id).subject == "Subject"

    def test_when_off_the_notice_replaces_every_readiness_message(self, logged_in_admin, fake_store, assembly_id):
        """The seeded project has no email field, which is otherwise an error on this step."""
        template = _seed_template(fake_store, assembly_id, body_html="<p>[Your name]</p>")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id, auto_reply_enabled=False)

        html = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "The auto-reply is off. People who register through this page will not get an email." in html
        assert "Auto-reply cannot be sent" not in html
        assert "Heads up" not in html
        assert "Registrants still won" not in html
        assert "Send test email" in html

    def test_when_on_the_readiness_messages_show_and_the_notice_does_not(
        self, logged_in_admin, fake_store, assembly_id
    ):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        html = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "The auto-reply is off" not in html
        assert "Auto-reply cannot be sent" in html
        assert "Registrants still won" in html


class TestErrorHandling:
    def test_invalid_template_returns_to_edit_mode_with_flash(self, logged_in_admin, fake_store, assembly_id):
        # Empty subject fails EmailTemplate.validation_problems() → EmailTemplateInvalid.
        # Drives the real service so we exercise the actual validation path, not a mocked stand-in.
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={"action": "save", "template_subject": "", "template_body_html": "<p>Body</p>"},
        )

        assert response.status_code == 302
        # Lands back in edit mode so the manager can fix the problem.
        assert "section=email" in response.location
        assert "edit=1" in response.location

    def test_email_template_not_found_flashes_error_and_redirects(self, logged_in_admin, fake_store, assembly_id):
        # Page points at a template that doesn't exist (data drift) → the real
        # service raises EmailTemplateNotFoundError when the save tries to load it.
        stray_id = uuid.uuid4()
        _seed_page(fake_store, assembly_id, auto_reply_template_id=stray_id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_id": str(stray_id),
                "template_subject": "x",
                "template_body_html": "<p>x</p>",
            },
        )

        assert response.status_code == 302
        assert "section=email" in response.location
        assert "edit=1" not in response.location

    def test_no_registration_page_redirects_to_assembly_view(self, logged_in_admin, fake_store, assembly_id):
        # No page seeded — dispatch raises RegistrationPageNotFoundError, caller falls
        # back to the Details tab.
        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={"action": "create"},
        )

        assert response.status_code == 302
        assert f"/backoffice/project/{assembly_id}" in response.location
        assert "/registration/email" not in response.location

    def test_non_admin_is_redirected_to_dashboard(self, logged_in_user, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_user.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={"action": "save", "template_subject": "x", "template_body_html": "<p>x</p>"},
        )

        assert response.status_code == 302
        # InsufficientPermissions handler redirects to the backoffice dashboard.
        assert response.location.endswith("/backoffice/dashboard")


class TestLoadAutoReplyContext:
    """The view route falls back to list_email_templates()[0] when nothing is assigned."""

    def test_returns_assigned_template(self, app, fake_store, admin_user, existing_assembly):
        template = _seed_template(fake_store, existing_assembly.id)
        _seed_page(fake_store, existing_assembly.id, auto_reply_template_id=template.id)
        page = _get_page(fake_store, existing_assembly.id)

        with (
            app.test_request_context(),
            _patch_current_user(admin_user.id),
            FakeUnitOfWork(store=fake_store) as uow,
        ):
            loaded, problems = be_reg._load_auto_reply_context(uow, page, existing_assembly.id)

        assert loaded.id == template.id
        assert isinstance(problems, list)

    def test_falls_back_to_first_template_when_none_assigned(self, app, fake_store, admin_user, existing_assembly):
        template = _seed_template(fake_store, existing_assembly.id)
        _seed_page(fake_store, existing_assembly.id, auto_reply_template_id=None)
        page = _get_page(fake_store, existing_assembly.id)

        with (
            app.test_request_context(),
            _patch_current_user(admin_user.id),
            FakeUnitOfWork(store=fake_store) as uow,
        ):
            loaded, problems = be_reg._load_auto_reply_context(uow, page, existing_assembly.id)

        assert loaded.id == template.id
        assert isinstance(problems, list)

    def test_returns_none_when_no_registration_page(self, fake_store, existing_assembly):
        with FakeUnitOfWork(store=fake_store) as uow:
            loaded, problems = be_reg._load_auto_reply_context(uow, None, existing_assembly.id)
        assert loaded is None
        assert problems == []

    def test_falls_back_to_first_template_when_assigned_template_lookup_fails(
        self, app, fake_store, admin_user, existing_assembly
    ):
        # Assigned template id points at nothing (data drift). We still surface the
        # first available template so the manager can edit rather than seeing an empty state.
        stray_id = uuid.uuid4()
        fallback = _seed_template(fake_store, existing_assembly.id, name="Fallback")
        _seed_page(fake_store, existing_assembly.id, auto_reply_template_id=stray_id)
        page = _get_page(fake_store, existing_assembly.id)

        with (
            app.test_request_context(),
            _patch_current_user(admin_user.id),
            patch(
                "opendlp.entrypoints.blueprints.backoffice_registration.get_email_template",
                side_effect=EmailTemplateNotFoundError("gone"),
            ),
            FakeUnitOfWork(store=fake_store) as uow,
        ):
            loaded, _problems = be_reg._load_auto_reply_context(uow, page, existing_assembly.id)

        assert loaded.id == fallback.id


class TestCreateDefaultAutoReplyTemplate:
    """The best-effort seed on page creation should never propagate exceptions to the caller."""

    def test_seed_failure_is_swallowed_and_page_creation_still_succeeds(self, logged_in_admin, fake_store, assembly_id):
        with patch(
            "opendlp.entrypoints.blueprints.backoffice_registration.create_email_template",
            side_effect=RuntimeError("db down"),
        ):
            response = logged_in_admin.post(f"/backoffice/project/{assembly_id}/registration/create")

        assert response.status_code == 302
        # The page still gets created even though seeding the template failed.
        with FakeUnitOfWork(store=fake_store) as uow:
            page = page_for_assembly(uow, assembly_id)
        assert page is not None
        # No template got persisted.
        assert _list_templates(fake_store, assembly_id) == []


class TestPageCreationSeedsDefaultTemplate:
    """POST to /registration/create seeds a default email template as a side effect."""

    def test_create_page_route_seeds_default_template(self, logged_in_admin, fake_store, assembly_id):
        response = logged_in_admin.post(f"/backoffice/project/{assembly_id}/registration/create")

        assert response.status_code == 302
        templates = _list_templates(fake_store, assembly_id)
        assert len(templates) == 1
        # Assigned straight away, so the new page's auto-reply is sent unless turned off.
        page = _get_page(fake_store, assembly_id)
        assert page.auto_reply_email_template_id == templates[0].id


def _email_step(client, assembly_id, edit: bool) -> str:
    suffix = "&edit=1" if edit else ""
    response = client.get(f"/backoffice/project/{assembly_id}/registration/my-slug?section=email{suffix}")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _body_textarea(page_html: str) -> str:
    start = page_html.index('name="template_body_html"')
    return page_html[page_html.rindex("<textarea", 0, start) : page_html.index(">", start) + 1]


class TestVisualEditor:
    """The email body gets the visual editor, offering only what works in an email."""

    def test_edit_mode_marks_the_body_for_the_visual_editor_without_images_or_tables(
        self, logged_in_admin, fake_store, assembly_id
    ):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)
        textarea = _body_textarea(body)

        assert "data-rich-editor " in textarea
        assert 'data-rich-editor-absolute-links="true"' in textarea
        assert "data-rich-editor-images" not in textarea
        assert "data-rich-editor-tables" not in textarea
        assert "data-code-editor" not in textarea
        assert "readonly" not in textarea

    def test_edit_mode_toolbar_has_no_image_or_table_buttons(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        assert 'data-rich-editor-for="template_body_html"' in body
        assert 'aria-controls="template_body_html-visual"' in body
        assert 'data-command="link"' in body
        assert 'data-command="alignCenter"' in body
        assert 'data-command="image"' not in body
        assert 'data-command="imageSize"' not in body
        assert 'data-command="table"' not in body

    def test_body_is_labelled_for_its_reader_and_names_an_email_variable(
        self, logged_in_admin, fake_store, assembly_id
    ):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        assert 'data-rich-editor-label="Email body"' in body
        assert "Email body" in body
        assert "HTML body" not in body
        assert "Jinja + HTML" not in body
        assert "highlights variables like {{ project.title }} in text" in body

    def test_the_variables_panel_speaks_of_dynamic_fields(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        assert ">Dynamic fields</h2>" in body
        assert "Available variables" not in body
        assert "Click a dynamic field to select it" in body
        assert 'value="{{ project.first_event_date_text }}"' in body
        assert 'value="{{ reply_to_email }}"' in body

    def test_view_mode_shows_the_editor_read_only_without_a_toolbar(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert 'data-rich-editor-for="template_body_html"' in body
        assert 'role="toolbar"' not in body
        assert "readonly" in _body_textarea(body)

    def test_test_send_of_editor_list_has_bullets_in_its_plain_text(
        self, logged_in_admin, fake_store, assembly_id, email_outbox
    ):
        """The visual editor wraps list items in <p>; the plain-text part must still read as a list."""
        template = _seed_template(
            fake_store,
            assembly_id,
            body_html="<p>Bring:</p>\n<ul>\n  <li>\n    <p>A pen</p>\n  </li>\n  <li>\n    <p>Your letter</p>\n  </li>\n</ul>",
        )
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)
        adapter = email_outbox

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/send-test",
            data={"test_email_to": "manager@example.com"},
        )

        assert response.status_code == 302
        assert len(adapter.sent) == 1
        assert adapter.sent[0]["text_body"] == "Bring:\n\n- A pen\n- Your letter"


class TestTheTestSendSaysWhoTheEmailIsWrittenTo:
    """The made-up respondent is described, so an email to "Alex Example" is no surprise."""

    @pytest.mark.parametrize(
        ("field_keys", "description"),
        [
            ([], "a made-up respondent called Alex Example, then"),
            (["first_name", "last_name"], "a made-up respondent called Alex Example, then"),
            (["first_name"], "a made-up respondent called Alex, then"),
            (["postcode"], "a made-up respondent with no name, because the registration form does not ask for one."),
        ],
    )
    def test_names_the_made_up_respondent(self, logged_in_admin, fake_store, assembly_id, field_keys, description):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)
        with FakeUnitOfWork(store=fake_store) as uow:
            for sort_order, key in enumerate(field_keys):
                uow.respondent_field_definitions.add(
                    RespondentFieldDefinition(assembly_id=assembly_id, field_key=key, label=key, sort_order=sort_order)
                )
            uow.commit()

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert description in " ".join(body.split())


class TestTestSendWithMistakesInTheTemplate:
    """A typo in a variable name renders blank; a template that cannot render at all says why."""

    def test_test_send_with_an_unknown_variable_sends_and_says_which(
        self, logged_in_admin, fake_store, assembly_id, email_outbox
    ):
        """A lookup on a name the email does not have renders blank rather than failing the send."""
        template = _seed_template(fake_store, assembly_id, body_html="<p>Hi {{ recipient.first_name }},</p>")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)
        adapter = email_outbox

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/send-test",
            data={"test_email_to": "manager@example.com"},
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert len(adapter.sent) == 1
        assert "<p>Hi ,</p>" in adapter.sent[0]["html_body"]
        body = response.get_data(as_text=True)
        assert "Test email sent to manager@example.com" in body
        assert "Some template variables had no value and rendered blank: recipient.first_name" in body
        assert "An error occurred while sending the test email" not in body

    @pytest.mark.parametrize(
        ("body_html", "message"),
        [
            ("<p>{{ recipient.x() }}</p>", "The email body could not be filled in: &#39;recipient.x&#39; is undefined"),
            (
                "<p>{{ recipient.x + 1 }}</p>",
                "The email body could not be filled in: &#39;recipient.x&#39; is undefined",
            ),
            (
                "<p>{{ recipient.x + }}</p>",
                "The email body has a template syntax error on line 1: unexpected &#39;end of print statement&#39;",
            ),
        ],
    )
    def test_test_send_that_cannot_render_says_why_and_sends_nothing(
        self, logged_in_admin, fake_store, assembly_id, email_outbox, body_html, message
    ):
        # Seeded straight into the store: saving refuses a syntax error, but a template
        # saved before that check, or broken some other way, must still report it.
        template = _seed_template(fake_store, assembly_id, body_html=body_html)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/send-test",
            data={"test_email_to": "manager@example.com"},
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert email_outbox.sent == []
        body = response.get_data(as_text=True)
        assert message in body
        assert "An error occurred while sending the test email" not in body


class TestReplyTo:
    """The manager sets where replies to the auto-reply go; the From address is fixed and shown."""

    def test_save_stores_reply_to(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_subject": "Subject",
                "template_body_html": "<p>Body</p>",
                "template_reply_to_name": " The Team ",
                "template_reply_to_email": " team@example.com ",
            },
        )

        assert response.status_code == 302
        assert "edit=1" not in response.location
        saved = _get_template(fake_store, template.id)
        assert saved.reply_to_name == "The Team"
        assert saved.reply_to_email == "team@example.com"

    def test_test_send_is_sent_on_behalf_of_the_reply_to_name(
        self, logged_in_admin, fake_store, assembly_id, email_outbox
    ):
        """The reply-to name is passed on as the sender's name, beside the Reply-To itself."""
        template = _seed_template(fake_store, assembly_id)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.email_templates.get(template.id).update(reply_to_name="The Team", reply_to_email="team@example.com")
            uow.commit()
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)
        adapter = email_outbox

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/send-test",
            data={"test_email_to": "manager@example.com"},
        )

        assert response.status_code == 302
        assert adapter.sent[0]["reply_to"] == ("The Team", "team@example.com")
        assert adapter.sent[0]["on_behalf_of"] == "The Team"

    def test_test_send_reply_to_email_falls_back_to_the_sending_address(
        self, logged_in_admin, fake_store, assembly_id, email_outbox
    ):
        """With no reply-to set, {{ reply_to_email }} is the address the email adapter sends from."""
        template = _seed_template(fake_store, assembly_id, body_html="<p>Write to {{ reply_to_email }}.</p>")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)
        adapter = email_outbox
        adapter.sender = "noreply@example.com"

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/send-test",
            data={"test_email_to": "manager@example.com"},
        )

        assert response.status_code == 302
        assert adapter.sent[0]["reply_to"] is None
        assert "<p>Write to noreply@example.com.</p>" in adapter.sent[0]["html_body"]

    def test_invalid_reply_to_email_is_flashed_and_not_saved(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/registration/my-slug/email/save",
            data={
                "action": "save",
                "template_subject": "Subject",
                "template_body_html": "<p>Body</p>",
                "template_reply_to_email": "not-an-email",
            },
            follow_redirects=True,
        )

        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "The email address for replies is not valid" in body
        # Back in edit mode, so the save buttons are offered again.
        assert 'name="action" value="save_and_next"' in body

    def test_edit_mode_has_reply_to_fields_explained_in_info_icons(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        assert 'name="template_reply_to_name"' in body
        assert 'name="template_reply_to_email"' in body
        assert 'type="email"' in body
        assert re.search(r'id="template_reply_to_name-info"[^>]*>Also shown as who the email is from\.</span>', body)
        assert re.search(r'id="template_reply_to_email-info"[^>]*>When someone replies to the auto-reply', body)
        assert 'aria-describedby="template_reply_to_name-info"' in body
        assert 'aria-describedby="template_reply_to_email-info"' in body

    def test_subject_and_body_help_is_in_info_icons(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        assert 'id="template_subject-hint"' not in body
        assert 'id="template_body_html-hint"' not in body
        assert 'id="template_subject-info"' in body
        assert re.search(r'id="template_body_html-info"[^>]*>A plain-text version is generated', body)

    def test_view_mode_shows_reply_to_read_only(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.email_templates.get(template.id).update(reply_to_name="The Team", reply_to_email="team@example.com")
            uow.commit()
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        # Shown as text, not as inputs that look editable but are not.
        for name in ("template_reply_to_name", "template_reply_to_email", "template_subject"):
            assert f'name="{name}"' not in body
        assert re.search(r"<p[^>]*>\s*team@example\.com\s*</p>", body)
        assert re.search(r"<p[^>]*>\s*The Team\s*</p>", body)
        assert re.search(r"<p[^>]*>\s*" + re.escape(template.subject) + r"\s*</p>", body)

    def test_edit_mode_shows_reply_to_and_subject_as_inputs(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        for name in ("template_reply_to_name", "template_reply_to_email", "template_subject"):
            field = body[body.rindex("<input", 0, body.index(f'name="{name}"')) :]
            field = field[: field.index(">") + 1]
            assert "readonly" not in field

    def test_sent_from_address_is_not_shown(self, logged_in_admin, fake_store, assembly_id, monkeypatch):
        monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@example.org")
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "Sent from" not in body
        assert "noreply@example.org" not in body

    def test_subject_hint_names_dynamic_fields(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=True)

        assert "Dynamic fields allowed" in body
        assert "Jinja" not in body

    def test_readiness_warning_shows_when_no_reply_to(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "may not be monitored" in body

    def test_readiness_warning_lists_placeholders_left_to_replace(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id, body_html="<p>Kind regards,<br>[Your name]</p>")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "still has text in square brackets for you to replace: [Your name]." in body

    def test_readiness_warning_names_a_variable_the_email_cannot_fill_in(
        self, logged_in_admin, fake_store, assembly_id
    ):
        template = _seed_template(fake_store, assembly_id, body_html="<p>Hi {{ recipient.first_name }}</p>")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "The auto-reply uses &#39;recipient&#39;, which the email cannot fill in" in body
        assert "Did you mean &#39;respondent&#39;?" in body

    def test_readiness_error_says_why_the_email_cannot_render(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id, body_html="<p>{{ recipient.x + 1 }}</p>")
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "Auto-reply cannot be sent" in body
        assert "The email body could not be filled in: &#39;recipient.x&#39; is undefined" in body

    def test_no_readiness_warning_when_reply_to_set(self, logged_in_admin, fake_store, assembly_id):
        template = _seed_template(fake_store, assembly_id)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.email_templates.get(template.id).update(reply_to_email="team@example.com")
            uow.commit()
        _seed_page(fake_store, assembly_id, auto_reply_template_id=template.id)

        body = _email_step(logged_in_admin, assembly_id, edit=False)

        assert "may not be monitored" not in body
