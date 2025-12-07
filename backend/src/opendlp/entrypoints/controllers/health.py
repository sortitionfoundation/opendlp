"""ABOUTME: Health check controller for monitoring and verification
ABOUTME: Simple route to verify the Litestar application is running"""

from litestar import Controller, get


class HealthController(Controller):
    """Health check routes."""

    path = "/_health"

    @get("/", sync_to_thread=False)
    def health_check(self) -> dict[str, str]:
        """Health check endpoint."""
        return {"status": "ok"}
