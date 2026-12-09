"""ABOUTME: Small helpers routes share for answering htmx requests
ABOUTME: Detects an htmx request, redirects so htmx loads the page, and renders flashes out of band"""

from flask import make_response, redirect, render_template_string, request
from flask.typing import ResponseReturnValue

# The page's floating alerts, appended out of band so an htmx response that is
# not a full page can still carry a flash message.
_FLASHES_OOB = (
    '{% from "backoffice/components/floating_alerts.html" import floating_alerts %}{{ floating_alerts(oob=true) }}'
)


def is_htmx() -> bool:
    """True when the current request was made by htmx."""
    return request.headers.get("HX-Request") == "true"


def htmx_redirect(location: str) -> ResponseReturnValue:
    """Redirect, telling htmx to load the page rather than swap it into the element that asked.

    A plain 302 in answer to an htmx request is followed by htmx, and the whole
    target page is swapped into the fragment that made the request.
    """
    if is_htmx():
        response = make_response("", 200)
        response.headers["HX-Redirect"] = location
        return response
    return redirect(location)


def render_flashes_oob() -> str:
    """Any flashed messages, rendered to be appended out of band to the page's floating alerts."""
    return render_template_string(_FLASHES_OOB)
