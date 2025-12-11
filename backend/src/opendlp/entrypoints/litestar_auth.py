"""ABOUTME: Litestar authentication configuration using SessionAuth
ABOUTME: Replaces Flask-Login with Litestar's session-based authentication"""

import uuid
from typing import Any

from litestar.connection import ASGIConnection
from litestar.middleware.session.server_side import ServerSideSessionConfig
from litestar.security.session_auth import SessionAuth

from opendlp import bootstrap
from opendlp.config import FlaskBaseConfig, RedisCfg
from opendlp.domain.users import User


def retrieve_user_from_session(session: dict[str, Any], _: ASGIConnection) -> User | None:
    """
    Load user from session data.

    This replaces Flask-Login's user_loader callback.
    The user_id is stored in the session, and we load the user from the database.
    """
    user_id_str = session.get("user_id")
    if not user_id_str:
        return None

    try:
        user_uuid = uuid.UUID(user_id_str)
        uow = bootstrap.bootstrap()
        with uow:
            db_user = uow.users.get(user_uuid)
            if db_user:
                # Return detached copy to avoid session issues
                user = db_user.create_detached_copy()
                assert isinstance(user, User)
                return user
            return None
    except (ValueError, TypeError):
        return None


def create_session_auth_config(config: FlaskBaseConfig) -> SessionAuth[User, Any]:
    """
    Create SessionAuth configuration for Litestar.

    This sets up Redis-backed server-side sessions and authentication middleware.
    """
    # Get Redis configuration
    redis_cfg = RedisCfg.from_env()

    # Create Redis URL for the store
    redis_url = redis_cfg.to_url()

    # Configure server-side sessions with Redis backend
    # The store parameter expects a Redis URL string
    session_config = ServerSideSessionConfig(store=redis_url)

    # Configure authentication with redirect to login for unauthorized access
    session_auth: SessionAuth[User, Any] = SessionAuth(
        retrieve_user_handler=retrieve_user_from_session,
        session_backend_config=session_config,
        exclude=[
            "/auth/login",
            "/auth/logout",
            "/auth/register",
            "/auth/register/{invite_code:str}",
            "/static/*",
            "/_health",
            "/",  # Landing page is public
        ],
    )

    return session_auth
