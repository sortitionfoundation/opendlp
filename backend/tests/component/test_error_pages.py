# ABOUTME: Component tests for the error pages - 400 (an expired form), 403, 404, 413 and 500 - on the OpenDLP design system
# ABOUTME: Each renders on the public layout with its status, its illustration and its actions, and the 500 page needs no database

import re

import pytest
from flask import Flask, render_template, request
from flask.testing import FlaskClient
from flask_login import login_user

from opendlp.domain.users import User
from opendlp.entrypoints.flask_app import create_app
from tests.fakes import FakeStore, FakeUnitOfWork

ERROR_PAGES = ["400", "403", "404", "413", "500"]
# The pages offering Help and support, and how it is drawn: beside the 404's
# primary way on it is secondary, and elsewhere it is the page's only action.
HELP_AND_SUPPORT_VARIANTS = {"400": "primary", "403": "primary", "404": "secondary", "500": "primary"}
HELP_SITE_HOME = "https://docs.democraticlottery.org/help/"

YOUR_PROJECTS_BUTTON = re.compile(r'<a href="/backoffice/dashboard"\s+role="button"[^>]*>\s*<span>Your projects</span>')
HOME_PAGE_BUTTON = re.compile(r'<a href="/"\s+role="button"[^>]*>\s*<span>Go to the home page</span>')
HELP_AND_SUPPORT_BUTTON = re.compile(
    r'<a href="(?P<href>[^"]+)"\s+role="button"\s+class="btn btn--(?P<variant>\w+)"[^>]*>\s*<span>Help and support</span>'
)
GO_BACK_BUTTON = re.compile(r'<a href="(?P<href>[^"]+)"\s+role="button"[^>]*>\s*<span>Go back</span>')
SUPPORT_LINK = re.compile(r'<a href="mailto:[^"]+@[^"]+"[^>]*>contact support</a>')


def _title(body: str) -> str:
    match = re.search(r"<title>\s*(.*?)\s*- OpenDLP</title>", body, re.DOTALL)
    assert match is not None, "page has no title"
    return match.group(1)


def _assert_on_the_public_layout(body: str) -> None:
    """The page is on the design system's public layout, with nothing of GOV.UK Frontend."""
    assert "govuk-" not in body
    assert "css/application.css" not in body
    assert "backoffice/dist/main.css" in body
    assert 'id="main-content"' in body


def _sign_in(client: FlaskClient, user: User) -> None:
    with client.session_transaction() as session:
        session["_user_id"] = user.get_id()
        session["_fresh"] = True


class TestEachStatusRendersItsPage:
    def test_a_missing_page_gets_the_404_page(self, client: FlaskClient) -> None:
        response = client.get("/no-such-page")

        assert response.status_code == 404
        body = response.get_data(as_text=True)
        assert _title(body) == "Page not found"
        assert "Check that the web address is correct." in body
        _assert_on_the_public_layout(body)

    def test_a_page_the_user_may_not_see_gets_the_403_page(self, logged_in_user: FlaskClient) -> None:
        response = logged_in_user.get("/admin/users")

        assert response.status_code == 403
        body = response.get_data(as_text=True)
        assert _title(body) == "You don't have access to this page"
        assert "ask your project administrator to check your role." in body
        _assert_on_the_public_layout(body)

    def test_an_upload_over_the_size_limit_gets_the_413_page(self, app: Flask, client: FlaskClient) -> None:
        app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024

        response = client.post("/auth/login", data={"email": "someone@example.com", "password": "x" * 4 * 1024 * 1024})

        assert response.status_code == 413
        body = response.get_data(as_text=True)
        assert _title(body) == "The file is too large"
        assert "Try again with a file smaller than 3 MB." in body
        _assert_on_the_public_layout(body)

    def test_a_form_with_an_expired_csrf_token_gets_the_expired_form_page(
        self, app: Flask, client: FlaskClient
    ) -> None:
        app.config["WTF_CSRF_ENABLED"] = True

        response = client.post("/auth/login", data={"email": "someone@example.com", "password": "x"})

        assert response.status_code == 400
        body = response.get_data(as_text=True)
        assert _title(body) == "The form expired"
        assert (
            "The form could not be submitted because it had been open too long or could not be verified "
            "for security reasons. Please go back, reload the page, and try again."
        ) in body
        _assert_on_the_public_layout(body)


def _render(app: Flask, code: str, user: User | None = None) -> str:
    """Render an error page as its handler would, signed in as user if given."""
    with app.test_request_context("/"):
        if user is not None:
            login_user(user)
        return render_template(f"errors/{code}.html", max_upload_mb=10, go_back_url="/")


