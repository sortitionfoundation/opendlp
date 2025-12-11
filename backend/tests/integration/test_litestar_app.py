"""ABOUTME: Integration tests for Litestar application factory and routing
ABOUTME: Tests Litestar app creation, configuration, controllers, and error handlers"""

import uuid

import pytest
from litestar import Litestar
from litestar.testing import TestClient

from opendlp.entrypoints.litestar_app import create_app


class TestLitestarApp:
    """Test Litestar application factory and basic functionality."""

    def test_create_app_returns_litestar_instance(self) -> None:
        """Test that create_app returns a Litestar instance."""
        app = create_app("testing")
        assert isinstance(app, Litestar)

    def test_create_app_loads_test_config(self) -> None:
        """Test that create_app loads the correct configuration."""
        app = create_app("testing")
        # Litestar stores debug flag directly on app
        # In testing mode, debug should be False
        assert app.debug is False

    def test_create_app_registers_controllers(self) -> None:
        """Test that controllers are registered."""
        app = create_app("testing")
        # Check that routes exist by looking at the route handlers
        routes = [route.path for route in app.routes]
        assert "/" in routes  # Main controller
        assert "/auth/login" in routes  # Auth controller
        assert "/admin" in routes or any("/admin" in r for r in routes)  # Admin controller

    def test_main_routes_exist(self) -> None:
        """Test that main routes are accessible."""
        app = create_app("testing")
        with TestClient(app=app) as client:
            # Test index route
            response = client.get("/")
            assert response.status_code == 200

    def test_auth_routes_exist(self) -> None:
        """Test that auth routes are accessible."""
        app = create_app("testing")
        with TestClient(app=app) as client:
            # Test login route (GET)
            response = client.get("/auth/login")
            assert response.status_code == 200

            # Test register route (GET)
            response = client.get("/auth/register")
            assert response.status_code == 200

    def test_error_handlers_registered(self) -> None:
        """Test that error handlers are properly registered."""
        app = create_app("testing")

        with TestClient(app=app) as client:
            # Test 404 handler
            response = client.get("/nonexistent-route")
            assert response.status_code == 404
            assert b"Page Not Found" in response.content or b"404" in response.content


class TestMainController:
    """Test main controller routes."""

    @pytest.fixture
    def client(self) -> TestClient:
        """Create test client."""
        app = create_app("testing")
        return TestClient(app=app)

    def test_index_route(self, client: TestClient) -> None:
        """Test index route returns landing page."""
        response = client.get("/")
        assert response.status_code == 200
        assert b"OpenDLP" in response.content

    def test_dashboard_requires_login(self, client: TestClient) -> None:
        """Test dashboard route requires authentication."""
        response = client.get("/dashboard", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]


class TestAuthController:
    """Test auth controller routes."""

    @pytest.fixture
    def client(self) -> TestClient:
        """Create test client."""
        app = create_app("testing")
        return TestClient(app=app)

    def test_login_get(self, client: TestClient) -> None:
        """Test login GET request shows login form."""
        response = client.get("/auth/login")
        assert response.status_code == 200
        assert b"Sign in" in response.content

    def test_register_get(self, client: TestClient) -> None:
        """Test register GET request shows registration form."""
        response = client.get("/auth/register")
        assert response.status_code == 200
        assert b"Register" in response.content

    def test_register_with_invite_code_in_url(self, client: TestClient) -> None:
        """Test register route with invite code in URL."""
        response = client.get("/auth/register/TEST123")
        assert response.status_code == 200
        assert b"Register" in response.content

    def test_login_post_missing_credentials(self, client: TestClient) -> None:
        """Test login POST with missing credentials."""
        response = client.post("/auth/login", data={})
        assert response.status_code == 200  # Returns form with error
        # Would check for flash message in full integration

    def test_register_post_missing_fields(self, client: TestClient) -> None:
        """Test register POST with missing fields."""
        response = client.post(
            "/auth/register",
            data={
                "first_name": "Test",
                # Missing other required fields (email, password, etc.)
            },
        )
        assert response.status_code == 200  # Returns form with error


class TestAdminController:
    """Test admin controller routes."""

    @pytest.fixture
    def client(self) -> TestClient:
        """Create test client."""
        app = create_app("testing")
        return TestClient(app=app)

    def test_admin_users_route_requires_login(self, client: TestClient) -> None:
        """Test admin users list route requires authentication."""
        response = client.get("/admin/users", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_view_user_route_requires_login(self, client: TestClient) -> None:
        """Test admin view user route requires authentication."""
        user_id = uuid.uuid4()
        response = client.get(f"/admin/users/{user_id}", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_edit_user_route_requires_login(self, client: TestClient) -> None:
        """Test admin edit user route requires authentication."""
        user_id = uuid.uuid4()
        response = client.get(f"/admin/users/{user_id}/edit", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_invites_list_route_requires_login(self, client: TestClient) -> None:
        """Test admin invites list route requires authentication."""
        response = client.get("/admin/invites", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_create_invite_route_requires_login(self, client: TestClient) -> None:
        """Test admin create invite route requires authentication."""
        response = client.get("/admin/invites/create", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_view_invite_route_requires_login(self, client: TestClient) -> None:
        """Test admin view invite route requires authentication."""
        invite_id = uuid.uuid4()
        response = client.get(f"/admin/invites/{invite_id}", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_revoke_invite_route_requires_login(self, client: TestClient) -> None:
        """Test admin revoke invite route requires authentication."""
        invite_id = uuid.uuid4()
        response = client.post(f"/admin/invites/{invite_id}/revoke", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]

    def test_admin_cleanup_invites_route_requires_login(self, client: TestClient) -> None:
        """Test admin cleanup invites route requires authentication."""
        response = client.post("/admin/invites/cleanup", follow_redirects=False)
        # Should redirect to login
        assert response.status_code == 302
        assert "/auth/login" in response.headers["location"]


class TestErrorHandlers:
    """Test error handlers."""

    @pytest.fixture
    def client(self) -> TestClient:
        """Create test client."""
        app = create_app("testing")
        return TestClient(app=app)

    def test_404_handler(self, client: TestClient) -> None:
        """Test 404 error handler."""
        response = client.get("/does-not-exist")
        assert response.status_code == 404
        assert b"404" in response.content or b"Not Found" in response.content

    def test_404_handler_returns_proper_template(self, client: TestClient) -> None:
        """Test 404 handler uses proper template."""
        response = client.get("/invalid-route")
        assert response.status_code == 404
        # Should contain elements from our 404 template
        assert b"Page Not Found" in response.content or b"404" in response.content


class TestConfiguration:
    """Test application configuration handling."""

    def test_development_config(self) -> None:
        """Test development configuration."""
        import os

        # Save current env and set to development for this test
        original_env = os.environ.get("FLASK_ENV")
        original_debug = os.environ.get("DEBUG")
        try:
            os.environ["FLASK_ENV"] = "development"
            if original_debug is not None:  # pragma: no cover
                del os.environ["DEBUG"]
            app = create_app("development")
            assert app.debug is False  # Unless explicitly set
        finally:
            # Restore original environment
            if original_env is not None:  # pragma: no cover
                os.environ["FLASK_ENV"] = original_env
            elif "FLASK_ENV" in os.environ:  # pragma: no cover
                del os.environ["FLASK_ENV"]
            if original_debug is not None:  # pragma: no cover
                os.environ["DEBUG"] = original_debug

    def test_testing_config(self) -> None:
        """Test testing configuration."""
        app = create_app("testing")
        # Litestar doesn't have TESTING config, but debug should be False in testing
        assert app.debug is False
