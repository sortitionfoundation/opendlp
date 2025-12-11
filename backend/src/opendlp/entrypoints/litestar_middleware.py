"""ABOUTME: Litestar middleware for request/response processing
ABOUTME: Provides middleware for structlog context, cache control, and proxy header handling"""

import uuid

import structlog
from litestar.middleware import AbstractMiddleware, DefineMiddleware
from litestar.types import Receive, Scope, Send

from opendlp.domain.users import User


class StructlogContextMiddleware(AbstractMiddleware):
    """
    Middleware to add structlog context for each request.

    Adds:
    - request_id: UUID for tracking all log messages for a request
    - view: The request path
    - peer: The origin of the request (considering proxy headers)
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process request and add structlog context."""
        if scope["type"] == "http":
            # Clear any existing context
            structlog.contextvars.clear_contextvars()

            # Add new context
            request_path = scope.get("path", "")

            # Get client IP, considering X-Forwarded-For header
            client = scope.get("client")
            peer = client[0] if client else "unknown"

            # Check for X-Forwarded-For header
            headers = dict(scope.get("headers", []))
            forwarded_for = headers.get(b"x-forwarded-for")
            if forwarded_for:
                # Use the first IP in the X-Forwarded-For chain
                peer = forwarded_for.decode("utf-8").split(",")[0].strip()

            structlog.contextvars.bind_contextvars(
                view=request_path,
                request_id=str(uuid.uuid4()),
                peer=peer,
            )

        await self.app(scope, receive, send)


class CacheControlMiddleware(AbstractMiddleware):
    """
    Middleware to add no-cache headers for authenticated users.

    This prevents browsers from caching pages that contain user-specific or
    sensitive information when a user is logged in.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process request and add cache control headers for authenticated users."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: dict) -> None:
            """Wrap send to modify response headers."""
            if message["type"] == "http.response.start":
                # Check if user is authenticated by looking at the scope
                # The session auth middleware adds the user to scope["user"]
                user = scope.get("user")

                if user and isinstance(user, User):
                    # Add no-cache headers for authenticated users
                    headers = list(message.get("headers", []))
                    headers.extend([
                        (b"cache-control", b"no-cache, no-store, must-revalidate"),
                        (b"pragma", b"no-cache"),
                        (b"expires", b"0"),
                    ])
                    message["headers"] = headers

            await send(message)

        await self.app(scope, receive, send_wrapper)


def create_middleware_config() -> list[DefineMiddleware]:
    """
    Create middleware configuration for Litestar app.

    Returns:
        List of middleware configurations in order of execution
    """
    return [
        DefineMiddleware(StructlogContextMiddleware),
        DefineMiddleware(CacheControlMiddleware),
    ]
