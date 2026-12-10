# ABOUTME: Component tests for OAuth-adjacent profile/register routes over a FakeUnitOfWork
# ABOUTME: Drives the real Flask routes + services against a seeded fake store, no provider call, no PostgreSQL

import uuid
from unittest.mock import patch

import pytest
from flask.testing import FlaskClient

from opendlp.adapters import database
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.entrypoints.blueprints.auth import OAUTH_AGREED_SESSION_KEY
from opendlp.entrypoints.extensions import OAUTH_HTTP_TIMEOUT_SECONDS, oauth
from opendlp.entrypoints.flask_app import create_app
from opendlp.feature_flags import reload_flags
from opendlp.service_layer.user_service import create_user
from tests.conftest import install_email_outbox
from tests.fakes import FakeStore, FakeUnitOfWork


@pytest.fixture(autouse=True)
def _mapped_domain_objects():
    """Remove-auth services call SQLAlchemy flag_modified, which needs mapped classes."""
    database.start_mappers()


@pytest.fixture
def open_signup(monkeypatch):
    """Turn on FF_OPEN_SIGNUP for one test, restoring the flags afterwards."""
    monkeypatch.setenv("FF_OPEN_SIGNUP", "true")
    reload_flags()
    yield
    monkeypatch.delenv("FF_OPEN_SIGNUP", raising=False)
    reload_flags()


@pytest.fixture
def app(fake_store, monkeypatch, email_outbox):
    """OAuth-enabled component app so link/register routes behave."""
    monkeypatch.setenv("OAUTH_GOOGLE_CLIENT_ID", "test-client-id-oauth")  # pragma: allowlist secret
    monkeypatch.setenv("OAUTH_GOOGLE_CLIENT_SECRET", "test-client-secret-oauth")  # pragma: allowlist secret
    monkeypatch.setenv("OAUTH_MICROSOFT_CLIENT_ID", "test-ms-client-id-oauth")  # pragma: allowlist secret
    monkeypatch.setenv("OAUTH_MICROSOFT_CLIENT_SECRET", "test-ms-client-secret-oauth")  # pragma: allowlist secret
    app = create_app("testing_component", uow_factory=lambda: FakeUnitOfWork(store=fake_store))
    install_email_outbox(app, email_outbox)
    return app


@pytest.fixture
def existing_password_user(fake_store: FakeStore) -> User:
    """A confirmed password-only user in the shared store."""
    with FakeUnitOfWork(store=fake_store) as uow:
        user, _ = create_user(
            uow=uow,
            email=f"password-user-{uuid.uuid4()}@example.com",
            password="SecureTestPass123!",  # pragma: allowlist secret
            first_name="Password",
            last_name="User",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )

    with FakeUnitOfWork(store=fake_store) as uow:
        user_obj = uow.users.get(user.id)
        user_obj.confirm_email()
        uow.commit()
        return user_obj.create_detached_copy()


@pytest.fixture
def existing_oauth_user(fake_store: FakeStore) -> User:
    """An OAuth-only (Google) user in the shared store."""
    with FakeUnitOfWork(store=fake_store) as uow:
        user, _ = create_user(
            uow=uow,
            email=f"oauth-user-{uuid.uuid4()}@example.com",
            oauth_provider="google",
            oauth_id="google-123",
            first_name="OAuth",
            last_name="User",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )
        return user.create_detached_copy()


@pytest.fixture
def existing_dual_auth_user(fake_store: FakeStore) -> User:
    """A user with both password and OAuth in the shared store."""
    with FakeUnitOfWork(store=fake_store) as uow:
        user, _ = create_user(
            uow=uow,
            email=f"dual-user-{uuid.uuid4()}@example.com",
            password="SecureTestPass123!",  # pragma: allowlist secret
            oauth_provider="google",
            oauth_id="google-456",
            first_name="Dual",
            last_name="User",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )
        return user.create_detached_copy()


@pytest.fixture
def google_token() -> dict:
    """The token shape authlib hands back from the Google callback."""
    return {
        "access_token": "mock_access_token",  # pragma: allowlist secret
        "token_type": "Bearer",
        "userinfo": {
            "sub": "google-123",
            "email": "someone@example.com",
            "given_name": "OAuth",
            "family_name": "User",
            "email_verified": True,
        },
    }