@pytest.mark.parametrize("code", ERROR_PAGES)
class TestWhatEveryPageShows:
    def test_the_page_shows_its_own_illustration(self, app: Flask, code: str) -> None:
        body = _render(app, code)

        assert re.search(rf'<img src="/static/img/illustrations/error-{code}\.svg"\s+alt=""', body)

    def test_the_illustration_is_a_real_file(self, app: Flask, code: str) -> None:
        response = app.test_client().get(f"/static/img/illustrations/error-{code}.svg")

        assert response.status_code == 200
        assert response.get_data(as_text=True).lstrip().startswith("<svg")
        response.close()

    def test_help_and_support_goes_to_the_help_site(self, app: Flask, code: str) -> None:
        match = HELP_AND_SUPPORT_BUTTON.search(_render(app, code))

        if code not in HELP_AND_SUPPORT_VARIANTS:
            assert match is None
            return
        assert match is not None
        assert match["href"] == HELP_SITE_HOME
        assert match["variant"] == HELP_AND_SUPPORT_VARIANTS[code]

    def test_only_the_500_page_offers_the_support_address(self, app: Flask, code: str) -> None:
        assert bool(SUPPORT_LINK.search(_render(app, code))) == (code == "500")

    def test_only_the_404_page_offers_the_home_page_or_your_projects(
        self, app: Flask, regular_user: User, code: str
    ) -> None:
        signed_out = _render(app, code)
        signed_in = _render(app, code, regular_user)

        if code == "404":
            assert HOME_PAGE_BUTTON.search(signed_out)
            assert not YOUR_PROJECTS_BUTTON.search(signed_out)
            assert YOUR_PROJECTS_BUTTON.search(signed_in)
            assert not HOME_PAGE_BUTTON.search(signed_in)
        else:
            assert not HOME_PAGE_BUTTON.search(signed_out)
            assert not YOUR_PROJECTS_BUTTON.search(signed_in)


class TestTheFileTooLargePage:
    """The 413 handler names the limit that fired and offers the way back to the upload."""

    def _post_too_much(self, fake_store: FakeStore, referrer: str = "", user: User | None = None) -> str:
        """Post more than MAX_CONTENT_LENGTH to a route that reads its form, as an upload does."""
        app = create_app("testing_component", uow_factory=lambda: FakeUnitOfWork(store=fake_store))
        app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024

        @app.route("/upload", methods=["POST"])
        def upload() -> str:
            return str(len(request.form))

        client = app.test_client()
        if user is not None:
            _sign_in(client, user)
        headers = {"Referer": referrer} if referrer else {}
        response = client.post("/upload", data={"file": "x" * 2 * 1024 * 1024}, headers=headers)
        assert response.status_code == 413
        return response.get_data(as_text=True)

    def _go_back_href(self, body: str) -> str:
        match = GO_BACK_BUTTON.search(body)
        assert match is not None, "page has no Go back button"
        return match["href"]

    def test_go_back_returns_to_the_page_the_upload_came_from(self, fake_store: FakeStore) -> None:
        body = self._post_too_much(fake_store, referrer="http://localhost/backoffice/assembly/some-id/data")

        assert self._go_back_href(body) == "http://localhost/backoffice/assembly/some-id/data"

    def test_go_back_ignores_a_referrer_on_another_site(self, fake_store: FakeStore) -> None:
        body = self._post_too_much(fake_store, referrer="https://elsewhere.example/page")

        assert self._go_back_href(body) == "/"

    def test_without_a_referrer_go_back_goes_to_the_home_page(self, fake_store: FakeStore) -> None:
        body = self._post_too_much(fake_store)

        assert self._go_back_href(body) == "/"

    def test_without_a_referrer_a_signed_in_user_goes_back_to_your_projects(
        self, fake_store: FakeStore, regular_user: User
    ) -> None:
        body = self._post_too_much(fake_store, user=regular_user)

        assert self._go_back_href(body) == "/backoffice/dashboard"


def _app_with_a_failing_route(uow_factory) -> Flask:  # type: ignore[no-untyped-def]
    """An app whose /fails route raises, answered with the 500 page as in production.

    The testing config propagates exceptions to the test instead of handing them
    to the 500 handler, so that is switched off here.
    """
    app = create_app("testing_component", uow_factory=uow_factory)
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.route("/fails")
    def fails() -> str:
        raise RuntimeError("a deliberate failure")

    return app


def _database_down() -> FakeUnitOfWork:
    raise ConnectionError("the database is down")


class TestTheServerErrorPage:
    def test_a_failure_gets_the_500_page(self, fake_store: FakeStore) -> None:
        client = _app_with_a_failing_route(lambda: FakeUnitOfWork(store=fake_store)).test_client()

        response = client.get("/fails")

        assert response.status_code == 500
        body = response.get_data(as_text=True)
        assert _title(body) == "Sorry, something went wrong"
        assert "The problem is on our end, not yours." in body
        assert SUPPORT_LINK.search(body)
        assert HELP_AND_SUPPORT_BUTTON.search(body)
        _assert_on_the_public_layout(body)

    def test_the_page_renders_when_the_database_is_down(self, regular_user: User) -> None:
        """Signed in, the user is loaded from the database - which here is what failed.

        render_template() would load the user again for the page, fail the same
        way, and leave the visitor with the server's bare error. The page renders
        instead.
        """
        client = _app_with_a_failing_route(_database_down).test_client()
        _sign_in(client, regular_user)

        response = client.get("/backoffice/dashboard")

        assert response.status_code == 500
        body = response.get_data(as_text=True)
        assert _title(body) == "Sorry, something went wrong"
        assert HELP_AND_SUPPORT_BUTTON.search(body)
        _assert_on_the_public_layout(body)

    def test_a_flashed_message_still_shows(self, fake_store: FakeStore) -> None:
        """Routes that answer a failure with the 500 page may flash what failed first."""
        app = _app_with_a_failing_route(lambda: FakeUnitOfWork(store=fake_store))
        client = app.test_client()
        with client.session_transaction() as session:
            session["_flashes"] = [("error", "The user list could not be loaded")]

        response = client.get("/fails")

        assert "The user list could not be loaded" in response.get_data(as_text=True)
