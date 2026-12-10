"""ABOUTME: End-to-end tests for OAuth authentication flows
ABOUTME: Tests Google OAuth login, registration, account linking, and auth method management"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from flask.testing import FlaskClient
from werkzeug.wrappers import Response

from opendlp.adapters.database import start_mappers
from opendlp.config import get_data_agreement_version, get_terms_version
from opendlp.domain.user_invites import UserInvite
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.entrypoints.flask_app import create_app
from opendlp.feature_flags import reload_flags
from opendlp.service_layer.signup_survey_service import get_signup_survey
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from opendlp.service_layer.user_service import create_user
from tests.e2e.helpers import get_csrf_token


@pytest.fixture
def open_signup(monkeypatch):
    """Turn on FF_OPEN_SIGNUP for one test, restoring the flags afterwards."""
    monkeypatch.setenv("FF_OPEN_SIGNUP", "true")
    reload_flags()
    yield
    monkeypatch.delenv("FF_OPEN_SIGNUP", raising=False)
    reload_flags()


@pytest.fixture
def app(temp_env_vars, worker_db_url):
    """Create test Flask application with OAuth configured."""
    temp_env_vars(
        DB_URI=worker_db_url,
        OAUTH_GOOGLE_CLIENT_ID="test-client-id-oauth",  # pragma: allowlist secret
        OAUTH_GOOGLE_CLIENT_SECRET="test-client-secret-oauth",  # pragma: allowlist secret
        OAUTH_MICROSOFT_CLIENT_ID="test-ms-client-id-oauth",  # pragma: allowlist secret
        OAUTH_MICROSOFT_CLIENT_SECRET="test-ms-client-secret-oauth",  # pragma: allowlist secret
    )
    start_mappers()  # Initialize SQLAlchemy mappings
    return create_app("testing_postgres")


@pytest.fixture
def valid_invite(postgres_session_factory):
    """Create a valid invite in the database."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        admin_user, _ = create_user(
            uow,
            email="admin@example.com",
            global_role=GlobalRole.ADMIN,
            password="pass123=jvl",  # pragma: allowlist secret
        )

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        invite = UserInvite(
            code="OAUTH_VALID",
            global_role=GlobalRole.USER,
            created_by=admin_user.id,
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
        uow.user_invites.add(invite)
        detached_invite = invite.create_detached_copy()
        uow.commit()

        return detached_invite


@pytest.fixture
def existing_password_user(postgres_session_factory) -> User:
    """Create a user with password authentication only."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        user, _ = create_user(
            uow=uow,
            email=f"password-user-{uuid.uuid4()}@example.com",
            password="SecureTestPass123!",  # pragma: allowlist secret
            first_name="Password",
            last_name="User",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )

    # Confirm email so user can log in
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        user_obj = uow.users.get(user.id)
        user_obj.confirm_email()
        uow.commit()
        return user_obj.create_detached_copy()


@pytest.fixture
def existing_oauth_user(postgres_session_factory) -> User:
    """Create a user with OAuth authentication only."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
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
def mock_oauth_token():
    """Mock OAuth token response from Google."""
    return {
        "access_token": "mock_access_token",
        "token_type": "Bearer",
        "expires_in": 3600,
        "userinfo": {
            "sub": "google-oauth-id-12345",
            "email": "oauthuser@example.com",
            "name": "OAuth Test User",
            "given_name": "OAuth",
            "family_name": "User",
            "email_verified": True,
        },
    }


class TestOAuthRegistration:
    """Test OAuth registration flows."""

    @pytest.mark.usefixtures("terms_published")
    def test_register_google_with_valid_invite_success(
        self, client: FlaskClient, postgres_session_factory, valid_invite: UserInvite, mock_oauth_token
    ):
        """Test successful OAuth registration with valid invite."""
        # Step 1: Submit the registration form via the Google button
        response = client.post(
            "/auth/register",
            data={
                "action": "google",
                "invite_code": valid_invite.code,
                "accept_terms_and_data_agreement": "y",
                "csrf_token": get_csrf_token(client, "/auth/register"),
            },
            follow_redirects=False,
        )
        assert response.status_code == 302
        # Should redirect to Google OAuth

        # Step 2: Mock OAuth callback
        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token

            # Simulate OAuth callback
            response = client.get("/auth/login/google/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        # Verify user was created and logged in
        with client.session_transaction() as session:
            assert "_user_id" in session

        # Verify user exists in database
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get_by_email("oauthuser@example.com")
            assert user is not None
            assert user.oauth_provider == "google"
            assert user.oauth_id == "google-oauth-id-12345"
            assert user.password_hash is None  # No password for OAuth-only user
            # The tickbox on the sign-up page reached the new account across the redirect
            assert user.terms_agreed_at is not None
            assert user.terms_version == get_terms_version()
            assert user.user_data_agreement_agreed_at is not None
            assert user.user_data_agreement_version == get_data_agreement_version()

    def test_register_google_saves_survey_answers(
        self, client: FlaskClient, postgres_session_factory, admin_user: User, mock_oauth_token, open_signup
    ):
        """Survey answers entered on the form are carried across the redirect and saved."""
        # Open signup shows the survey and makes the invite optional.
        response = client.post(
            "/auth/register",
            data={
                "action": "google",
                "invite_code": "",
                "accept_terms_and_data_agreement": "y",
                "survey_location": "Berlin, Germany",
                "survey_process_plan": "within_year",
                "survey_heard_about_us": "event",
                "csrf_token": get_csrf_token(client, "/auth/register"),
            },
            follow_redirects=False,
        )
        assert response.status_code == 302

        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token
            response = client.get("/auth/login/google/callback", follow_redirects=False)
            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get_by_email("oauthuser@example.com")
            assert user is not None
            assert user.global_role == GlobalRole.ORGANISER  # invite-less open signup
            survey = get_signup_survey(uow, user.id, admin_user.id)
            assert survey is not None
            assert survey.answers == {
                "location": "Berlin, Germany",
                "process_plan": "within_year",
                "heard_about_us": "event",
            }

    def test_register_google_without_invite_fails(self, client: FlaskClient, mock_oauth_token):
        """Test that OAuth registration fails without invite code in session."""
        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token

            # Try to complete OAuth callback without first submitting invite code
            response = client.get("/auth/login/google/callback", follow_redirects=True)

            # Should fail with error message
            assert b"Invite code required" in response.data or b"error" in response.data.lower()


class TestOAuthLogin:
    """Test OAuth login flows."""

    def test_login_google_initiates_oauth_flow(self, client: FlaskClient):
        """Test that login with Google initiates OAuth flow."""
        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_response = Response("", status=302, headers={"Location": "https://accounts.google.com/oauth"})
            mock_google.authorize_redirect.return_value = mock_response

            response = client.get("/auth/login/google", follow_redirects=False)

            # Should redirect to Google
            assert response.status_code == 302
            mock_google.authorize_redirect.assert_called_once()

    def test_login_google_with_existing_oauth_user_success(
        self, client: FlaskClient, existing_oauth_user: User, mock_oauth_token
    ):
        """Test successful login with existing OAuth user."""
        # Update mock token to match existing user's OAuth ID
        mock_oauth_token["userinfo"]["sub"] = existing_oauth_user.oauth_id
        mock_oauth_token["userinfo"]["email"] = existing_oauth_user.email

        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token

            response = client.get("/auth/login/google/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        # Verify user is logged in
        with client.session_transaction() as session:
            assert "_user_id" in session
            assert session["_user_id"] == existing_oauth_user.get_id()

    def test_login_google_auto_links_to_existing_password_user(
        self, client: FlaskClient, postgres_session_factory, existing_password_user: User, mock_oauth_token
    ):
        """Test that OAuth login auto-links to existing password user with same email."""
        # Update mock token to match existing user's email
        mock_oauth_token["userinfo"]["email"] = existing_password_user.email
        mock_oauth_token["userinfo"]["sub"] = "new-google-id-789"

        with patch("opendlp.entrypoints.blueprints.auth.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token

            response = client.get("/auth/login/google/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        # Verify user is logged in
        with client.session_transaction() as session:
            assert "_user_id" in session
            assert session["_user_id"] == existing_password_user.get_id()

        # Verify OAuth was linked to existing user
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get_by_email(existing_password_user.email)
            assert user.oauth_provider == "google"
            assert user.oauth_id == "new-google-id-789"
            assert user.password_hash is not None  # Password still exists


class TestOAuthAccountLinking:
    """Test linking OAuth to existing accounts."""

    def test_link_google_with_password_user_success(
        self, client: FlaskClient, postgres_session_factory, existing_password_user: User, mock_oauth_token
    ):
        """Test successfully linking Google account to password-only user."""
        # Login as password user
        with client.session_transaction() as session:
            session["_user_id"] = existing_password_user.get_id()

        # Initiate OAuth linking
        with patch("opendlp.entrypoints.blueprints.profile.oauth.google") as mock_google:
            mock_response = Response("", status=302, headers={"Location": "https://accounts.google.com/oauth"})
            mock_google.authorize_redirect.return_value = mock_response

            response = client.get("/profile/link-google", follow_redirects=False)
            assert response.status_code == 302
            redirect_uri = mock_google.authorize_redirect.call_args.args[0]
            assert redirect_uri.endswith("/profile/link-google/callback")

        # Store oauth_action in session
        with client.session_transaction() as session:
            session["oauth_action"] = "link"

        # Complete OAuth callback
        mock_oauth_token["userinfo"]["email"] = existing_password_user.email
        mock_oauth_token["userinfo"]["sub"] = "linked-google-id-999"

        with patch("opendlp.entrypoints.blueprints.profile.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token

            response = client.get("/profile/link-google/callback", follow_redirects=False)

            assert response.status_code == 302
            assert "/profile" in response.headers["Location"]

        # Verify OAuth was linked
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get_by_email(existing_password_user.email)
            assert user.oauth_provider == "google"
            assert user.oauth_id == "linked-google-id-999"
            assert user.password_hash is not None  # Password still exists

    def test_link_google_with_email_mismatch_fails(
        self, client: FlaskClient, existing_password_user: User, mock_oauth_token
    ):
        """Test that linking fails if Google email doesn't match user email."""
        # Login as password user
        with client.session_transaction() as session:
            session["_user_id"] = existing_password_user.get_id()
            session["oauth_action"] = "link"

        # Use different email in OAuth response
        mock_oauth_token["userinfo"]["email"] = "different@example.com"
        mock_oauth_token["userinfo"]["sub"] = "different-google-id"

        with patch("opendlp.entrypoints.blueprints.profile.oauth.google") as mock_google:
            mock_google.authorize_access_token.return_value = mock_oauth_token

            response = client.get("/profile/link-google/callback", follow_redirects=True)

            assert response.status_code == 200
            assert b"email does not match" in response.data or b"error" in response.data.lower()


# ============================================================================
# Microsoft OAuth Tests
# ============================================================================


@pytest.fixture
def mock_microsoft_oauth_token():
    """Mock OAuth token response from Microsoft."""
    return {
        "access_token": "mock_access_token",
        "token_type": "Bearer",
        "expires_in": 3600,
        "userinfo": {
            "sub": "microsoft-oauth-id-67890",
            "email": "msuser@example.com",
            "name": "Microsoft Test User",
            "given_name": "Microsoft",
            "family_name": "User",
        },
    }


@pytest.fixture
def existing_microsoft_oauth_user(postgres_session_factory) -> User:
    """Create a user with Microsoft OAuth authentication only."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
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
        return user.create_detached_copy()


@pytest.fixture
def existing_google_oauth_user_for_replacement(postgres_session_factory) -> User:
    """Create a user with Google OAuth for testing provider replacement."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        user, _ = create_user(
            uow=uow,
            email=f"google-for-replacement-{uuid.uuid4()}@example.com",
            oauth_provider="google",
            oauth_id="google-replace-123",
            first_name="Google",
            last_name="ReplaceMe",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )
        return user.create_detached_copy()


class TestMicrosoftOAuthRegistration:
    """Test Microsoft OAuth registration flows."""

    @pytest.mark.usefixtures("terms_published")
    def test_register_microsoft_with_valid_invite_success(
        self, client: FlaskClient, valid_invite, postgres_session_factory, mock_microsoft_oauth_token
    ):
        """Test successful Microsoft OAuth registration with valid invite."""
        # Step 1: Submit the registration form via the Microsoft button
        response = client.post(
            "/auth/register",
            data={
                "action": "microsoft",
                "invite_code": valid_invite.code,
                "accept_terms_and_data_agreement": "y",
                "csrf_token": get_csrf_token(client, "/auth/register"),
            },
            follow_redirects=False,
        )

        assert response.status_code == 302
        # Should redirect to Microsoft OAuth

        # Step 2: Mock OAuth callback
        with patch("opendlp.entrypoints.blueprints.auth.oauth.microsoft") as mock_microsoft:
            mock_microsoft.authorize_access_token.return_value = mock_microsoft_oauth_token

            # Simulate OAuth callback
            response = client.get("/auth/login/microsoft/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        # Verify user was created and logged in
        with client.session_transaction() as session:
            assert "_user_id" in session

        # Verify user exists in database
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get_by_email("msuser@example.com")
            assert user is not None
            assert user.oauth_provider == "microsoft"
            assert user.oauth_id == "microsoft-oauth-id-67890"
            assert user.password_hash is None  # No password for OAuth-only user
            # The tickbox on the sign-up page reached the new account across the redirect
            assert user.terms_agreed_at is not None
            assert user.terms_version == get_terms_version()
            assert user.user_data_agreement_agreed_at is not None
            assert user.user_data_agreement_version == get_data_agreement_version()

    def test_register_microsoft_saves_survey_answers(
        self, client: FlaskClient, postgres_session_factory, admin_user: User, mock_microsoft_oauth_token, open_signup
    ):
        """Survey answers are carried across the Microsoft redirect and saved."""
        response = client.post(
            "/auth/register",
            data={
                "action": "microsoft",
                "invite_code": "",
                "accept_terms_and_data_agreement": "y",
                "survey_location": "Vienna, Austria",
                "csrf_token": get_csrf_token(client, "/auth/register"),
            },
            follow_redirects=False,
        )
        assert response.status_code == 302

        with patch("opendlp.entrypoints.blueprints.auth.oauth.microsoft") as mock_microsoft:
            mock_microsoft.authorize_access_token.return_value = mock_microsoft_oauth_token
            response = client.get("/auth/login/microsoft/callback", follow_redirects=False)
            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get_by_email("msuser@example.com")
            assert user is not None
            survey = get_signup_survey(uow, user.id, admin_user.id)
            assert survey is not None
            assert survey.answers == {"location": "Vienna, Austria"}

    def test_register_microsoft_without_invite_fails(self, client: FlaskClient, mock_microsoft_oauth_token):
        """Test that Microsoft OAuth registration fails without invite code in session."""
        with patch("opendlp.entrypoints.blueprints.auth.oauth.microsoft") as mock_microsoft:
            mock_microsoft.authorize_access_token.return_value = mock_microsoft_oauth_token

            # Try to complete OAuth callback without first submitting invite code
            response = client.get("/auth/login/microsoft/callback", follow_redirects=True)

            # Should fail with error message
            assert b"Invite code required" in response.data or b"error" in response.data.lower()


class TestMicrosoftOAuthLogin:
    """Test Microsoft OAuth login flows."""

    def test_login_microsoft_initiates_oauth_flow(self, client: FlaskClient):
        """Test that login with Microsoft initiates OAuth flow."""
        with patch("opendlp.entrypoints.blueprints.auth.oauth.microsoft") as mock_microsoft:
            mock_response = Response("", status=302, headers={"Location": "https://login.microsoftonline.com/oauth"})
            mock_microsoft.authorize_redirect.return_value = mock_response

            response = client.get("/auth/login/microsoft", follow_redirects=False)

            # Should redirect to Microsoft
            assert response.status_code == 302
            mock_microsoft.authorize_redirect.assert_called_once()

    def test_login_microsoft_with_existing_oauth_user_success(
        self, client: FlaskClient, existing_microsoft_oauth_user: User, mock_microsoft_oauth_token
    ):
        """Test successful login with existing Microsoft OAuth user."""
        # Update mock token to match existing user's OAuth ID
        mock_microsoft_oauth_token["userinfo"]["sub"] = existing_microsoft_oauth_user.oauth_id
        mock_microsoft_oauth_token["userinfo"]["email"] = existing_microsoft_oauth_user.email

        with patch("opendlp.entrypoints.blueprints.auth.oauth.microsoft") as mock_microsoft:
            mock_microsoft.authorize_access_token.return_value = mock_microsoft_oauth_token

            response = client.get("/auth/login/microsoft/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/backoffice/dashboard"

        # Verify user is logged in
        with client.session_transaction() as session:
            assert "_user_id" in session
            assert session["_user_id"] == existing_microsoft_oauth_user.get_id()


class TestMicrosoftOAuthAccountLinking:
    """Test Microsoft OAuth account linking flows."""

    def test_link_microsoft_to_password_account_success(
        self, client: FlaskClient, existing_password_user: User, mock_microsoft_oauth_token, postgres_session_factory
    ):
        """Test linking Microsoft OAuth to existing password account."""
        # Login as password user
        with client.session_transaction() as session:
            session["_user_id"] = existing_password_user.get_id()

        # Update mock token to match user's email
        mock_microsoft_oauth_token["userinfo"]["email"] = existing_password_user.email

        # Step 1: Initiate linking
        with patch("opendlp.entrypoints.blueprints.profile.oauth.microsoft") as mock_microsoft:
            mock_response = Response("", status=302, headers={"Location": "https://login.microsoftonline.com/oauth"})
            mock_microsoft.authorize_redirect.return_value = mock_response

            response = client.get("/profile/link-microsoft", follow_redirects=False)
            assert response.status_code == 302
            redirect_uri = mock_microsoft.authorize_redirect.call_args.args[0]
            assert redirect_uri.endswith("/profile/link-microsoft/callback")

        # Step 2: Complete OAuth callback
        with patch("opendlp.entrypoints.blueprints.profile.oauth.microsoft") as mock_microsoft:
            mock_microsoft.authorize_access_token.return_value = mock_microsoft_oauth_token

            response = client.get("/profile/link-microsoft/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/profile"

        # Verify user now has Microsoft OAuth linked
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get(existing_password_user.id)
            assert user is not None
            assert user.oauth_provider == "microsoft"
            assert user.oauth_id == "microsoft-oauth-id-67890"
            assert user.password_hash is not None  # Still has password


class TestOAuthProviderReplacement:
    """Test single OAuth provider choice - replacing one provider with another."""

    def test_link_microsoft_replaces_google(
        self,
        client: FlaskClient,
        existing_google_oauth_user_for_replacement: User,
        mock_microsoft_oauth_token,
        postgres_session_factory,
    ):
        """Test that linking Microsoft OAuth replaces existing Google OAuth."""
        # Login as Google OAuth user
        with client.session_transaction() as session:
            session["_user_id"] = existing_google_oauth_user_for_replacement.get_id()

        # Update mock token to match user's email
        mock_microsoft_oauth_token["userinfo"]["email"] = existing_google_oauth_user_for_replacement.email

        # Initiate Microsoft linking (should show warning that Google will be replaced)
        with patch("opendlp.entrypoints.blueprints.profile.oauth.microsoft") as mock_microsoft:
            mock_response = Response("", status=302, headers={"Location": "https://login.microsoftonline.com/oauth"})
            mock_microsoft.authorize_redirect.return_value = mock_response

            response = client.get("/profile/link-microsoft", follow_redirects=False)
            # Should show info that OAuth is already linked, but the logic allows replacement
            # The actual replacement happens in the callback

            assert response.status_code == 302
            assert response.headers["Location"] == "https://login.microsoftonline.com/oauth"

        # Complete OAuth callback - this should replace Google with Microsoft
        with patch("opendlp.entrypoints.blueprints.profile.oauth.microsoft") as mock_microsoft:
            mock_microsoft.authorize_access_token.return_value = mock_microsoft_oauth_token

            response = client.get("/profile/link-microsoft/callback", follow_redirects=False)

            assert response.status_code == 302
            assert response.headers["Location"] == "/profile"

        # Verify provider was replaced
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            user = uow.users.get(existing_google_oauth_user_for_replacement.id)
            assert user is not None
            assert user.oauth_provider == "microsoft"  # Changed from google to microsoft
            assert user.oauth_id == "microsoft-oauth-id-67890"  # New OAuth ID
            # Password should still be None if user didn't have one
            assert user.password_hash is None