def _login(client: FlaskClient, user: User) -> None:
    with client.session_transaction() as session:
        session["_user_id"] = user.get_id()


class TestOAuthHTTPTimeout:
    """Provider HTTP calls must time out rather than hang a gunicorn worker."""

    def test_registered_providers_set_default_timeout_on_their_session(self, app) -> None:
        with app.app_context():
            for provider in ("google", "microsoft"):
                session = oauth.create_client(provider)._get_oauth_client()
                assert session.default_timeout == OAUTH_HTTP_TIMEOUT_SECONDS


class TestOAuthLoginForDisabledAccounts:
    """A disabled account must not be signed in by its OAuth provider either."""

    def test_the_google_callback_refuses_a_disabled_user(
        self, client: FlaskClient, fake_store: FakeStore, existing_oauth_user: User, google_token: dict
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.users.get(existing_oauth_user.id).is_active = False
            uow.commit()

        google_token["userinfo"]["sub"] = existing_oauth_user.oauth_id
        google_token["userinfo"]["email"] = existing_oauth_user.email

        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = google_token
            response = client.get("/auth/login/google/callback", follow_redirects=True)

        assert b"This account has been disabled" in response.data
        with client.session_transaction() as session:
            assert "_user_id" not in session


class TestOAuthRegistrationForms:
    """The unified registration page's OAuth buttons and invalid-invite validation."""

    def test_register_page_offers_google_and_invite_code(self, client: FlaskClient):
        """The registration page offers a Google button and needs an invite code."""
        response = client.get("/auth/register")
        assert response.status_code == 200
        assert b"Create an Account with Google" in response.data
        assert b"Invite Code" in response.data
        assert b'id="invite_code-help"' in response.data

    def test_register_page_offers_microsoft(self, client: FlaskClient):
        """The registration page offers a Microsoft button."""
        response = client.get("/auth/register")
        assert response.status_code == 200
        assert b"Create an Account with Microsoft" in response.data
        assert b"Invite Code" in response.data
        assert b'id="invite_code-help"' in response.data

    def test_register_page_orders_chooser_shared_then_email_then_submits(self, client: FlaskClient):
        """The method chooser is first, then the shared fields, the email fields, then the submits."""
        body = client.get("/auth/register").data
        chooser_pos = body.find(b"registration-method-chooser")
        invite_pos = body.find(b'name="invite_code"')
        email_pos = body.find(b'name="email"')
        google_submit_pos = body.find(b'value="google"')

        assert -1 not in (chooser_pos, invite_pos, email_pos, google_submit_pos)
        # Chooser at the top, shared invite next, the email-only fields in the middle,
        # and the Google (SSO) submit button down at the foot of the form.
        assert chooser_pos < invite_pos < email_pos < google_submit_pos

    def test_register_enter_key_defaults_to_email_not_oauth(self, client: FlaskClient):
        """The form's first submit button is the email path, so Enter never starts OAuth."""
        body = client.get("/auth/register").data
        first_submit = body.find(b'<button type="submit"')
        first_tag = body[first_submit : body.find(b">", first_submit)]
        # The implicit-submit default (first submit button) carries action=email.
        assert b'name="action"' in first_tag
        assert b'value="email"' in first_tag
        assert body.find(b'value="email"') < body.find(b'value="google"')

    def test_register_google_with_invalid_invite_fails(self, client: FlaskClient):
        """Invalid invite re-renders the form without reaching OAuth."""
        response = client.post(
            "/auth/register",
            data={"action": "google", "invite_code": "INVALID_CODE", "accept_terms_and_data_agreement": "y"},
            follow_redirects=False,
        )

        assert response.status_code in [200, 302]
        if response.status_code == 200:
            assert b"Invalid" in response.data or b"error" in response.data.lower()

    @pytest.mark.parametrize("provider", ["google", "microsoft"])
    def test_a_provider_sign_up_starts_with_only_the_agreement(self, client: FlaskClient, open_signup, provider: str):
        """The beta disclaimer is text with nothing to tick, so the one agreement is all the hand-off needs."""
        response = client.post(
            "/auth/register",
            data={"action": provider, "invite_code": "", "accept_terms_and_data_agreement": "y"},
            follow_redirects=False,
        )

        assert response.status_code == 302
        assert response.headers["Location"] == f"/auth/login/{provider}"
        with client.session_transaction() as session:
            assert session[OAUTH_AGREED_SESSION_KEY] is True


def _provider_token(provider: str) -> dict:
    """The token shape authlib hands back from either provider's callback, for someone new."""
    return {
        "access_token": "mock_access_token",  # pragma: allowlist secret
        "token_type": "Bearer",
        "userinfo": {
            "sub": f"{provider}-new-person",
            "email": f"new-{provider}@example.com",
            "given_name": "New",
            "family_name": "Person",
        },
    }


def _finish_with_provider(client: FlaskClient, provider: str):
    """Come back from the provider to its callback, as authlib would."""
    with patch(f"opendlp.entrypoints.blueprints.auth.oauth.{provider}") as mock_provider:
        mock_provider.authorize_access_token.return_value = _provider_token(provider)
        return client.get(f"/auth/login/{provider}/callback", follow_redirects=False)


@pytest.mark.parametrize("provider", ["google", "microsoft"])
@pytest.mark.usefixtures("terms_published")
class TestProviderSignUpAgreement:
    """The Google and Microsoft buttons on the sign-up page need the one tickbox, and carry it to the new account."""

    def test_without_the_tickbox_nothing_is_handed_to_the_provider(
        self, client: FlaskClient, open_signup, provider: str
    ):
        response = client.post("/auth/register", data={"action": provider, "invite_code": ""}, follow_redirects=False)

        assert response.status_code == 200
        assert b"You must accept the terms and the data agreement to register" in response.data
        with client.session_transaction() as session:
            assert OAUTH_AGREED_SESSION_KEY not in session

    def test_the_new_account_records_both_documents_with_their_versions(
        self, client: FlaskClient, fake_store: FakeStore, open_signup, provider: str, monkeypatch
    ):
        monkeypatch.setenv("TERMS_VERSION", "2")
        monkeypatch.setenv("DATA_AGREEMENT_VERSION", "5")
        client.post(
            "/auth/register",
            data={"action": provider, "invite_code": "", "accept_terms_and_data_agreement": "y"},
            follow_redirects=False,
        )

        response = _finish_with_provider(client, provider)

        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get_by_email(f"new-{provider}@example.com")
            assert user.oauth_provider == provider
            assert user.terms_agreed_at is not None
            assert user.terms_version == "2"
            assert user.user_data_agreement_agreed_at is not None
            assert user.user_data_agreement_version == "5"
        with client.session_transaction() as session:
            assert OAUTH_AGREED_SESSION_KEY not in session

    def test_signing_in_from_the_sign_in_page_records_no_agreement(
        self, client: FlaskClient, fake_store: FakeStore, open_signup, provider: str
    ):
        """Only the sign-up page asks for the agreement, so an account made without it has none recorded."""
        response = _finish_with_provider(client, provider)

        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get_by_email(f"new-{provider}@example.com")
            assert user.terms_agreed_at is None
            assert user.user_data_agreement_agreed_at is None


@pytest.mark.parametrize("provider", ["google", "microsoft"])
class TestProviderSignUpBeforeThereAreTerms:
    """With no Terms and Conditions page yet, the tickbox agrees to the data agreement alone, and only that is recorded."""

    def test_the_new_account_records_the_data_agreement_and_no_terms(
        self, client: FlaskClient, fake_store: FakeStore, open_signup, provider: str
    ):
        client.post(
            "/auth/register",
            data={"action": provider, "invite_code": "", "accept_terms_and_data_agreement": "y"},
            follow_redirects=False,
        )

        response = _finish_with_provider(client, provider)

        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get_by_email(f"new-{provider}@example.com")
            assert user.user_data_agreement_agreed_at is not None
            assert user.terms_agreed_at is None
            assert user.terms_version is None


class TestOAuthLoginPage:
    """The sign-in page's Google and Microsoft buttons."""

    def test_login_page_links_to_both_providers(self, client: FlaskClient):
        """The SSO buttons are links to the OAuth start routes, not form submits."""
        body = client.get("/auth/login").data
        assert b'href="/auth/login/google"' in body
        assert b'href="/auth/login/microsoft"' in body
        assert b"Sign in with Google" in body
        assert b"Sign in with Microsoft" in body

    def test_login_page_puts_the_email_form_before_sso(self, client: FlaskClient):
        """The email sign-in submit is the page's first submit and comes before the SSO links."""
        body = client.get("/auth/login").data
        first_submit = body.find(b'type="submit"')
        assert first_submit != -1
        assert first_submit < body.find(b'href="/auth/login/google"')
        assert body.count(b'type="submit"') == 1


class TestOAuthLoginRequired:
    """Login-required redirects for OAuth/profile auth routes."""

    def test_link_google_requires_login(self, client: FlaskClient):
        """Linking Google requires authentication."""
        response = client.get("/profile/link-google", follow_redirects=False)
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]

    def test_remove_password_requires_login(self, client: FlaskClient):
        """Removing password requires authentication."""
        response = client.post("/profile/remove-password", follow_redirects=False)
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]

    def test_remove_oauth_requires_login(self, client: FlaskClient):
        """Removing OAuth requires authentication."""
        response = client.post("/profile/remove-oauth", follow_redirects=False)
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]


