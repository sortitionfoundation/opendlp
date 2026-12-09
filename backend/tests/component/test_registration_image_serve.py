# ABOUTME: Component tests for serving registration images from the repository
# ABOUTME: Seeds a page + image in a FakeStore then GETs the public asset route — no PostgreSQL

import uuid
from io import BytesIO

import pytest
from flask.testing import FlaskClient
from PIL import Image

from opendlp.domain.registration_image import RegistrationImage
from opendlp.domain.users import User
from opendlp.feature_flags import reload_flags
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.registration_image_service import add_registration_image
from opendlp.service_layer.registration_page_service import (
    close_registration_page,
    create_registration_page_with_slugs,
    page_for_assembly,
    publish_registration_page,
    set_allow_multiple_registration_pages,
    set_auto_generate_form,
    update_registration_page_html,
)
from tests.component.conftest import _login
from tests.fakes import FakeStore, FakeUnitOfWork


def _page_id(uow, assembly_id):  # type: ignore[no-untyped-def]
    """The id of the assembly's single registration page."""
    page = page_for_assembly(uow, assembly_id)
    assert page is not None
    return page.id


MINIMAL_FORM_HTML = "<form method='post' action='{{ form_action }}'>{{ csrf_form_element }}</form>"


@pytest.fixture(autouse=True)
def enable_registration_feature(monkeypatch):
    monkeypatch.setenv("FF_REGISTRATION_PAGE", "true")
    reload_flags()


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (30, 20), (12, 34, 56)).save(buffer, format="PNG")
    return buffer.getvalue()


def _seed_page_with_image(store: FakeStore, admin: User, *, status: str = "published") -> tuple[str, RegistrationImage]:
    with FakeUnitOfWork(store=store) as uow:
        assembly = create_assembly(
            uow=uow,
            title=f"Image Assembly {status}",
            created_by_user_id=admin.id,
            question="Test question?",
        )
        assembly_id = assembly.id

    with FakeUnitOfWork(store=store) as uow:
        page = create_registration_page_with_slugs(uow, admin.id, assembly_id, name="Registration page")
        url_slug = page.url_slug

    with FakeUnitOfWork(store=store) as uow:
        set_auto_generate_form(uow, admin.id, _page_id(uow, assembly_id), False)
        update_registration_page_html(uow, admin.id, _page_id(uow, assembly_id), MINIMAL_FORM_HTML)

    if status in ("published", "closed"):
        with FakeUnitOfWork(store=store) as uow:
            publish_registration_page(uow, admin.id, _page_id(uow, assembly_id))
    if status == "closed":
        with FakeUnitOfWork(store=store) as uow:
            close_registration_page(uow, admin.id, _page_id(uow, assembly_id))

    with FakeUnitOfWork(store=store) as uow:
        image = add_registration_image(uow, admin.id, assembly_id, _png())

    return url_slug, image


class TestServeRegistrationImage:
    def test_serves_published_image_with_headers(self, client: FlaskClient, fake_store, admin_user: User) -> None:
        url_slug, image = _seed_page_with_image(fake_store, admin_user)

        response = client.get(f"/register/{url_slug}/assets/{image.sha256}.png")

        assert response.status_code == 200
        assert response.mimetype == "image/png"
        assert response.data == image.data
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "immutable" in response.headers["Cache-Control"]
        assert response.get_etag()[0] == image.sha256

    def test_serves_test_mode_image(self, client: FlaskClient, fake_store, admin_user: User) -> None:
        url_slug, image = _seed_page_with_image(fake_store, admin_user, status="test")

        response = client.get(f"/register/{url_slug}/assets/{image.sha256}.png")
        assert response.status_code == 200

    def test_404_for_closed_page(self, client: FlaskClient, fake_store, admin_user: User) -> None:
        url_slug, image = _seed_page_with_image(fake_store, admin_user, status="closed")

        response = client.get(f"/register/{url_slug}/assets/{image.sha256}.png")
        assert response.status_code == 404

    def test_404_for_unknown_slug(self, client: FlaskClient) -> None:
        response = client.get("/register/no-such-slug/assets/deadbeef.png")
        assert response.status_code == 404

    def test_404_for_unknown_sha(self, client: FlaskClient, fake_store, admin_user: User) -> None:
        url_slug, _image = _seed_page_with_image(fake_store, admin_user)

        response = client.get(f"/register/{url_slug}/assets/0000000000000000.png")
        assert response.status_code == 404

    def test_304_with_matching_etag(self, client: FlaskClient, fake_store, admin_user: User) -> None:
        url_slug, image = _seed_page_with_image(fake_store, admin_user)

        response = client.get(
            f"/register/{url_slug}/assets/{image.sha256}.png",
            headers={"If-None-Match": f'"{image.sha256}"'},
        )
        assert response.status_code == 304

    def test_404_when_feature_disabled(self, client: FlaskClient, fake_store, admin_user: User, monkeypatch) -> None:
        url_slug, image = _seed_page_with_image(fake_store, admin_user)
        monkeypatch.setenv("FF_REGISTRATION_PAGE", "false")
        reload_flags()

        response = client.get(f"/register/{url_slug}/assets/{image.sha256}.png")
        assert response.status_code == 404


