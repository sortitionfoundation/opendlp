"""ABOUTME: Rendering seam for database-stored email templates
ABOUTME: Lenient sandboxed rendering that records missing variables for later review"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from jinja2 import TemplateError, TemplateSyntaxError, Undefined, meta
from jinja2.sandbox import SandboxedEnvironment

from opendlp.domain.html_to_text import html_to_text
from opendlp.translations import gettext as _

_PARSE_ENV = SandboxedEnvironment(autoescape=True)


@dataclass(frozen=True)
class RenderedEmail:
    """The result of rendering an email template against a context."""

    subject: str
    html_body: str
    text_body: str
    missing_variables: list[str]


def _recording_environment(autoescape: bool, missing: list[str]) -> SandboxedEnvironment:
    class _RecordingUndefined(Undefined):
        """Renders blank and records its name, however deep the template reaches into it.

        Looking something up on it - ``{{ recipient.first_name }}`` or
        ``{{ recipient["first_name"] }}`` - gives another one named by the whole
        path, rather than raising as Jinja's own Undefined does. A template that
        names something the email does not have then still renders, and the path
        it wrote is what gets recorded.
        """

        def _record(self) -> None:
            name = self._undefined_name
            if name and name not in missing:
                missing.append(name)

        def _child(self, key: Any) -> _RecordingUndefined:
            parent = self._undefined_name
            name = f"{parent}.{key}" if parent else str(key)
            return _RecordingUndefined(name=name)

        def __getattr__(self, name: str) -> Any:
            # Python and Jinja probe for dunders and underscored names to find out
            # what an object supports; answering with an undefined would mislead them.
            if name.startswith("_"):
                raise AttributeError(name)
            return self._child(name)

        # Undefined declares __getitem__ as taking anything and never returning,
        # which no lookup that returns can match; Jinja's ChainableUndefined does the same.
        def __getitem__(self, key: Any) -> _RecordingUndefined:  # type: ignore[override]
            return self._child(key)

        def __str__(self) -> str:
            self._record()
            return ""

        def __html__(self) -> str:
            self._record()
            return ""

    return SandboxedEnvironment(autoescape=autoescape, undefined=_RecordingUndefined)


# The errors a template's own content can cause, rather than a fault in OpenDLP:
# Jinja's (syntax, an undefined name called or added to, the sandbox refusing),
# and Python's from an expression such as {{ project.title + 1 }}.
_TEMPLATE_CONTENT_ERRORS = (TemplateError, TypeError, ValueError, ArithmeticError)


class EmailTemplateRenderError(Exception):
    """Raised when an email's subject or body cannot be rendered, with what went wrong.

    The message says which part failed and gives Jinja's or Python's own words for
    why, written for the organiser who wrote the template.
    """

    def user_msg(self) -> str:
        """The message, which is written to be read by an organiser.

        Defined here rather than through the service layer's CuratedMessage, which
        the domain does not import; see RegistrationPageNotReady.
        """
        return str(self)


def _syntax_message(in_subject: bool, error: TemplateSyntaxError) -> str:
    if in_subject:
        return _(
            "The email subject has a template syntax error on line %(line)s: %(error)s",
            line=error.lineno,
            error=error.message or "",
        )
    return _(
        "The email body has a template syntax error on line %(line)s: %(error)s",
        line=error.lineno,
        error=error.message or "",
    )


def _render_message(in_subject: bool, error: Exception) -> str:
    if in_subject:
        return _("The email subject could not be filled in: %(error)s", error=str(error))
    return _("The email body could not be filled in: %(error)s", error=str(error))


def _render_part(source: str, *, in_subject: bool, missing: list[str], context: Mapping[str, Any]) -> str:
    environment = _recording_environment(autoescape=not in_subject, missing=missing)
    try:
        return environment.from_string(source).render(**context)
    except TemplateSyntaxError as exc:
        raise EmailTemplateRenderError(_syntax_message(in_subject, exc)) from exc
    except _TEMPLATE_CONTENT_ERRORS as exc:
        raise EmailTemplateRenderError(_render_message(in_subject, exc)) from exc


def render_template_string(subject: str, body_html: str, context: Mapping[str, Any]) -> RenderedEmail:
    """Render the subject and body, leaving a name the context lacks blank and recording it.

    Raises EmailTemplateRenderError when the subject or body cannot be rendered at all.
    """
    missing: list[str] = []
    rendered_subject = _render_part(subject, in_subject=True, missing=missing, context=context)
    rendered_html = _render_part(body_html, in_subject=False, missing=missing, context=context)
    return RenderedEmail(
        subject=rendered_subject,
        html_body=rendered_html,
        text_body=html_to_text(rendered_html),
        missing_variables=sorted(set(missing)),
    )


def _syntax_error(source: str) -> TemplateSyntaxError | None:
    try:
        _PARSE_ENV.parse(source)
    except TemplateSyntaxError as exc:
        return exc
    return None


def undeclared_variables(subject: str, body_html: str) -> list[str]:
    """The names the subject and body read but never set, sorted, such as ``recipient``.

    A loop variable or a ``{% set %}`` is not one. Empty if either does not parse:
    a syntax error is reported on its own.
    """
    try:
        names = meta.find_undeclared_variables(_PARSE_ENV.parse(subject))
        names |= meta.find_undeclared_variables(_PARSE_ENV.parse(body_html))
    except TemplateSyntaxError:
        return []
    return sorted(names)


def template_syntax_problems(subject: str, body_html: str) -> list[str]:
    problems: list[str] = []
    if subject_error := _syntax_error(subject):
        problems.append(_syntax_message(True, subject_error))
    if body_error := _syntax_error(body_html):
        problems.append(_syntax_message(False, body_error))
    return problems
