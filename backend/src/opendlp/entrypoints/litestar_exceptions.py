"""ABOUTME: Litestar exception handlers for HTTP errors
ABOUTME: Provides custom error pages for 403, 404, and 500 errors"""

from litestar import Request
from litestar.exceptions import NotAuthorizedException, NotFoundException, PermissionDeniedException
from litestar.response import Redirect, Template


def not_authorized_handler(request: Request, exc: NotAuthorizedException) -> Redirect:
    """
    Handle 401 Not Authorized errors by redirecting to login.

    Args:
        request: The Litestar request object
        exc: The NotAuthorizedException instance

    Returns:
        Redirect response to login page
    """
    return Redirect(path="/auth/login")


def not_found_handler(request: Request, exc: NotFoundException) -> Template:
    """
    Handle 404 Not Found errors.

    Args:
        request: The Litestar request object
        exc: The NotFoundException instance

    Returns:
        Template response with 404 error page
    """
    return Template("errors/404.html", status_code=404)


def forbidden_handler(request: Request, exc: PermissionDeniedException) -> Template:
    """
    Handle 403 Forbidden errors.

    Args:
        request: The Litestar request object
        exc: The PermissionDeniedException instance

    Returns:
        Template response with 403 error page
    """
    return Template("errors/403.html", status_code=403)


def internal_server_error_handler(request: Request, exc: Exception) -> Template:
    """
    Handle 500 Internal Server errors.

    Args:
        request: The Litestar request object
        exc: The Exception instance

    Returns:
        Template response with 500 error page
    """
    if request.app.logger:
        request.app.logger.error(f"Server Error: {exc}")

    return Template("errors/500.html", status_code=500)
