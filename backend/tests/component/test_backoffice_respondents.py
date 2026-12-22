# ABOUTME: Component tests for the backoffice respondents blueprint over a FakeUnitOfWork
# ABOUTME: Drives the real respondents Flask routes + services against a seeded fake store, no PostgreSQL

import html
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from io import BytesIO

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.registration_content_block import form_item_ref
from opendlp.domain.respondent_derivation import AgeBracket, AgeBracketRule
from opendlp.domain.respondent_field_schema import FieldType
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import (
    GENERATED_SELECTION_COMMENT,
    AssemblyRole,
    RespondentAction,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.entrypoints.blueprints import respondents as respondents_blueprint
from opendlp.service_layer import csv_upload_stash
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.csv_upload_stash import StashedUpload
from opendlp.service_layer.derivation_service import create_derived_field
from opendlp.service_layer.respondent_field_schema_service import (
    add_content_block,
    get_schema,
    initialise_empty_schema,
    update_field,
)
from opendlp.service_layer.respondent_service import (
    create_respondent,
    delete_respondent,
    import_respondents_from_csv,
)
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeStore, FakeUnitOfWork

HTMX = {"HX-Request": "true"}


def _upload_url(assembly_id) -> str:
    return f"/backoffice/project/{assembly_id}/data-source/upload-respondents"


def _upload(client, assembly_id, csv_text, id_column="", filename="respondents.csv"):
    """Upload a respondents CSV through the data source dialog, which answers with itself."""
    return client.post(
        _upload_url(assembly_id),
        data={
            "file": (BytesIO(csv_text.encode()), filename),
            "id_column": id_column,
        },
        content_type="multipart/form-data",
        headers=HTMX,
    )


def _text(response) -> str:
    """The response as the organiser reads it: quotes in a message are escaped in the markup."""
    return html.unescape(response.data.decode())


class TestBackofficeUploadRespondents:
    """CSV respondent upload branches."""

    def test_upload_without_id_column_uses_first_column(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """An empty id_column means the first CSV column is used as external_id."""
        response = _upload(
            logged_in_admin,
            existing_assembly.id,
            "participant_id,name,city\nID001,Charlie,London\nID002,Diana,Paris",
        )
        assert response.status_code == 200

        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = uow.respondents.get_by_assembly_id(existing_assembly.id)
            assert {r.external_id for r in respondents} == {"ID001", "ID002"}
            for r in respondents:
                assert "participant_id" not in r.attributes
                assert "name" in r.attributes
                assert "city" in r.attributes

    def test_upload_with_invalid_id_column_shows_error(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """A non-existent id_column is refused in the dialog and imports nothing."""
        response = _upload(
            logged_in_admin,
            existing_assembly.id,
            "name,email,age\nAlice,alice@example.com,30",
            id_column="nonexistent_column",
        )
        assert response.status_code == 422

        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(existing_assembly.id) == 0

    def test_upload_with_invalid_id_column_lists_the_csv_columns(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The reason names the columns the file has, so the fix needs no guesswork."""
        response = _upload(
            logged_in_admin,
            existing_assembly.id,
            "name,email,age\nAlice,alice@example.com,30",
            id_column="nonexistent_column",
        )

        message = _text(response)
        assert "no column called 'nonexistent_column'" in message
        assert "name, email, age" in message
        assert "clear it to use the first column ('name')" in message

    def test_a_refused_upload_keeps_the_id_column_that_was_typed(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """So the organiser corrects what they typed rather than typing it again."""
        response = _upload(
            logged_in_admin, existing_assembly.id, "name,email\nAlice,alice@example.com", id_column="nonexistent_column"
        )

        assert 'value="nonexistent_column"' in response.data.decode()

    def test_upload_shows_success_message(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        """A successful upload says how many respondents there now are."""
        response = _upload(logged_in_admin, existing_assembly.id, "id,name\n1,Test User")

        assert "1 respondent uploaded" in _text(response)

    def test_upload_says_its_result_in_the_dialog_not_in_a_flash(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """A flash would sit beneath the open dialog, and then turn up on some later page."""
        _upload(logged_in_admin, existing_assembly.id, "id,name\nID001,Alice\nID001,Bob")

        with logged_in_admin.session_transaction() as session:
            assert session.get("_flashes", []) == []

    def test_upload_with_warnings_lists_each_skipped_row(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """A partial import lists one line per skipped row, in the respondents panel."""
        response = _upload(
            logged_in_admin,
            existing_assembly.id,
            "id,name\nID001,Alice\nID001,Bob\n,Carol",
        )

        assert response.status_code == 200
        message = _text(response)
        assert "1 respondent uploaded" in message
        assert "Some rows were not imported:" in message
        # Row 3 is the duplicate ID001 (row 2 is the first ID001); row 4 is empty.
        assert "Row 3: skipped duplicate id: ID001" in message
        assert "Row 4: skipped, empty id" in message
        # Each skipped row sits on its own line of a pre-line block.
        notice = re.search(r'<div[^>]*role="status"[^>]*pre-line[^>]*>(.*?)</div>', response.data.decode(), re.DOTALL)
        assert notice is not None
        assert "pre-line" in notice.group(0)
        assert notice.group(1).count("\n") == 2

    def test_upload_with_many_warnings_caps_the_lines(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The panel lists at most 20 skipped rows plus an 'and N more' line."""
        # One valid row followed by 25 duplicates of it, so 25 rows are skipped.
        rows = "\n".join(["id,name", "ID001,Alice"] + [f"ID001,Dup{i}" for i in range(25)])
        response = _upload(logged_in_admin, existing_assembly.id, rows)

        notice = re.search(r'<div[^>]*role="status"[^>]*pre-line[^>]*>(.*?)</div>', response.data.decode(), re.DOTALL)
        assert notice is not None
        # The heading + 20 capped lines + the "and N more" line = 21 line breaks.
        assert notice.group(1).count("\n") == 21
        assert "and 5 more" in notice.group(1)

    def test_upload_redirects_when_not_logged_in(self, client: FlaskClient, existing_assembly: Assembly) -> None:
        """Unauthenticated users are redirected to login."""
        response = client.post(
            _upload_url(existing_assembly.id),
            data={"file": (BytesIO(b"id,name\n1,Test"), "respondents.csv")},
            content_type="multipart/form-data",
        )
        assert response.status_code == 302
        assert "login" in response.location


class TestUploadCsvCleaning:
    """What the organiser sees when an uploaded file has blank, unnamed or badly encoded columns."""

    def _upload(self, client: FlaskClient, assembly_id: uuid.UUID, content: bytes, id_column: str = ""):
        return client.post(
            _upload_url(assembly_id),
            data={"file": (BytesIO(content), "respondents.csv"), "id_column": id_column},
            content_type="multipart/form-data",
            headers=HTMX,
        )

    def _flashes(self, client: FlaskClient) -> list[tuple[str, str]]:
        with client.session_transaction() as session:
            return [tuple(flash) for flash in session.get("_flashes", [])]

    def _reasons(self, response) -> list[str]:
        """The lines of the "There is a problem" list in the respondents panel."""
        items = re.findall(r"<li\b[^>]*>(.*?)</li>", response.data.decode(), re.DOTALL)
        return [line for item in items for line in html.unescape(item).strip().split("\n")]

    def _respondent_ids(self, fake_store: FakeStore, assembly_id: uuid.UUID) -> set[str]:
        with FakeUnitOfWork(store=fake_store) as uow:
            return {r.external_id for r in uow.respondents.get_by_assembly_id(assembly_id)}

    def test_an_unnamed_column_with_data_names_the_column(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        response = self._upload(logged_in_admin, existing_assembly.id, b"id,age,\nR1,30,\nR2,40,note\n")

        assert response.status_code == 422
        assert self._respondent_ids(fake_store, existing_assembly.id) == set()
        assert self._reasons(response) == [
            (
                "Invalid CSV format: Column C (after 'age') has no header but has data in it, starting at row 3. "
                "Delete the column, or give it a header."
            )
        ]

    def test_every_problem_is_listed(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        response = self._upload(logged_in_admin, existing_assembly.id, b"id,,Email,email\nR1,note,a,b\n")

        lines = self._reasons(response)
        assert lines[0] == "Invalid CSV format: There are 2 problems with this file:"
        assert lines[1].startswith("Column B (between 'id' and 'Email')")
        assert lines[2].startswith("Columns C ('Email'), D ('email') have headers that count as the same field.")

    def test_a_byte_order_mark_does_not_hide_the_id_column(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """Excel's "CSV UTF-8" puts an invisible mark before the first header."""
        self._upload(logged_in_admin, existing_assembly.id, "id,age\nR1,30\n".encode("utf-8-sig"), id_column="id")

        assert self._respondent_ids(fake_store, existing_assembly.id) == {"R1"}

    def test_a_file_not_in_utf8_says_so(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        response = self._upload(logged_in_admin, existing_assembly.id, "id,name\nR1,café\n".encode("cp1252"))

        assert response.status_code == 422
        assert self._reasons(response) == ["Could not read CSV file. Please ensure it is UTF-8 encoded."]

    def _stash(self, user, assembly: Assembly, csv_content: str = "id,age\nR1,30\n") -> None:
        csv_upload_stash.stash(
            user_id=user.id,
            assembly_id=assembly.id,
            upload=StashedUpload(csv_content=csv_content, filename="r.csv", id_column=None, replace_existing=True),
        )

    def _confirm_url(self, assembly_id: uuid.UUID) -> str:
        return f"/backoffice/project/{assembly_id}/data/upload-respondents/confirm-diff"

    def _apply(self, client: FlaskClient, assembly_id: uuid.UUID):
        return client.post(self._confirm_url(assembly_id), data={"action": "confirm"}, follow_redirects=False)

    def test_applying_a_stashed_file_with_problems_names_the_column(
        self, logged_in_admin: FlaskClient, admin_user, existing_assembly: Assembly
    ) -> None:
        self._stash(admin_user, existing_assembly, csv_content="id,age,\nR1,30,note\n")

        response = self._apply(logged_in_admin, existing_assembly.id)

        assert response.status_code == 302
        [(category, message)] = self._flashes(logged_in_admin)
        assert category == "error"
        assert message.startswith("Invalid CSV format: Column C (after 'age') has no header")

    def test_an_unexpected_error_on_the_confirm_page_is_not_a_500(
        self, logged_in_admin: FlaskClient, admin_user, existing_assembly: Assembly, monkeypatch
    ) -> None:
        def explode(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(respondents_blueprint, "compute_diff_for_pending_csv", explode)
        self._stash(admin_user, existing_assembly)

        response = logged_in_admin.get(self._confirm_url(existing_assembly.id), follow_redirects=False)

        assert response.status_code == 302
        assert self._flashes(logged_in_admin) == [("error", "An error occurred while uploading respondents")]
        assert csv_upload_stash.fetch(admin_user.id, existing_assembly.id) is None

    def test_the_confirm_page_without_permission_says_so(
        self, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly
    ) -> None:
        self._stash(regular_user, existing_assembly)

        response = logged_in_user.get(self._confirm_url(existing_assembly.id), follow_redirects=False)

        assert response.status_code == 302
        assert self._flashes(logged_in_user) == [("error", "You don't have permission to do this.")]
        assert csv_upload_stash.fetch(regular_user.id, existing_assembly.id) is None

    def test_an_unexpected_error_applying_the_upload_is_not_a_500(
        self, logged_in_admin: FlaskClient, admin_user, existing_assembly: Assembly, monkeypatch
    ) -> None:
        def explode(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(respondents_blueprint, "import_respondents_from_csv", explode)
        self._stash(admin_user, existing_assembly)

        response = self._apply(logged_in_admin, existing_assembly.id)

        assert response.status_code == 302
        assert self._flashes(logged_in_admin) == [("error", "An error occurred while uploading respondents")]
        assert csv_upload_stash.fetch(admin_user.id, existing_assembly.id) is None

    def test_applying_the_upload_without_permission_says_so(
        self, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly
    ) -> None:
        self._stash(regular_user, existing_assembly)

        response = self._apply(logged_in_user, existing_assembly.id)

        assert response.status_code == 302
        assert self._flashes(logged_in_user) == [("error", "You don't have permission to do this.")]
        assert csv_upload_stash.fetch(regular_user.id, existing_assembly.id) is None


class TestBackofficeDeleteRespondents:
    """Bulk delete-respondents branches."""

    def test_delete_respondents_shows_success_message(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Deleting respondents flashes a success message."""
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.respondents.bulk_add([
                Respondent(assembly_id=existing_assembly.id, external_id=f"R-{i}", attributes={}) for i in range(3)
            ])
            uow.commit()

        logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/data/delete-respondents",
            follow_redirects=False,
        )
        with logged_in_admin.session_transaction() as session:
            messages = [msg[1].lower() for msg in session.get("_flashes", [])]
        assert any("deleted" in m or "success" in m for m in messages)

        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(existing_assembly.id) == 0


class TestUploadFormIdColumnHint:
    """The ID Column field is prefilled from the last upload, so the hint has to
    say where the value came from - otherwise a leftover reads as something the
    organiser typed."""

    def _data_page(self, client, assembly_id):
        """The data source dialog, which is where the upload field now is."""
        response = client.get(f"/backoffice/project/{assembly_id}/data-source", headers=HTMX)
        assert response.status_code == 200
        return response.data.decode()

    def test_generic_hint_before_any_upload(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        body = self._data_page(logged_in_admin, existing_assembly.id)
        assert "If blank, the first column in the CSV will be used." in body
        assert "from your last upload" not in body

    def test_field_is_blank_before_any_upload(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        """AssemblyCSV.csv_id_column defaults to "external_id" as soon as a config
        row exists. Prefilling that would fail a first upload of any file without
        a column of that name, on a value the organiser never chose."""
        body = self._data_page(logged_in_admin, existing_assembly.id)
        assert 'value="external_id"' not in body

    def test_hint_names_the_previous_id_column(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        """Upload then delete: the form comes back with the remembered column."""
        _upload(logged_in_admin, existing_assembly.id, "nationbuilder_id,first_name\nR001,Alice\n")
        logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/data/delete-respondents",
            follow_redirects=False,
        )

        body = self._data_page(logged_in_admin, existing_assembly.id)
        assert "Using 'nationbuilder_id' from your last upload." in body
        assert 'value="nationbuilder_id"' in body

    def test_hint_escapes_the_remembered_column_name(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The column name comes from an uploaded file, so it is untrusted.

        Jinja's i18n extension escapes the interpolated parameter while leaving
        the message's own punctuation alone - assert the parameter specifically.
        """
        _upload(logged_in_admin, existing_assembly.id, "<script>x</script>,first_name\nR001,Alice\n")
        logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/data/delete-respondents",
            follow_redirects=False,
        )

        body = self._data_page(logged_in_admin, existing_assembly.id)
        assert "<script>x</script>" not in body
        assert "&lt;script&gt;x&lt;/script&gt;" in body


class TestUploadDiffConfirmation:
    """Schema-diff confirmation flow on CSV re-upload."""

    def test_first_upload_imports_directly_no_diff_page(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """An assembly with no schema yet skips the diff page."""
        response = _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR001,Alice\n")
        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers
        assert "1 respondent uploaded" in _text(response)

    def test_re_upload_with_unchanged_columns_skips_diff(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """Identical columns mean an empty diff so no confirmation page."""
        _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR001,Alice\n")
        response = _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR002,Bob\n")
        assert response.status_code == 200
        assert "HX-Redirect" not in response.headers

    def test_re_upload_with_stale_id_column_errors_before_the_diff_page(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The stale-prefill case: the ID Column field still holds last upload's
        value but the new file doesn't have that column.

        This used to reach the confirmation page and only fail on apply, where
        nothing caught it - a 500, with the stashed upload already discarded.
        """
        _upload(logged_in_admin, existing_assembly.id, "nationbuilder_id,first_name\nR001,Alice\n")

        response = _upload(
            logged_in_admin,
            existing_assembly.id,
            "person_ref,first_name,postcode\nP001,Bob,SW1\n",
            id_column="nationbuilder_id",
        )

        assert response.status_code == 422
        assert "HX-Redirect" not in response.headers

        message = _text(response)
        assert "no column called 'nationbuilder_id'" in message
        assert "person_ref, first_name, postcode" in message
        assert "pre-filled from your last upload" in message

    def _confirm_diff_page(self, client: FlaskClient, assembly_id: uuid.UUID) -> str:
        response = client.get(f"/backoffice/project/{assembly_id}/data/upload-respondents/confirm-diff")
        assert response.status_code == 200
        return response.data.decode()

    def test_id_column_change_renders_code_tags_as_markup(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The two column names are wrapped in <code>, not shown as escaped tags."""
        _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR001,Alice\n")
        response = _upload(
            logged_in_admin,
            existing_assembly.id,
            "person_ref,first_name\nP001,Bob\n",
            id_column="person_ref",
        )
        assert "confirm-diff" in response.headers["HX-Redirect"]

        body = self._confirm_diff_page(logged_in_admin, existing_assembly.id)
        assert "<code>external_id</code>" in body
        assert "<code>person_ref</code>" in body
        assert "&lt;code&gt;" not in body

    def test_the_warnings_are_styled_tags(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        """The backoffice does not load the GOV.UK stylesheet, so a govuk-tag would render as bare text."""
        _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR001,Alice\n")
        _upload(logged_in_admin, existing_assembly.id, "person_ref,first_name\nP001,Bob\n", id_column="person_ref")

        body = self._confirm_diff_page(logged_in_admin, existing_assembly.id)

        assert "govuk-tag" not in body
        assert re.search(r"var\(--color-warning-background\)[^>]*>ID column changed</strong>", body)
        assert re.search(r"var\(--color-error-background\)[^>]*>Destructive action</strong>", body)

    def test_new_columns_are_listed_without_a_section(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """New columns go at the end of the questions list; there is no section to suggest."""
        _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR001,Alice\n")
        _upload(
            logged_in_admin,
            existing_assembly.id,
            "person_ref,first_name,postcode\nP001,Bob,E1\n",
            id_column="person_ref",
        )

        body = self._confirm_diff_page(logged_in_admin, existing_assembly.id)

        assert "<code>postcode</code>" in body
        assert "Suggested group" not in body
        assert "at the end of the registration questions" in body

    def test_id_column_change_escapes_the_column_names(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The column names come from an uploaded file, so they stay escaped
        even though the <code> wrappers around them are markup."""
        _upload(logged_in_admin, existing_assembly.id, "external_id,first_name\nR001,Alice\n")
        _upload(
            logged_in_admin,
            existing_assembly.id,
            "<script>x</script>,first_name\nP001,Bob\n",
            id_column="<script>x</script>",
        )

        body = self._confirm_diff_page(logged_in_admin, existing_assembly.id)
        assert "<script>x</script>" not in body
        assert "<code>&lt;script&gt;x&lt;/script&gt;</code>" in body


class TestBackofficeViewRespondentsPage:
    """The respondents list page render variants."""

    def test_view_respondents_page_redirects_when_not_logged_in(
        self, client: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """Unauthenticated users are redirected to login."""
        response = client.get(f"/backoffice/project/{existing_assembly.id}/respondents")
        assert response.status_code == 302
        assert "login" in response.location

    def test_view_respondents_page_lists_each_respondent(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """The table shows external_id, email, and display name for each respondent."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = [
                Respondent(
                    assembly_id=existing_assembly.id,
                    external_id=f"R-{i:03d}",
                    email=f"person{i}@example.com",
                    attributes={"first_name": f"First{i}", "last_name": f"Last{i}"},
                )
                for i in range(3)
            ]
            uow.respondents.bulk_add(respondents)
            uow.assemblies.get(existing_assembly.id).respondents = respondents
            uow.commit()

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents")
        assert response.status_code == 200
        body = response.data
        for i in range(3):
            assert f"R-{i:03d}".encode() in body
            assert f"person{i}@example.com".encode() in body
            assert f"First{i} Last{i}".encode() in body

    def test_view_respondents_page_has_view_link_per_respondent(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """Each row links to the single-respondent page."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = [
                Respondent(
                    assembly_id=existing_assembly.id,
                    external_id=f"R-{i}",
                    email=f"p{i}@example.com",
                    attributes={"name": f"Person {i}"},
                )
                for i in range(2)
            ]
            uow.respondents.bulk_add(respondents)
            uow.commit()
            respondent_ids = [r.id for r in respondents]

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents")
        assert response.status_code == 200
        for respondent_id in respondent_ids:
            expected = f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}"
            assert expected.encode() in response.data

    def test_view_respondents_page_falls_back_to_email_local_part_when_no_name_fields(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """The display name falls back to the email local-part with no name attributes."""
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.respondents.bulk_add([
                Respondent(
                    assembly_id=existing_assembly.id,
                    external_id="R-EMAIL",
                    email="jane.doe@example.com",
                    attributes={"age": "42"},
                )
            ])
            uow.commit()

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents")
        assert response.status_code == 200
        assert b"jane.doe" in response.data


class TestRespondentsPageWithNobodyYet:
    """With no respondents the page says how they arrive, in place of an empty table."""

    def _url(self, assembly: Assembly) -> str:
        return f"/backoffice/project/{assembly.id}/respondents"

    def test_a_manager_is_shown_the_two_ways_in(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        body = logged_in_admin.get(self._url(existing_assembly)).get_data(as_text=True)

        assert "No respondents yet" in body
        assert "Upload respondents (opens in a new tab)" in body
        assert "Go to the Registration tab" in body
        assert f'href="/backoffice/project/{existing_assembly.id}/registration"' in body

    def test_the_upload_link_opens_the_data_source_dialog_in_a_new_tab(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        body = logged_in_admin.get(self._url(existing_assembly)).get_data(as_text=True)

        link = body.split("Upload respondents (opens in a new tab)")[0].rsplit("<a ", 1)[1]
        assert f'href="/backoffice/project/{existing_assembly.id}?data_source=1&amp;upload=respondents"' in link
        assert 'target="_blank"' in link
        assert 'rel="noopener"' in link

    def test_there_is_no_table_filter_or_export(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        body = logged_in_admin.get(self._url(existing_assembly)).get_data(as_text=True)

        assert "<table" not in body
        assert 'id="status-filter"' not in body
        assert "No respondents uploaded yet." not in body

    def test_a_reader_is_told_there_is_nobody_and_offered_nothing(
        self, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, regular_user.id, existing_assembly.id, AssemblyRole.READ_ONLY)

        body = logged_in_user.get(self._url(existing_assembly)).get_data(as_text=True)

        assert "No respondents yet" in body
        assert "Upload respondents" not in body
        assert "Go to the Registration tab" not in body

    def test_one_respondent_brings_the_table_back(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.POOL])

        body = logged_in_admin.get(self._url(existing_assembly)).get_data(as_text=True)

        assert "No respondents yet" not in body
        assert "<table" in body

    def test_the_tab_is_open_before_anyone_has_registered(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        """The tabs of a project held in OpenDLP do not wait for data."""
        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}").get_data(as_text=True)

        assert f'href="/backoffice/project/{existing_assembly.id}/respondents"' in body
        assert f'href="/backoffice/project/{existing_assembly.id}/selection"' in body


def _seed_statuses(fake_store: FakeStore, assembly_id: uuid.UUID, statuses: list[RespondentStatus]) -> None:
    with FakeUnitOfWork(store=fake_store) as uow:
        for i, status in enumerate(statuses):
            uow.respondents.add(Respondent(assembly_id=assembly_id, external_id=f"R-{i:03d}", selection_status=status))
        uow.commit()


def _status_options(body: str) -> dict[str, str]:
    """Each status filter option's text, keyed by its value ("" for All statuses)."""
    select = re.search(r'<select id="status-filter".*?</select>', body, re.DOTALL)
    assert select is not None
    return dict(re.findall(r'<option value="([A-Z_]*)"[^>]*>(.*?)</option>', select.group(0)))


def _selected_status_filter(body: str) -> list[str]:
    return re.findall(r'<option value="([A-Z_]*)" selected>', body)


class TestRespondentsStatusFilter:
    """The status filter above the respondents list, each option with its count."""

    def test_each_status_shows_its_count_and_all_leaves_out_deleted(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(
            fake_store,
            existing_assembly.id,
            [
                RespondentStatus.POOL,
                RespondentStatus.POOL,
                RespondentStatus.SELECTED,
                RespondentStatus.WITHDRAWN,
                RespondentStatus.TEST_SUBMISSION,
                RespondentStatus.DELETED,
            ],
        )

        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents").get_data(as_text=True)

        assert _status_options(body) == {
            "": "All statuses (5)",
            "POOL": "Pool (2)",
            "SELECTED": "Selected (1)",
            "CONFIRMED": "Confirmed (0)",
            "WITHDRAWN": "Withdrawn (1)",
            "TEST_SUBMISSION": "Test submission (1)",
            "DELETED": "Deleted (1)",
        }
        assert _selected_status_filter(body) == [""]
        assert "All statuses: every respondent except deleted ones" in body

    def test_test_submission_and_deleted_filters_are_hidden_at_zero(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.POOL])

        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents").get_data(as_text=True)

        assert set(_status_options(body)) == {"", "POOL", "SELECTED", "CONFIRMED", "WITHDRAWN"}

    def test_a_chosen_filter_is_selected_and_shown_even_at_zero(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.POOL])

        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents?status=DELETED").get_data(
            as_text=True
        )

        assert _status_options(body)["DELETED"] == "Deleted (0)"
        assert _selected_status_filter(body) == ["DELETED"]

    def test_test_submission_rows_show_a_translatable_status_label(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.TEST_SUBMISSION])

        body = logged_in_admin.get(
            f"/backoffice/project/{existing_assembly.id}/respondents?status=TEST_SUBMISSION"
        ).get_data(as_text=True)

        assert "Test_submission" not in body
        assert '<span style="color: var(--color-body-text);">Test submission</span>' in body

    def test_unfiltered_list_leaves_out_deleted_respondents(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.POOL, RespondentStatus.DELETED])

        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents").get_data(as_text=True)

        assert "R-000" in body
        assert "R-001" not in body

    def test_deleted_filter_lists_deleted_respondents(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.POOL, RespondentStatus.DELETED])

        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents?status=DELETED").get_data(
            as_text=True
        )

        assert "R-001" in body
        assert "R-000" not in body


def _seed_rounds(fake_store: FakeStore, assembly_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """An initial selection of two and a replacement round of one, plus one person still in the pool.

    Returns the ids of the initial and the replacement runs.
    """
    initial = SelectionRunRecord(
        assembly_id=assembly_id,
        task_id=uuid.uuid4(),
        status=SelectionRunStatus.COMPLETED,
        task_type=SelectionTaskType.SELECT_FROM_DB,
        created_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    replacement = SelectionRunRecord(
        assembly_id=assembly_id,
        task_id=uuid.uuid4(),
        status=SelectionRunStatus.COMPLETED,
        task_type=SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
        created_at=datetime(2026, 3, 8, tzinfo=UTC),
    )
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.selection_run_records.add(initial)
        uow.selection_run_records.add(replacement)
        people = [
            ("R-INIT-1", RespondentStatus.CONFIRMED, initial.task_id),
            ("R-INIT-2", RespondentStatus.WITHDRAWN, initial.task_id),
            ("R-REPL-1", RespondentStatus.SELECTED, replacement.task_id),
            ("R-POOL-1", RespondentStatus.POOL, None),
        ]
        for external_id, status, run_id in people:
            uow.respondents.add(
                Respondent(
                    assembly_id=assembly_id,
                    external_id=external_id,
                    selection_status=status,
                    selection_run_id=run_id,
                )
            )
        uow.commit()
    return initial.task_id, replacement.task_id


def _round_options(body: str) -> dict[str, str]:
    """Each "Selected in" filter option's text, keyed by its value ("" for All respondents)."""
    select = re.search(r'<select id="round-filter".*?</select>', body, re.DOTALL)
    assert select is not None
    return dict(re.findall(r'<option value="([0-9a-f-]*)"[^>]*>(.*?)</option>', select.group(0)))


def _row_of(body: str, external_id: str) -> str:
    row = re.search(rf"<tr[^>]*>(?:(?!</tr>).)*{external_id}(?:(?!</tr>).)*</tr>", body, re.DOTALL)
    assert row is not None
    return row.group(0)


class TestRespondentsSelectedInRound:
    """Which selection picked each respondent: a column, a filter, and the export modal following it."""

    def test_each_row_names_the_round_it_was_selected_in(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        initial_id, replacement_id = _seed_rounds(fake_store, existing_assembly.id)

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents"))

        assert "Selected in" in body
        assert "Initial selection" in _row_of(body, "R-INIT-1")
        assert "Initial selection" in _row_of(body, "R-INIT-2")
        replacement_row = _row_of(body, "R-REPL-1")
        assert "Replacement selection (round 1)" in replacement_row
        assert f"current_selection={replacement_id}" in replacement_row
        pool_row = _row_of(body, "R-POOL-1")
        assert "—" in pool_row
        assert "current_selection=" not in pool_row
        assert initial_id

    def test_the_filter_lists_each_round_with_its_count(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        initial_id, replacement_id = _seed_rounds(fake_store, existing_assembly.id)

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents"))

        assert _round_options(body) == {
            "": "All respondents",
            str(initial_id): "Initial selection (2)",
            str(replacement_id): "Replacement selection (round 1) (1)",
        }

    def test_filtering_by_a_round_lists_only_those_it_selected(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _, replacement_id = _seed_rounds(fake_store, existing_assembly.id)

        body = _text(
            logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents?round={replacement_id}")
        )

        assert "R-REPL-1" in body
        assert "R-INIT-1" not in body
        assert "R-POOL-1" not in body
        assert re.search(rf'<option value="{replacement_id}" selected>', body)

    def test_the_round_and_status_filters_combine(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        initial_id, _ = _seed_rounds(fake_store, existing_assembly.id)

        body = _text(
            logged_in_admin.get(
                f"/backoffice/project/{existing_assembly.id}/respondents?round={initial_id}&status=CONFIRMED"
            )
        )

        assert "R-INIT-1" in body
        assert "R-INIT-2" not in body
        # Each filter carries the other's value, and so does the export.
        assert (
            f'data-navigate-base-url="/backoffice/project/{existing_assembly.id}/respondents?status=CONFIRMED"' in body
        )
        assert (
            f'data-navigate-base-url="/backoffice/project/{existing_assembly.id}/respondents?round={initial_id}"'
            in body
        )
        assert f"/respondents/export/modal?status=CONFIRMED&round={initial_id}" in body

    def test_a_round_that_is_not_an_id_matches_no_one(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_rounds(fake_store, existing_assembly.id)

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents?round=not-a-run"))

        assert "R-INIT-1" not in body
        assert "No respondents match the selected filters." in body

    def test_there_is_no_round_filter_before_anyone_is_selected(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_statuses(fake_store, existing_assembly.id, [RespondentStatus.POOL])

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents"))

        assert 'id="round-filter"' not in body


class TestBackofficeViewSingleRespondent:
    """The single-respondent page name-derivation, grouping, and not-found branches."""

    def test_view_respondent_requires_login(
        self, client: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Unauthenticated users are redirected to login."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R001", attributes={}, email="alice@example.com"
            )

        response = client.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 302
        assert "login" in response.location

    def test_view_respondent_not_found(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        """An unknown respondent flashes not-found and redirects."""
        response = logged_in_admin.get(
            f"/backoffice/project/{existing_assembly.id}/respondents/{uuid.uuid4()}",
            follow_redirects=False,
        )
        assert response.status_code == 302
        with logged_in_admin.session_transaction() as session:
            flash_messages = [msg[1] for msg in session.get("_flashes", [])]
        assert any("Respondent not found" in msg for msg in flash_messages)

    def test_view_respondent_shows_generated_name_from_attributes(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The h1/title use the generated name from name attributes."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R001",
                attributes={"first_name": "Sarah", "last_name": "Jones"},
                email="sarah@example.com",
            )
            uow.assemblies.get(existing_assembly.id).respondents = [respondent]
            uow.commit()

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 200
        assert b"Sarah Jones" in response.data
        assert b"R001" in response.data

    def test_view_respondent_falls_back_to_email_local_part(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """With no name attributes the h1 uses the email local-part."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R001",
                attributes={},
                email="sarah.jones@example.com",
            )

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 200
        assert b"sarah.jones" in response.data

    def test_view_respondent_renders_sections_at_the_headings_after_csv_import(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The questions list's headings section the record; questions before the first go under Answers."""
        csv_content = (
            "external_id,first_name,last_name,gender,postcode,custom_notes\n"
            "R001,Alice,Jones,Female,SW1A 1AA,extra-info\n"
        )
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(uow, admin_user.id, existing_assembly.id, csv_content)
            last_name = uow.respondent_field_definitions.get_by_assembly_and_key(existing_assembly.id, "last_name")
            add_content_block(
                uow, admin_user.id, existing_assembly.id, heading="About you", after=form_item_ref(last_name)
            )
            respondent = uow.respondents.get_by_external_id(existing_assembly.id, "R001")
            assert respondent is not None
            respondent_id = respondent.id

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}")
        assert response.status_code == 200
        body = response.data
        assert b"R001" in body
        assert b"background-color: var(--color-subtle-background-panels)" in body
        assert b">Pool</strong>" in body
        assert body.index(b"Answers") < body.index(b"Alice") < body.index(b"About you") < body.index(b"Female")
        assert b"Name and contact" not in body
        assert b"Alice" in body
        assert b"Jones" in body
        assert b"Female" in body
        assert b"SW1A 1AA" in body
        assert b"extra-info" in body
        assert b"Activity" in body
        assert b"<details" in body

    def test_view_respondent_shows_the_derived_value(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A derived field renders its computed value from the respondent's attributes."""
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(
                uow,
                admin_user.id,
                existing_assembly.id,
                "external_id,year_of_birth\nR001,1990\n",
                replace_existing=True,
            )
            schema = get_schema(uow, admin_user.id, existing_assembly.id)
            source = next(f for f in schema if f.field_key == "year_of_birth")
            update_field(uow, admin_user.id, existing_assembly.id, source.id, field_type=FieldType.INTEGER)
            create_derived_field(
                uow,
                admin_user.id,
                existing_assembly.id,
                field_key="age bracket",
                label="Age bracket",
                source_field_key="year_of_birth",
                rule=AgeBracketRule(
                    as_of_date=date(2026, 6, 1),
                    brackets=(AgeBracket(16, "16-29"), AgeBracket(30, "30-59"), AgeBracket(60, "60+")),
                ),
            )
            respondent = uow.respondents.get_by_assembly_id(existing_assembly.id)[0]

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 200
        body = response.data
        assert b"Age bracket" in body
        assert b"30-59" in body  # born 1990, as of 2026 -> age 36
        assert b"derivation not yet implemented" not in body

    def test_view_respondent_shows_a_date_field_as_a_readable_date(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(
                uow,
                admin_user.id,
                existing_assembly.id,
                "external_id,date_of_birth\nR001,1985-07-03\n",
                replace_existing=True,
            )
            schema = get_schema(uow, admin_user.id, existing_assembly.id)
            source = next(f for f in schema if f.field_key == "date_of_birth")
            update_field(uow, admin_user.id, existing_assembly.id, source.id, field_type=FieldType.DATE)
            respondent = uow.respondents.get_by_assembly_id(existing_assembly.id)[0]

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        # Formatted for the locale ("July 3, 1985" in en), never the stored ISO string.
        assert "July" in body
        assert "1985-07-03" not in body

    def test_view_respondent_wrong_assembly(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A respondent in a different assembly flashes not-found."""
        with FakeUnitOfWork(store=fake_store) as uow:
            other_assembly = create_assembly(
                uow=uow,
                title="Other Assembly",
                created_by_user_id=admin_user.id,
                question="Other?",
                first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
            )
            other_id = other_assembly.id
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(uow, admin_user.id, other_id, external_id="R-OTHER", attributes={})

        response = logged_in_admin.get(
            f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}",
            follow_redirects=False,
        )
        assert response.status_code == 302
        with logged_in_admin.session_transaction() as session:
            flash_messages = [msg[1] for msg in session.get("_flashes", [])]
        assert any("Respondent not found" in msg for msg in flash_messages)


class TestViewRespondentDeletionUI:
    """The delete form and DELETED banner on the single-respondent page."""

    def test_admin_sees_delete_form(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Admins see the delete-personal-data form."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R-DEL", attributes={}, email="x@example.com"
            )

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 200
        assert b"Delete personal data" in response.data

    def test_deleted_respondent_shows_banner_and_comment_list(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A DELETED respondent shows the banner and comment, and hides the form."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-DEAD",
                attributes={"Gender": "Female"},
                email="x@example.com",
            )
        with FakeUnitOfWork(store=fake_store) as uow:
            delete_respondent(uow, admin_user.id, existing_assembly.id, respondent.id, comment="gdpr")

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        assert response.status_code == 200
        assert b"Personal data deleted" in response.data
        assert b"gdpr" in response.data
        assert b"Confirm delete" not in response.data

    def test_the_deleted_banner_is_information_not_an_error(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The banner records a deletion that was asked for and done; nothing went wrong, so it is not red."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R-GONE", attributes={}, email="x@example.com"
            )
        with FakeUnitOfWork(store=fake_store) as uow:
            delete_respondent(uow, admin_user.id, existing_assembly.id, respondent.id, comment="gdpr")

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{respondent.id}")
        banner = re.search(r"<div\b([^>]*)>\s*<strong>Personal data deleted</strong>", response.data.decode())
        assert banner is not None
        assert "var(--color-info-background)" in banner.group(1)
        assert "var(--color-info-border)" in banner.group(1)
        assert "red-" not in banner.group(1)
        assert "--color-error" not in banner.group(1)


class TestDeleteRespondentRoute:
    """POST /backoffice/project/<id>/respondents/<id>/delete branches."""

    def _delete_url(self, assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> str:
        return f"/backoffice/project/{assembly_id}/respondents/{respondent_id}/delete"

    def test_missing_comment_rejected(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A blank comment is rejected and the respondent stays in POOL."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R-KEEP", attributes={}, email="keep@example.com"
            )

        response = logged_in_admin.post(
            self._delete_url(existing_assembly.id, respondent.id),
            data={"comment": ""},
            follow_redirects=False,
        )
        assert response.status_code == 302

        with FakeUnitOfWork(store=fake_store) as uow:
            reloaded = uow.respondents.get(respondent.id)
            assert reloaded is not None
            assert reloaded.selection_status == RespondentStatus.POOL
            assert reloaded.email == "keep@example.com"
            assert all(c.action.value != "DELETE" for c in reloaded.comments)

        with logged_in_admin.session_transaction() as session:
            flash_messages = [msg[1] for msg in session.get("_flashes", [])]
        assert any("comment is required" in msg.lower() for msg in flash_messages)

    def test_requires_login(
        self, client: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Unauthenticated delete is redirected to login."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R-NOLOGIN", attributes={}
            )

        response = client.post(
            self._delete_url(existing_assembly.id, respondent.id),
            data={"comment": "gdpr"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert "login" in response.location

    def test_respondent_in_other_assembly(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Deleting a respondent from another assembly flashes not-found."""
        with FakeUnitOfWork(store=fake_store) as uow:
            other_assembly = create_assembly(
                uow=uow,
                title="Other Assembly",
                created_by_user_id=admin_user.id,
                question="Other?",
                first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
            )
            other_id = other_assembly.id
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(uow, admin_user.id, other_id, external_id="R-OTHER", attributes={})

        response = logged_in_admin.post(
            self._delete_url(existing_assembly.id, respondent.id),
            data={"comment": "gdpr"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        with logged_in_admin.session_transaction() as session:
            flash_messages = [msg[1] for msg in session.get("_flashes", [])]
        assert any("Respondent not found" in msg for msg in flash_messages)


def _status_menu_items(body: str) -> list[tuple[str, str]]:
    """The Change status menu's items as (status value, label), in order; empty when there is no menu."""
    menu = re.search(r'<div[^>]*id="change-status-menu".*?</div>\s*</div>', body, re.DOTALL)
    if menu is None:
        return []
    items = re.findall(
        r'<button[^>]*role="menuitem"[^>]*x-on:click="pick\(\'(\w+)\'\)"[^>]*>.*?<span[^>]*>([^<]+)</span>\s*</span>',
        menu.group(0),
        re.DOTALL,
    )
    return [(value, label.strip()) for value, label in items]


def _selection_status_block(body: str) -> str:
    block = re.search(r'<details id="selection-status-details".*?</details>', body, re.DOTALL)
    assert block is not None
    return block.group(0)


class TestSelectionStatusTransition:
    """Transition button render + POST validation branches."""

    def _transition_url(self, assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> str:
        return f"/backoffice/project/{assembly_id}/respondents/{respondent_id}/transition-status"

    def _view_url(self, assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> str:
        return f"/backoffice/project/{assembly_id}/respondents/{respondent_id}"

    def test_view_page_shows_buttons_for_each_allowed_transition(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """An active status shows its allowed transition buttons."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-T1",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        response = logged_in_admin.get(self._view_url(existing_assembly.id, resp.id))
        assert response.status_code == 200
        assert b"CONFIRMED" in response.data
        assert b"WITHDRAWN" in response.data

    def test_view_page_offers_test_submission_from_pool(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A pool respondent can be marked as a test submission, with a readable label."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-T6",
                attributes={},
                selection_status=RespondentStatus.POOL,
            )

        response = logged_in_admin.get(self._view_url(existing_assembly.id, resp.id))
        assert response.status_code == 200
        assert b'name="new_status" value="TEST_SUBMISSION"' in response.data
        assert ("TEST_SUBMISSION", "Test submission") in _status_menu_items(_text(response))
        assert b"Test_Submission" not in response.data

    def test_view_page_labels_a_test_submission_and_offers_only_pool(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A test submission shows its readable label and can only move to the pool."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-T7",
                attributes={},
                selection_status=RespondentStatus.TEST_SUBMISSION,
            )

        response = logged_in_admin.get(self._view_url(existing_assembly.id, resp.id))
        assert response.status_code == 200
        assert b"Test submission" in response.data
        assert b"Test_Submission" not in response.data
        assert _status_menu_items(_text(response)) == [("POOL", "Pool")]

    def test_view_page_hides_buttons_on_terminal_status(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A DELETED (terminal) status renders no transition buttons."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-T2",
                attributes={},
                selection_status=RespondentStatus.DELETED,
            )

        response = logged_in_admin.get(self._view_url(existing_assembly.id, resp.id))
        assert response.status_code == 200
        assert b"Change status" not in response.data
        assert _status_menu_items(_text(response)) == []

    def test_post_blank_comment_rejected(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A blank comment leaves the status unchanged."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-T4",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        response = logged_in_admin.post(
            self._transition_url(existing_assembly.id, resp.id),
            data={"new_status": RespondentStatus.CONFIRMED.value, "comment": ""},
            follow_redirects=False,
        )
        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp.id).selection_status == RespondentStatus.SELECTED

    def test_post_illegal_transition_rejected(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """An illegal transition (into DELETED) leaves the status unchanged."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-T5",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        response = logged_in_admin.post(
            self._transition_url(existing_assembly.id, resp.id),
            data={"new_status": RespondentStatus.DELETED.value, "comment": "try"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp.id).selection_status == RespondentStatus.SELECTED


class TestSelectionStatusBlock:
    """The Selection status block: the status badge, the round that picked them, the Change status menu."""

    def _respondent_id(self, fake_store: FakeStore, assembly_id: uuid.UUID, external_id: str) -> uuid.UUID:
        with FakeUnitOfWork(store=fake_store) as uow:
            return next(r.id for r in uow.respondents.get_by_assembly_id(assembly_id) if r.external_id == external_id)

    def _block(self, client: FlaskClient, assembly_id: uuid.UUID, respondent_id: uuid.UUID, edit: bool = False) -> str:
        url = f"/backoffice/project/{assembly_id}/respondents/{respondent_id}" + ("/edit" if edit else "")
        response = client.get(url)
        assert response.status_code == 200
        return _selection_status_block(_text(response))

    @pytest.mark.parametrize(
        ("external_id", "round_name"),
        [
            ("R-INIT-1", "Initial selection"),
            ("R-INIT-2", "Initial selection"),
            ("R-REPL-1", "Replacement selection (round 1)"),
        ],
    )
    def test_names_the_round_that_picked_the_respondent(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore, external_id, round_name
    ) -> None:
        """Confirmed, withdrawn and selected people all came from a round, and the page says which."""
        _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._respondent_id(fake_store, existing_assembly.id, external_id)

        block = self._block(logged_in_admin, existing_assembly.id, respondent_id)

        assert "Selected in:" in block
        assert round_name in block
        assert "Selection run ID" not in block

    def test_the_round_links_to_its_run(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        """The same link as the round in the Respondents table: the selection page, opened at that run."""
        _, replacement_id = _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._respondent_id(fake_store, existing_assembly.id, "R-REPL-1")

        block = self._block(logged_in_admin, existing_assembly.id, respondent_id)

        assert re.search(
            rf'<a href="[^"]*current_selection={replacement_id}[^"]*"[^>]*>\s*Replacement selection \(round 1\)\s*</a>',
            block,
        )

    def test_an_unknown_run_still_links(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        missing_run = uuid.uuid4()
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = Respondent(
                assembly_id=existing_assembly.id,
                external_id="R-LOST",
                selection_status=RespondentStatus.SELECTED,
                selection_run_id=missing_run,
            )
            uow.respondents.add(respondent)
            uow.commit()
            respondent_id = respondent.id

        block = self._block(logged_in_admin, existing_assembly.id, respondent_id)

        assert re.search(
            rf'<a href="[^"]*current_selection={missing_run}[^"]*"[^>]*>\s*Unknown selection\s*</a>', block
        )

    def test_the_edit_page_names_the_round_too(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _, replacement_id = _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._respondent_id(fake_store, existing_assembly.id, "R-REPL-1")

        block = self._block(logged_in_admin, existing_assembly.id, respondent_id, edit=True)

        assert "Selected in:" in block
        assert re.search(
            rf'<a href="[^"]*current_selection={replacement_id}[^"]*"[^>]*>\s*Replacement selection \(round 1\)\s*</a>',
            block,
        )

    def test_no_round_for_someone_in_the_pool(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, fake_store: FakeStore
    ) -> None:
        _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._respondent_id(fake_store, existing_assembly.id, "R-POOL-1")

        assert "Selected in:" not in self._block(logged_in_admin, existing_assembly.id, respondent_id)

    def test_no_round_for_someone_picked_by_hand(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A status set by hand out of the pool records no run, so no round is named."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-HAND",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        block = self._block(logged_in_admin, existing_assembly.id, resp.id)

        assert "Selected in:" not in block

    @pytest.mark.parametrize(
        ("status", "colour_token"),
        [
            (RespondentStatus.SELECTED, "--color-warning"),
            (RespondentStatus.CONFIRMED, "--color-success"),
            (RespondentStatus.WITHDRAWN, "--color-error"),
        ],
    )
    def test_the_status_is_a_dot_badge_in_the_design_colours(
        self,
        logged_in_admin: FlaskClient,
        existing_assembly: Assembly,
        admin_user,
        fake_store: FakeStore,
        status,
        colour_token,
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R-BADGE", attributes={}, selection_status=status
            )

        block = self._block(logged_in_admin, existing_assembly.id, resp.id)

        status_row = re.search(r"Status:</dt>\s*<dd>(.*?)</dd>", block, re.DOTALL)
        assert status_row is not None
        assert colour_token in status_row.group(1)
        assert "rounded-full" in status_row.group(1)  # the dot

    def test_the_menu_offers_the_allowed_moves_with_their_dots(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-MENU",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{resp.id}"))

        assert _status_menu_items(body) == [("POOL", "Pool"), ("CONFIRMED", "Confirmed"), ("WITHDRAWN", "Withdrawn")]
        menu = re.search(r'id="change-status-menu".*?</div>\s*</div>', body, re.DOTALL)
        assert menu is not None
        assert "var(--color-success-400)" in menu.group(0)
        assert "var(--color-error-400)" in menu.group(0)
        assert 'aria-haspopup="menu"' in body
        assert "menu--right" in menu.group(0)
        # a reason form waits behind each item
        for value in ("POOL", "CONFIRMED", "WITHDRAWN"):
            assert f'id="transition-comment-{value}"' in body

    def test_a_reader_sees_the_status_but_no_menu(
        self, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, regular_user.id, existing_assembly.id, AssemblyRole.READ_ONLY)
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-READ",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        response = logged_in_user.get(f"/backoffice/project/{existing_assembly.id}/respondents/{resp.id}")

        assert response.status_code == 200
        body = _text(response)
        assert "Selected" in _selection_status_block(body)
        assert "Change status" not in body
        assert "transition-comment-" not in body

    def test_every_section_folds_under_a_chevron(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-FOLD",
                attributes={},
                selection_status=RespondentStatus.SELECTED,
            )

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{resp.id}"))

        summaries = re.findall(r"<summary[^>]*>.*?</summary>", body, re.DOTALL)
        assert summaries
        assert all("collapsible-summary__chevron" in s for s in summaries)
        assert "Selection status" in summaries[0]

    @pytest.mark.parametrize("edit", [False, True])
    def test_selection_status_is_a_heading(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore, edit
    ) -> None:
        """Folding the section must not take it out of the heading outline, on the view page or the edit page."""
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-HEAD",
                attributes={},
                selection_status=RespondentStatus.POOL,
            )

        block = self._block(logged_in_admin, existing_assembly.id, resp.id, edit=edit)

        assert re.search(r"<summary[^>]*>.*?<h2>\s*Selection status\s*</h2>.*?</summary>", block, re.DOTALL)

    def test_every_section_title_is_a_heading(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            resp = create_respondent(
                uow,
                admin_user.id,
                existing_assembly.id,
                external_id="R-HEADS",
                attributes={},
                selection_status=RespondentStatus.POOL,
            )

        body = _text(logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents/{resp.id}"))

        summaries = re.findall(r"<summary[^>]*>.*?</summary>", body, re.DOTALL)
        headings = [re.search(r"<h2>\s*(.*?)\s*</h2>", s, re.DOTALL) for s in summaries]
        assert summaries
        assert all(headings)
        assert {"Selection status", "Activity"} <= {h.group(1) for h in headings if h}


class TestEditRespondentPage:
    """GET/POST edit form and validation branches."""

    def _edit_url(self, assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> str:
        return f"/backoffice/project/{assembly_id}/respondents/{respondent_id}/edit"

    def _view_url(self, assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> str:
        return f"/backoffice/project/{assembly_id}/respondents/{respondent_id}"

    def _make_respondent(self, uow, admin_user_id, assembly_id, **kwargs):
        initialise_empty_schema(uow, admin_user_id, assembly_id)
        return create_respondent(
            uow,
            admin_user_id,
            assembly_id,
            external_id=kwargs.pop("external_id", "R-EDIT"),
            attributes=kwargs.pop("attributes", {"note": "original"}),
            email=kwargs.pop("email", "r@example.com"),
            **kwargs,
        )

    def test_derived_field_shows_recalculation_note_instead_of_an_input(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A derived field is not editable: the form shows its label and a will-recalculate note."""
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(
                uow,
                admin_user.id,
                existing_assembly.id,
                "external_id,year_of_birth\nR001,1990\n",
                replace_existing=True,
            )
            schema = get_schema(uow, admin_user.id, existing_assembly.id)
            source = next(f for f in schema if f.field_key == "year_of_birth")
            update_field(uow, admin_user.id, existing_assembly.id, source.id, field_type=FieldType.INTEGER)
            create_derived_field(
                uow,
                admin_user.id,
                existing_assembly.id,
                field_key="age bracket",
                label="Age bracket",
                source_field_key="year_of_birth",
                rule=AgeBracketRule(
                    as_of_date=date(2026, 6, 1),
                    brackets=(AgeBracket(16, "16-29"), AgeBracket(30, "30-59"), AgeBracket(60, "60+")),
                ),
            )
            resp_id = uow.respondents.get_by_assembly_id(existing_assembly.id)[0].id

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id))
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "Age bracket" in body
        assert "Computed from year_of_birth" in body
        assert "recalculated when saved" in body
        # No editable control for the derived value — and no stale value shown at all.
        assert 'name="attr_age bracket"' not in body
        assert "30-59" not in body

    def test_get_renders_form_grouped_by_schema(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The edit form renders schema-grouped fields and the status form."""
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(
                uow,
                admin_user.id,
                existing_assembly.id,
                "external_id,first_name,note\nR1,Alice,orig\n",
                replace_existing=True,
            )
            resp = next(iter(uow.respondents.get_by_assembly_id(existing_assembly.id)))
            resp_id = resp.id

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id))
        assert response.status_code == 200
        assert b"Edit respondent" in response.data
        assert b"Change note" in response.data
        assert b"first_name" in response.data or b"First name" in response.data
        assert b"Selection status" in response.data
        assert b"Change status" in response.data

    def _make_respondent_with_date_of_birth(self, fake_store: FakeStore, admin_user, assembly_id, date_of_birth):
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(
                uow,
                admin_user.id,
                assembly_id,
                f"external_id,date_of_birth\nR001,{date_of_birth}\n",
                replace_existing=True,
            )
            schema = get_schema(uow, admin_user.id, assembly_id)
            source = next(f for f in schema if f.field_key == "date_of_birth")
            update_field(uow, admin_user.id, assembly_id, source.id, field_type=FieldType.DATE)
            return uow.respondents.get_by_assembly_id(assembly_id)[0].id

    def test_date_field_renders_day_month_and_year_inputs(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        resp_id = self._make_respondent_with_date_of_birth(fake_store, admin_user, existing_assembly.id, "1985-07-03")

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id))
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'name="attr_date_of_birth-day"' in body
        assert 'name="attr_date_of_birth-month"' in body
        assert 'name="attr_date_of_birth-year"' in body
        assert 'value="1985"' in body
        assert 'name="attr_date_of_birth"' not in body

    def test_post_date_parts_saves_an_iso_date(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        resp_id = self._make_respondent_with_date_of_birth(fake_store, admin_user, existing_assembly.id, "1985-07-03")

        response = logged_in_admin.post(
            self._edit_url(existing_assembly.id, resp_id),
            data={
                "attr_date_of_birth-day": "15",
                "attr_date_of_birth-month": "6",
                "attr_date_of_birth-year": "1990",
                "comment": "corrected date of birth",
            },
            follow_redirects=False,
        )
        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp_id).attributes["date_of_birth"] == "1990-06-15"

    def test_post_invalid_date_rerenders_with_the_error_and_saves_nothing(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        resp_id = self._make_respondent_with_date_of_birth(fake_store, admin_user, existing_assembly.id, "1985-07-03")

        response = logged_in_admin.post(
            self._edit_url(existing_assembly.id, resp_id),
            data={
                "attr_date_of_birth-day": "31",
                "attr_date_of_birth-month": "2",
                "attr_date_of_birth-year": "1990",
                "comment": "corrected date of birth",
            },
            follow_redirects=False,
        )
        assert response.status_code == 422
        body = response.get_data(as_text=True)
        assert "Please enter a valid date" in body
        assert 'href="#attr_date_of_birth-day"' in body
        assert 'value="31"' in body
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp_id).attributes["date_of_birth"] == "1985-07-03"

    def test_get_with_uninitialised_schema_shows_init_prompt(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """With no schema the form is replaced by a Fields-tab prompt."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = create_respondent(
                uow, admin_user.id, existing_assembly.id, external_id="R-NOSCHEMA", attributes={}
            )
            resp_id = respondent.id

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id))
        assert response.status_code == 200
        assert b"This project has no respondent fields configured yet." in response.data
        assert f"/project/{existing_assembly.id}/respondent-schema".encode() in response.data
        assert b"Save changes" not in response.data
        assert b"Change note" not in response.data

    def test_post_blank_comment_rerenders_with_error(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A blank comment re-renders the form and leaves the email unchanged."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = self._make_respondent(uow, admin_user.id, existing_assembly.id)
            resp_id = respondent.id

        response = logged_in_admin.post(
            self._edit_url(existing_assembly.id, resp_id),
            data={"email": "other@example.com", "comment": ""},
            follow_redirects=False,
        )
        assert response.status_code == 422
        body = response.get_data(as_text=True)
        assert "There is a problem" in body
        assert 'href="#comment"' in body
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp_id).email == "r@example.com"

    def test_refused_for_deleted_respondent(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Editing a DELETED respondent redirects to the view page."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = self._make_respondent(uow, admin_user.id, existing_assembly.id)
            resp_id = respondent.id
        with FakeUnitOfWork(store=fake_store) as uow:
            delete_respondent(uow, admin_user.id, existing_assembly.id, resp_id, comment="gdpr")

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id), follow_redirects=False)
        assert response.status_code == 302
        assert self._view_url(existing_assembly.id, resp_id) in response.location

    def test_view_page_shows_edit_button(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The view page links to the edit form."""
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = self._make_respondent(uow, admin_user.id, existing_assembly.id)
            resp_id = respondent.id

        response = logged_in_admin.get(self._view_url(existing_assembly.id, resp_id))
        assert response.status_code == 200
        assert b"/edit" in response.data

    def test_list_page_shows_edit_link_for_each_row(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The list page shows an edit link per row."""
        with FakeUnitOfWork(store=fake_store) as uow:
            self._make_respondent(uow, admin_user.id, existing_assembly.id)

        response = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/respondents")
        assert response.status_code == 200
        assert b"Edit" in response.data

    def _make_respondent_with_bool_attribute(self, fake_store: FakeStore, admin_user, assembly_id, stored_value):
        """A respondent whose BOOL attribute holds `stored_value` - the registration form stores a real bool."""
        with FakeUnitOfWork(store=fake_store) as uow:
            import_respondents_from_csv(
                uow, admin_user.id, assembly_id, "external_id,attending\nR001,placeholder\n", replace_existing=True
            )
            schema = get_schema(uow, admin_user.id, assembly_id)
            source = next(f for f in schema if f.field_key == "attending")
            update_field(uow, admin_user.id, assembly_id, source.id, field_type=FieldType.BOOL)
            respondent = uow.respondents.get_by_assembly_id(assembly_id)[0]
            respondent.attributes = {**respondent.attributes, "attending": stored_value}
            uow.commit()
            return respondent.id

    def test_bool_attribute_stored_as_json_true_is_preselected(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        resp_id = self._make_respondent_with_bool_attribute(fake_store, admin_user, existing_assembly.id, True)

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id))
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        checked = re.findall(r'<input[^>]*name="attr_attending"[^>]*value="(\w*)"[^>]*\bchecked\b', body)
        assert checked == ["true"]

    def test_bool_attribute_stored_as_json_true_saves_without_being_touched(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Submitting the form as rendered - the radio already set - saves."""
        resp_id = self._make_respondent_with_bool_attribute(fake_store, admin_user, existing_assembly.id, True)

        response = logged_in_admin.post(
            self._edit_url(existing_assembly.id, resp_id),
            data={"attr_attending": "true", "comment": "no real change"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp_id).attributes["attending"] == "true"

    def test_post_with_unanswered_bool_shows_error_summary_and_field_error(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        resp_id = self._make_respondent_with_bool_attribute(fake_store, admin_user, existing_assembly.id, "")

        response = logged_in_admin.post(
            self._edit_url(existing_assembly.id, resp_id),
            data={"comment": "forgot the radio"},
            follow_redirects=False,
        )
        assert response.status_code == 422
        body = response.get_data(as_text=True)
        # A summary at the top of the page, linking to the field
        assert "There is a problem" in body
        assert body.index("There is a problem") < body.index("Selection status")
        assert 'href="#attr_attending_1"' in body
        # The error is rendered by the radio group, tied to its fieldset
        assert 'id="attr_attending-error"' in body
        assert 'aria-describedby="attr_attending-error"' in body
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(resp_id).attributes["attending"] == ""

    def test_valid_get_shows_no_error_summary(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        resp_id = self._make_respondent_with_bool_attribute(fake_store, admin_user, existing_assembly.id, True)

        response = logged_in_admin.get(self._edit_url(existing_assembly.id, resp_id))
        assert "There is a problem" not in response.get_data(as_text=True)


class TestActivitySelectionEntries:
    """The Activity table names the round a selection picked the respondent in, as one link to the run."""

    def _activity(self, client: FlaskClient, assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> str:
        response = client.get(f"/backoffice/project/{assembly_id}/respondents/{respondent_id}")
        assert response.status_code == 200
        activity = re.search(r"<details[^>]*>\s*<summary[^>]*>.*?Activity.*?</details>", _text(response), re.DOTALL)
        assert activity is not None
        return activity.group(0)

    def _with_comments(
        self, fake_store: FakeStore, assembly_id: uuid.UUID, author_id: uuid.UUID, comments
    ) -> uuid.UUID:
        with FakeUnitOfWork(store=fake_store) as uow:
            respondent = next(r for r in uow.respondents.get_by_assembly_id(assembly_id) if r.external_id == "R-REPL-1")
            for text, action, run_id in comments:
                respondent.add_comment(text, author_id, action=action, selection_run_id=run_id)
            uow.commit()
            return respondent.id

    def test_a_selection_names_its_round_as_a_link(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        initial_id, _ = _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._with_comments(
            fake_store,
            existing_assembly.id,
            admin_user.id,
            [(GENERATED_SELECTION_COMMENT, RespondentAction.SELECT, initial_id)],
        )

        activity = self._activity(logged_in_admin, existing_assembly.id, respondent_id)

        assert re.search(
            rf'Selected in\s*<a href="[^"]*current_selection={initial_id}[^"]*"[^>]*>Initial selection</a>', activity
        )

    def test_a_selection_by_a_run_missing_from_the_history_still_links(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        missing_run = uuid.uuid4()
        _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._with_comments(
            fake_store,
            existing_assembly.id,
            admin_user.id,
            [(GENERATED_SELECTION_COMMENT, RespondentAction.SELECT, missing_run)],
        )

        activity = self._activity(logged_in_admin, existing_assembly.id, respondent_id)

        assert re.search(
            rf'Selected in\s*<a href="[^"]*current_selection={missing_run}[^"]*"[^>]*>Unknown selection</a>', activity
        )

    def test_hungarian_puts_the_round_after_a_colon(
        self, app, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """The round's name is a link, so no case ending can go on it: Hungarian reads "Kiválasztva: <round>".

        LANGUAGES is set because tests/conftest.py leaves the suite on config.py's default languages, which
        leave out "hu". Needs the compiled catalogues (`just translate-compile`).
        """
        app.config["LANGUAGES"] = ["en", "hu"]
        initial_id, _ = _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._with_comments(
            fake_store,
            existing_assembly.id,
            admin_user.id,
            [(GENERATED_SELECTION_COMMENT, RespondentAction.SELECT, initial_id)],
        )

        response = logged_in_admin.get(
            f"/backoffice/project/{existing_assembly.id}/respondents/{respondent_id}",
            headers=[("Accept-Language", "hu")],
        )

        body = _text(response)
        assert re.search(rf'Kiválasztva:\s*<a href="[^"]*current_selection={initial_id}[^"]*"[^>]*>', body)
        assert "Állapot módosítása" in body

    def test_selections_generated_comment_is_not_repeated(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """Selection stores the same English sentence on everyone it picks; the action already says it."""
        initial_id, _ = _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._with_comments(
            fake_store,
            existing_assembly.id,
            admin_user.id,
            [(GENERATED_SELECTION_COMMENT, RespondentAction.SELECT, initial_id)],
        )

        activity = self._activity(logged_in_admin, existing_assembly.id, respondent_id)

        assert GENERATED_SELECTION_COMMENT not in activity

    def test_any_other_comment_on_a_selection_is_kept(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        initial_id, _ = _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._with_comments(
            fake_store,
            existing_assembly.id,
            admin_user.id,
            [("Picked after a phone call", RespondentAction.SELECT, initial_id)],
        )

        assert "Picked after a phone call" in self._activity(logged_in_admin, existing_assembly.id, respondent_id)

    def test_a_reset_keeps_its_own_link(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly, admin_user, fake_store: FakeStore
    ) -> None:
        """A reset's run is the reset itself, so its entry is not named after a round."""
        reset_run = uuid.uuid4()
        _seed_rounds(fake_store, existing_assembly.id)
        respondent_id = self._with_comments(
            fake_store,
            existing_assembly.id,
            admin_user.id,
            [("Status: SELECTED → POOL. Reset all to pool", RespondentAction.RESET, reset_run)],
        )

        activity = self._activity(logged_in_admin, existing_assembly.id, respondent_id)

        assert re.search(rf'<a href="[^"]*current_selection={reset_run}[^"]*"[^>]*>Reset to pool</a>', activity)
        assert "Reset all to pool" in activity