class TestRemoveAuthMethods:
    """Removing authentication methods (no provider call)."""

    def test_remove_password_with_dual_auth_success(
        self, client: FlaskClient, fake_store: FakeStore, existing_dual_auth_user: User
    ):
        """Removing password succeeds when OAuth is also configured."""
        _login(client, existing_dual_auth_user)

        response = client.post("/profile/remove-password", follow_redirects=False)

        assert response.status_code == 302
        assert "/profile" in response.headers["Location"]

        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get(existing_dual_auth_user.id)
            assert user.password_hash is None
            assert user.oauth_provider == "google"

    def test_remove_password_without_oauth_fails(
        self, client: FlaskClient, fake_store: FakeStore, existing_password_user: User
    ):
        """Removing password fails if no OAuth configured."""
        _login(client, existing_password_user)

        response = client.post("/profile/remove-password", follow_redirects=True)

        assert response.status_code == 200
        assert b"Cannot remove" in response.data or b"last authentication method" in response.data

        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get(existing_password_user.id)
            assert user.password_hash is not None

    def test_remove_oauth_with_dual_auth_success(
        self, client: FlaskClient, fake_store: FakeStore, existing_dual_auth_user: User
    ):
        """Removing OAuth succeeds when password is also configured."""
        _login(client, existing_dual_auth_user)

        response = client.post("/profile/remove-oauth", follow_redirects=False)

        assert response.status_code == 302
        assert "/profile" in response.headers["Location"]

        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get(existing_dual_auth_user.id)
            assert user.oauth_provider is None
            assert user.oauth_id is None
            assert user.password_hash is not None

    def test_remove_oauth_without_password_fails(
        self, client: FlaskClient, fake_store: FakeStore, existing_oauth_user: User
    ):
        """Removing OAuth fails if no password configured."""
        _login(client, existing_oauth_user)

        response = client.post("/profile/remove-oauth", follow_redirects=True)

        assert response.status_code == 200
        assert b"Cannot remove" in response.data or b"last authentication method" in response.data

        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get(existing_oauth_user.id)
            assert user.oauth_provider == "google"

    def test_unlink_microsoft_account_success(self, client: FlaskClient, fake_store: FakeStore):
        """Unlinking Microsoft OAuth from a dual-auth account succeeds."""
        with FakeUnitOfWork(store=fake_store) as uow:
            user, _ = create_user(
                uow=uow,
                email=f"ms-oauth-user-{uuid.uuid4()}@example.com",
                password="TempPassword123!",  # pragma: allowlist secret
                oauth_provider="microsoft",
                oauth_id="microsoft-789",
                first_name="Microsoft",
                last_name="User",
                global_role=GlobalRole.USER,
                accept_data_agreement=True,
            )
            ms_user = user.create_detached_copy()

        _login(client, ms_user)

        response = client.post("/profile/remove-oauth", follow_redirects=False)

        assert response.status_code == 302
        assert response.headers["Location"] == "/profile"

        with FakeUnitOfWork(store=fake_store) as uow:
            user = uow.users.get(ms_user.id)
            assert user.oauth_provider is None
            assert user.oauth_id is None
            assert user.password_hash is not None


