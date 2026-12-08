"""ABOUTME: Unit tests for the htmx helpers routes share
ABOUTME: Covers is_htmx, htmx_redirect and render_flashes_oob in a request context"""

import pytest
from flask import Flask, flash

from opendlp.entrypoints.flask_app import create_app
from opendlp.entrypoints.htmx import htmx_redirect, is_htmx, render_flashes_oob


@pytest.fixture
def app() -> Flask:
    return create_app("testing")


class TestIsHtmx:
    def test_true_for_an_htmx_request(self, app: Flask) -> None:
        with app.test_request_context("/", headers={"HX-Request": "true"}):
            assert is_htmx() is True

    def test_false_without_the_header(self, app: Flask) -> None:
        with app.test_request_context("/"):
            assert is_htmx() is False

    def test_false_when_the_header_is_not_true(self, app: Flask) -> None:
        with app.test_request_context("/", headers={"HX-Request": "false"}):
            assert is_htmx() is False


class TestHtmxRedirect:
    def test_htmx_request_gets_hx_redirect_and_an_empty_body(self, app: Flask) -> None:
        with app.test_request_context("/", headers={"HX-Request": "true"}):
            response = app.make_response(htmx_redirect("/target"))
            assert response.status_code == 200
            assert response.headers["HX-Redirect"] == "/target"
            assert "Location" not in response.headers
            assert response.get_data(as_text=True) == ""

    def test_plain_request_gets_a_302(self, app: Flask) -> None:
        with app.test_request_context("/"):
            response = app.make_response(htmx_redirect("/target"))
            assert response.status_code == 302
            assert response.location == "/target"
            assert "HX-Redirect" not in response.headers


class TestRenderFlashesOob:
    def test_renders_a_flashed_message_out_of_band(self, app: Flask) -> None:
        with app.test_request_context("/"):
            flash("Saved the thing", "success")
            html = render_flashes_oob()
        assert 'id="floating-alerts"' in html
        assert 'hx-swap-oob="beforeend"' in html
        assert "Saved the thing" in html

    def test_renders_an_empty_container_without_a_flash(self, app: Flask) -> None:
        with app.test_request_context("/"):
            html = render_flashes_oob()
        assert 'hx-swap-oob="beforeend"' in html
        assert 'role="alert"' not in html
        assert "<div" in html and html.count("<div") == 1