class TestAssetsAreSharedAcrossPages:
    def test_image_uploaded_once_serves_from_every_page_of_the_assembly(
        self, client: FlaskClient, fake_store: FakeStore, admin_user: User
    ) -> None:
        """Language variants share a logo, so one upload must serve from all of them."""
        with FakeUnitOfWork(store=fake_store) as uow:
            assembly = create_assembly(
                uow=uow,
                title="Shared Asset Assembly",
                created_by_user_id=admin_user.id,
                question="Test question?",
            )
            assembly_id = assembly.id
            set_allow_multiple_registration_pages(uow, admin_user.id, assembly_id, True)

        slugs = []
        for name, language in (("English", "en"), ("Espanol", "es")):
            with FakeUnitOfWork(store=fake_store) as uow:
                page = create_registration_page_with_slugs(
                    uow, admin_user.id, assembly_id, name=name, language=language
                )
                slugs.append(page.url_slug)
            with FakeUnitOfWork(store=fake_store) as uow:
                set_auto_generate_form(uow, admin_user.id, page.id, False)
                update_registration_page_html(uow, admin_user.id, page.id, MINIMAL_FORM_HTML)
            with FakeUnitOfWork(store=fake_store) as uow:
                publish_registration_page(uow, admin_user.id, page.id)

        with FakeUnitOfWork(store=fake_store) as uow:
            image = add_registration_image(uow, admin_user.id, assembly_id, _png())

        for slug in slugs:
            response = client.get(f"/register/{slug}/assets/{image.sha256}.png")
            assert response.status_code == 200, f"image not served from {slug}"

    def test_image_does_not_serve_from_another_assembly(
        self, client: FlaskClient, fake_store: FakeStore, admin_user: User
    ) -> None:
        owning_slug, image = _seed_page_with_image(fake_store, admin_user, status="published")

        with FakeUnitOfWork(store=fake_store) as uow:
            other = create_assembly(
                uow=uow,
                title="Unrelated Assembly",
                created_by_user_id=admin_user.id,
                question="Test question?",
            )
            other_id = other.id
        with FakeUnitOfWork(store=fake_store) as uow:
            other_page = create_registration_page_with_slugs(uow, admin_user.id, other_id, name="Registration page")
        with FakeUnitOfWork(store=fake_store) as uow:
            set_auto_generate_form(uow, admin_user.id, other_page.id, False)
            update_registration_page_html(uow, admin_user.id, other_page.id, MINIMAL_FORM_HTML)
        with FakeUnitOfWork(store=fake_store) as uow:
            publish_registration_page(uow, admin_user.id, other_page.id)

        assert client.get(f"/register/{owning_slug}/assets/{image.sha256}.png").status_code == 200
        assert client.get(f"/register/{other_page.url_slug}/assets/{image.sha256}.png").status_code == 404


class TestServeRegistrationImageById:
    def test_serves_published_image_publicly_and_immutably(
        self, client: FlaskClient, fake_store: FakeStore, admin_user: User
    ) -> None:
        _slug, image = _seed_page_with_image(fake_store, admin_user)

        response = client.get(f"/register-assets/images/{image.id}.png")

        assert response.status_code == 200
        assert response.mimetype == "image/png"
        assert response.data == image.data
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"
        assert response.get_etag()[0] == image.sha256

    def test_serves_test_mode_image(self, client: FlaskClient, fake_store: FakeStore, admin_user: User) -> None:
        _slug, image = _seed_page_with_image(fake_store, admin_user, status="test")

        assert client.get(f"/register-assets/images/{image.id}.png").status_code == 200

    def test_404_anonymously_when_no_page_loads(
        self, client: FlaskClient, fake_store: FakeStore, admin_user: User
    ) -> None:
        _slug, image = _seed_page_with_image(fake_store, admin_user, status="closed")

        assert client.get(f"/register-assets/images/{image.id}.png").status_code == 404

    def test_serves_to_a_signed_in_viewer_without_public_caching(
        self, client: FlaskClient, fake_store: FakeStore, admin_user: User
    ) -> None:
        """Lets the editor show an image before the page loads publicly, without a shared cache keeping it."""
        _slug, image = _seed_page_with_image(fake_store, admin_user, status="closed")
        _login(client, admin_user)

        response = client.get(f"/register-assets/images/{image.id}.png")

        assert response.status_code == 200
        assert response.data == image.data
        assert "immutable" not in response.headers["Cache-Control"]
        assert "no-store" in response.headers["Cache-Control"]

    def test_304_with_matching_etag(self, client: FlaskClient, fake_store: FakeStore, admin_user: User) -> None:
        _slug, image = _seed_page_with_image(fake_store, admin_user)

        response = client.get(
            f"/register-assets/images/{image.id}.png",
            headers={"If-None-Match": f'"{image.sha256}"'},
        )
        assert response.status_code == 304

    def test_404_for_unknown_id(self, client: FlaskClient) -> None:
        assert client.get(f"/register-assets/images/{uuid.uuid4()}.png").status_code == 404

    def test_404_when_feature_disabled(
        self, client: FlaskClient, fake_store: FakeStore, admin_user: User, monkeypatch
    ) -> None:
        _slug, image = _seed_page_with_image(fake_store, admin_user)
        monkeypatch.setenv("FF_REGISTRATION_PAGE", "false")
        reload_flags()

        assert client.get(f"/register-assets/images/{image.id}.png").status_code == 404