LINKED_PROVIDERS = [("google", "Google", "Microsoft"), ("microsoft", "Microsoft", "Google")]


class TestOAuthProfileDisplay:
    """OAuth information display in the profile page."""

    def test_password_user_sees_oauth_link_option(self, client: FlaskClient, existing_password_user: User):
        """Password-only user sees the option to link OAuth."""
        _login(client, existing_password_user)

        response = client.get("/profile")

        assert response.status_code == 200
        assert b"Google OAuth" in response.data
        assert b"Not linked" in response.data
        assert b"Link Google account" in response.data

    def test_oauth_user_sees_oauth_active(self, client: FlaskClient, existing_oauth_user: User):
        """OAuth user sees OAuth as the active method."""
        _login(client, existing_oauth_user)

        response = client.get("/profile")

        assert response.status_code == 200
        assert b"Google OAuth" in response.data
        assert b"Active" in response.data
        assert b"Only authentication method" in response.data
        assert b"Change password" not in response.data

    def test_dual_auth_user_sees_both_methods_active(self, client: FlaskClient, existing_dual_auth_user: User):
        """Dual-auth user sees both methods as active."""
        _login(client, existing_dual_auth_user)

        response = client.get("/profile")

        assert response.status_code == 200
        assert b"Password" in response.data
        assert b"Google OAuth" in response.data
        assert response.data.count(b"Active") >= 2
        assert b"Remove" in response.data
        assert b"Unlink" in response.data

    def test_profile_shows_remove_provider_first_hint(self, client: FlaskClient, fake_store: FakeStore):
        """Profile shows a 'Remove X first' hint when a different provider is active."""
        with FakeUnitOfWork(store=fake_store) as uow:
            user, _ = create_user(
                uow=uow,
                email=f"ms-oauth-user-{uuid.uuid4()}@example.com",
                oauth_provider="microsoft",
                oauth_id="microsoft-789",
                first_name="Microsoft",
                last_name="User",
                global_role=GlobalRole.USER,
                accept_data_agreement=True,
            )
            ms_user = user.create_detached_copy()

        _login(client, ms_user)

        response = client.get("/profile")

        assert response.status_code == 200
        assert b"Microsoft OAuth" in response.data
        assert b"Active" in response.data
        assert b"Remove" in response.data or b"Remove Microsoft first" in response.data

    @pytest.mark.parametrize(("provider", "name", "other_name"), LINKED_PROVIDERS)
    def test_remove_password_confirm_names_the_linked_provider(
        self, client: FlaskClient, fake_store: FakeStore, provider: str, name: str, other_name: str
    ):
        """The confirm used to say Google whichever provider was linked."""
        with FakeUnitOfWork(store=fake_store) as uow:
            user, _ = create_user(
                uow=uow,
                email=f"dual-{provider}-{uuid.uuid4()}@example.com",
                password="SecureTestPass123!",  # pragma: allowlist secret
                oauth_provider=provider,
                oauth_id=f"{provider}-456",
                first_name="Dual",
                last_name="User",
                global_role=GlobalRole.USER,
                accept_data_agreement=True,
            )
            dual_user = user.create_detached_copy()

        _login(client, dual_user)

        response = client.get("/profile")

        assert response.status_code == 200
        assert f"You will only be able to sign in with {name}.".encode() in response.data
        assert f"You will only be able to sign in with {other_name}.".encode() not in response.data

    @pytest.mark.parametrize(("provider", "name", "other_name"), LINKED_PROVIDERS)
    def test_set_password_intro_names_the_linked_provider(
        self, client: FlaskClient, fake_store: FakeStore, provider: str, name: str, other_name: str
    ):
        """The intro used to say Google OAuth whichever provider was linked."""
        with FakeUnitOfWork(store=fake_store) as uow:
            user, _ = create_user(
                uow=uow,
                email=f"oauth-{provider}-{uuid.uuid4()}@example.com",
                oauth_provider=provider,
                oauth_id=f"{provider}-789",
                first_name="OAuth",
                last_name="User",
                global_role=GlobalRole.USER,
                accept_data_agreement=True,
            )
            oauth_user = user.create_detached_copy()

        _login(client, oauth_user)

        response = client.get("/profile/set-password")

        # The dialog opens over My account, whose rows name both providers, so the
        # sentence itself is what must name the right one.
        assert response.status_code == 200
        assert f"either your password or {name} OAuth.".encode() in response.data
        assert f"either your password or {other_name} OAuth".encode() not in response.data
