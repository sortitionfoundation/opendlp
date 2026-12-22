"""ABOUTME: RegistrationPage domain model for assembly registration pages
ABOUTME: Holds page config plus the HTML source that supplies the intro and the registration form"""

import html as html_lib
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from jinja2 import StrictUndefined, TemplateSyntaxError, meta
from jinja2.sandbox import SandboxedEnvironment
from markupsafe import Markup

from opendlp.domain.html_default_classes import apply_default_govuk_classes
from opendlp.domain.registration_content_block import RegistrationContentBlock, form_items
from opendlp.domain.respondent_field_schema import (
    BOOL_TYPES,
    FieldOnRegistrationPage,
    FieldType,
    RespondentFieldDefinition,
)
from opendlp.domain.validators import InvalidSlug, SlugError, UrlSlugValidator
from opendlp.domain.value_objects import ContentStyle
from opendlp.translations import gettext as _
from opendlp.translations import lazy_gettext as _l

_SANDBOX_ENV = SandboxedEnvironment(autoescape=True, undefined=StrictUndefined)

REQUIRED_TOKENS = ("csrf_form_element", "form_action")

STARTER_THANK_YOU_HTML = """\
<div class="govuk-grid-row">
    <div class="govuk-grid-column-two-thirds" style="float: none; margin: 0 auto;">
        <div class="govuk-panel govuk-panel--confirmation">
            <h1 class="govuk-panel__title">Thank you for registering</h1>
            <p class="govuk-panel__body">Your registration has been received</p>
        </div>
        <p class="govuk-body">We'll be in touch.</p>
        <p class="govuk-body"><a class="govuk-link" href="{{ restart_url }}">Start a new registration</a></p>
    </div>
</div>
"""

# project_title and project_question are the names the interface uses; the
# assembly_ spellings keep pages written before the rename working.
THANK_YOU_VARIABLES = ("project_title", "project_question", "assembly_title", "assembly_question", "restart_url")


class RegistrationPageSource(Enum):
    HTML = "html"


class RegistrationPageStatus(Enum):
    """Lifecycle state of a RegistrationPage.

    TEST loads publicly at the page slug; submissions are recorded as test
    submissions. PUBLISHED is live; submissions go into the selection pool.
    CLOSED redirects visitors to the registration-closed page.
    """

    TEST = "TEST"
    PUBLISHED = "PUBLISHED"
    CLOSED = "CLOSED"


class RegistrationSummary(Enum):
    """Where a project's registration stands, taken over all its registration pages."""

    PUBLISHED = "published"
    TEST = "test"
    CLOSED = "closed"
    NONE = "none"


registration_summary_labels = {
    RegistrationSummary.PUBLISHED: _l("Published"),
    RegistrationSummary.TEST: _l("Test"),
    RegistrationSummary.CLOSED: _l("Closed"),
    RegistrationSummary.NONE: _l("No page"),
}


def summarise_registration(statuses: Iterable[RegistrationPageStatus]) -> RegistrationSummary:
    """One word for a project's registration, from the statuses of all its pages.

    The liveliest page speaks for the project: published if any page is, else
    test if any page is, else closed if it has pages at all, else none. A
    project taking registrations through one page in four languages is taking
    registrations.
    """
    seen = set(statuses)
    if RegistrationPageStatus.PUBLISHED in seen:
        return RegistrationSummary.PUBLISHED
    if RegistrationPageStatus.TEST in seen:
        return RegistrationSummary.TEST
    if RegistrationPageStatus.CLOSED in seen:
        return RegistrationSummary.CLOSED
    return RegistrationSummary.NONE


class RegistrationPageAction(Enum):
    """Type of action a RegistrationPageActivity records."""

    CREATE = "CREATE"
    EDIT = "EDIT"
    PUBLISH = "PUBLISH"
    UNPUBLISH = "UNPUBLISH"
    CLOSE = "CLOSE"
    REOPEN = "REOPEN"


class RegistrationPageNotReady(Exception):
    """Raised when a registration page is not ready to be published."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))

    def user_msg(self) -> str:
        """The readiness problems, which are written to be read by an organiser.

        Defines the method callers duck-type on directly. It cannot use the service
        layer's CuratedMessage mixin - the domain does not import from the service
        layer - and being outside the OpenDLPError tree, the mixin's curated_msg()
        hook would never be consulted anyway.
        """
        return str(self)


@dataclass(frozen=True)
class RegistrationPageActivity:
    """A timestamped entry in a RegistrationPage's audit log."""

    text: str
    author_id: uuid.UUID
    created_at: datetime
    action: RegistrationPageAction = RegistrationPageAction.EDIT

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "author_id": str(self.author_id),
            "created_at": self.created_at.isoformat(),
            "action": self.action.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RegistrationPageActivity:
        try:
            action = RegistrationPageAction(data.get("action", RegistrationPageAction.EDIT.value))
        except ValueError:
            action = RegistrationPageAction.EDIT
        return cls(
            text=data["text"],
            author_id=uuid.UUID(data["author_id"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            action=action,
        )


def find_thank_you_problems(thank_you_html: str) -> list[str]:
    """Why this thank-you HTML cannot be shown: a syntax error, or a variable other
    than THANK_YOU_VARIABLES."""
    try:
        parsed = _SANDBOX_ENV.parse(thank_you_html)
    except TemplateSyntaxError as e:
        return [
            _(
                "The thank-you page has a template syntax error on line %(line)s: %(detail)s",
                line=e.lineno,
                detail=e.message or "",
            )
        ]
    unknown = sorted(meta.find_undeclared_variables(parsed) - set(THANK_YOU_VARIABLES))
    return [
        _("The thank-you page uses %(variable)s, which it does not offer", variable=f"{{{{ {name} }}}}")
        for name in unknown
    ]


@dataclass(frozen=True)
class ThankYouContext:
    """Values substituted into a page's own thank-you HTML - one per THANK_YOU_VARIABLES.

    Nothing about the respondent: the thank-you page is a plain GET after a
    redirect, and does not know who just registered.
    """

    assembly_title: str = ""
    assembly_question: str = ""
    restart_url: str = ""


@dataclass(frozen=True)
class RenderContext:
    """Values substituted into the intro and form HTML at render time.

    ``csrf_form_element`` and ``form_action`` are always populated.
    ``assembly_title`` and ``assembly_question`` are optional copy that
    authors can drop into either HTML via ``{{ assembly_title }}`` and
    ``{{ assembly_question }}``; they default to empty so callers that
    don't have an Assembly handy can omit them. The remaining fields
    carry validation state from a failed POST: ``values`` pre-fills
    field inputs, ``errors`` maps field keys to per-field error
    messages, and ``form_level_errors`` holds cross-field messages
    shown via the ``form_errors()`` helper.
    """

    csrf_form_element: str
    form_action: str
    assembly_title: str = ""
    assembly_question: str = ""
    values: dict[str, str] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    form_level_errors: list[str] = field(default_factory=list)


@runtime_checkable
class HtmlSource(Protocol):
    """Common interface for the source types that supply a page's intro and form HTML."""

    def render(self, ctx: RenderContext) -> str:
        """Render the HTML from this Source, using the provided context"""
        ...

    def readiness_problems(self) -> list[str]:
        """
        Check if the source is ready to be used.
        If yes, return empty list.
        If not, return list of strings giving the problems that have to be resolved.
        """
        ...


def _validated_slug(slug: str, field: str) -> str:
    if slug:
        try:
            UrlSlugValidator().validate(slug)
        except InvalidSlug as e:
            raise SlugError(field=field, reason=e.reason, message=str(e)) from e
    return slug


class RegistrationPage:
    """Registration page configuration for an assembly."""

    def __init__(
        self,
        assembly_id: uuid.UUID,
        url_slug: str = "",
        short_url_slug: str = "",
        status: RegistrationPageStatus = RegistrationPageStatus.TEST,
        source_type: RegistrationPageSource = RegistrationPageSource.HTML,
        thank_you_html: str = "",
        thank_you_use_default: bool = True,
        activity: list[RegistrationPageActivity] | None = None,
        registration_page_id: uuid.UUID | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        auto_reply_email_template_id: uuid.UUID | None = None,
        name: str = "",
        language: str = "",
        auto_reply_enabled: bool = True,
    ):
        now = datetime.now(UTC)
        self.id = registration_page_id or uuid.uuid4()
        self.assembly_id = assembly_id
        self.name = name.strip()
        self.language = language.strip()
        self.url_slug = _validated_slug(url_slug, field="url_slug")
        self.short_url_slug = _validated_slug(short_url_slug, field="short_url_slug")
        self.status = status
        self.source_type = source_type
        self.thank_you_html = thank_you_html
        # True shows the standard, translated thank-you page. The page's own
        # HTML is kept while it is, so the author can switch back to it.
        self.thank_you_use_default = thank_you_use_default
        self.auto_reply_email_template_id = auto_reply_email_template_id
        self.auto_reply_enabled = auto_reply_enabled
        self.activity: list[RegistrationPageActivity] = list(activity) if activity else []
        self.created_at = created_at or now
        self.updated_at = updated_at or now

    def has_ever_been_published(self) -> bool:
        return any(a.action == RegistrationPageAction.PUBLISH for a in self.activity)

    def last_published_at(self) -> datetime | None:
        """When the page most recently went live, or None if never published."""
        stamps = [a.created_at for a in self.activity if a.action == RegistrationPageAction.PUBLISH]
        return max(stamps) if stamps else None

    def can_be_deleted(self) -> bool:
        """True if the page may be deleted outright rather than closed.

        Once a page has been published its slug has been in the world - on
        invites, QR codes and printed materials - so the row must survive to keep
        those URLs resolving. Status is checked as well as the activity log: a
        page that arrived at PUBLISHED or CLOSED without an activity entry (an
        import, say) is just as public as one that got there through publish().
        Callers must additionally check that no respondent registered through the
        page; that needs repository access.
        """
        return self.status == RegistrationPageStatus.TEST and not self.has_ever_been_published()

    def rename(self, name: str) -> None:
        self.name = name.strip()
        self.updated_at = datetime.now(UTC)

    def set_language(self, language: str) -> None:
        self.language = language.strip()
        self.updated_at = datetime.now(UTC)

    @property
    def slugs_frozen(self) -> bool:
        """Slugs are editable only while in TEST. PUBLISHED locks live URLs;
        CLOSED stays locked because invites and QR codes from the published
        period are still in the world and the closed-page redirect needs
        the original slug to keep working."""
        return self.status != RegistrationPageStatus.TEST

    def update_slugs(
        self, url_slug: str | None = None, short_url_slug: str | None = None, *, project_archived: bool = False
    ) -> None:
        """Update the URL slugs. Raises while the page is published or closed.

        Except while its project is archived: every page is closed then, and
        changing an address is how an organiser gives it up, or moves it out of
        the way of one another project has taken. They do so knowing that old
        links stop leading here.
        """
        if self.slugs_frozen and not project_archived:
            raise ValueError("Cannot change slugs while the registration page is published or closed")
        if url_slug is not None:
            self.url_slug = _validated_slug(url_slug, field="url_slug")
        if short_url_slug is not None:
            self.short_url_slug = _validated_slug(short_url_slug, field="short_url_slug")
        self.updated_at = datetime.now(UTC)

    def update_thank_you_html(self, thank_you_html: str) -> None:
        self.thank_you_html = thank_you_html
        self.updated_at = datetime.now(UTC)

    def set_thank_you_use_default(self, use_default: bool) -> None:
        self.thank_you_use_default = use_default
        self.updated_at = datetime.now(UTC)

    def thank_you_problems(self) -> list[str]:
        """Why the page's own thank-you HTML cannot be shown. None while the standard page is used."""
        if self.thank_you_use_default:
            return []
        return find_thank_you_problems(self.thank_you_html)

    def render_thank_you(
        self, ctx: ThankYouContext, content_style: ContentStyle, *, use_default: bool | None = None
    ) -> str:
        """The page's own thank-you HTML with its variables filled in, or "" when the
        standard page should be shown instead. Takes the intro's content style.

        `use_default` overrides the page's choice, so an author can look at either
        page; None follows the choice."""
        if self.thank_you_use_default if use_default is None else use_default:
            return ""
        if not self.thank_you_html.strip():
            return ""
        rendered = _SANDBOX_ENV.from_string(self.thank_you_html).render(
            project_title=ctx.assembly_title,
            project_question=ctx.assembly_question,
            assembly_title=ctx.assembly_title,
            assembly_question=ctx.assembly_question,
            restart_url=ctx.restart_url,
        )
        if content_style == ContentStyle.GOVUK:
            rendered = apply_default_govuk_classes(rendered)
        return rendered

    def set_auto_reply_template(self, template_id: uuid.UUID | None) -> None:
        self.auto_reply_email_template_id = template_id
        self.updated_at = datetime.now(UTC)

    def set_auto_reply_enabled(self, enabled: bool) -> None:
        self.auto_reply_enabled = enabled
        self.updated_at = datetime.now(UTC)

    def sends_auto_reply(self) -> bool:
        """True when someone registering through this page is sent the auto-reply."""
        return self.auto_reply_enabled and self.auto_reply_email_template_id is not None

    def readiness_problems(self, source: HtmlSource) -> list[str]:
        """Human-readable reasons the (page, source) combo is not publishable."""
        problems: list[str] = []
        if not self.url_slug:
            problems.append("The registration page needs a URL slug before it can be published")
        problems.extend(source.readiness_problems())
        problems.extend(self.thank_you_problems())
        return problems

    def _append_activity(self, action: RegistrationPageAction, author_id: uuid.UUID, text: str) -> None:
        now = datetime.now(UTC)
        entry = RegistrationPageActivity(text=text, author_id=author_id, created_at=now, action=action)
        self.activity = [*self.activity, entry]
        self.updated_at = now

    def record_create(self, author_id: uuid.UUID) -> None:
        self._append_activity(RegistrationPageAction.CREATE, author_id, "Registration page created")

    def record_clone(self, author_id: uuid.UUID, source_title: str) -> None:
        self._append_activity(RegistrationPageAction.CREATE, author_id, f"Registration page cloned from {source_title}")

    def record_edit(self, author_id: uuid.UUID, text: str) -> None:
        self._append_activity(RegistrationPageAction.EDIT, author_id, text)

    def publish(self, source: HtmlSource, author_id: uuid.UUID, text: str = "") -> None:
        if self.status != RegistrationPageStatus.TEST:
            raise ValueError(f"Cannot publish a registration page in status {self.status.value}")
        problems = self.readiness_problems(source)
        if problems:
            raise RegistrationPageNotReady(problems)
        self.status = RegistrationPageStatus.PUBLISHED
        self._append_activity(RegistrationPageAction.PUBLISH, author_id, text)

    def unpublish(self, author_id: uuid.UUID, text: str = "") -> None:
        if self.status != RegistrationPageStatus.PUBLISHED:
            raise ValueError(f"Cannot unpublish a registration page in status {self.status.value}")
        self.status = RegistrationPageStatus.TEST
        self._append_activity(RegistrationPageAction.UNPUBLISH, author_id, text)

    def close(self, author_id: uuid.UUID, text: str = "", *, from_test: bool = False) -> None:
        """Close the page. Only a published page is closed, unless `from_test` is set.

        `from_test` is for archiving, which closes every page of the project,
        test pages included, so none is left taking test submissions. Reopening
        such a page takes it back to test, not live (see reopen()).
        """
        allowed = {RegistrationPageStatus.PUBLISHED}
        if from_test:
            allowed.add(RegistrationPageStatus.TEST)
        if self.status not in allowed:
            raise ValueError(f"Cannot close a registration page in status {self.status.value}")
        self.status = RegistrationPageStatus.CLOSED
        self._append_activity(RegistrationPageAction.CLOSE, author_id, text)

    def was_closed_from_test(self) -> bool:
        """True if the page was in test, not live, when it was last closed.

        Read from the activity: the lifecycle entry before the last CLOSE. A
        page with no CLOSE recorded (one imported as closed, say) counts as
        closed from live, as every closed page did before test pages could be.
        A CLOSE with nothing recorded before it, as on a page older than the
        activity log, counts as closed from test: reopening it then lands in
        test, where it can be published again, rather than live by surprise.
        """
        lifecycle = [
            entry.action
            for entry in self.activity
            if entry.action
            in (
                RegistrationPageAction.CREATE,
                RegistrationPageAction.PUBLISH,
                RegistrationPageAction.UNPUBLISH,
                RegistrationPageAction.CLOSE,
                RegistrationPageAction.REOPEN,
            )
        ]
        if RegistrationPageAction.CLOSE not in lifecycle:
            return False
        last_close = len(lifecycle) - 1 - lifecycle[::-1].index(RegistrationPageAction.CLOSE)
        before = lifecycle[:last_close]
        return not before or before[-1] in (RegistrationPageAction.CREATE, RegistrationPageAction.UNPUBLISH)

    def reopen(self, source: HtmlSource, author_id: uuid.UUID, text: str = "") -> None:
        """Reopen a closed page: live again, or back to test if it was closed from test."""
        if self.status != RegistrationPageStatus.CLOSED:
            raise ValueError(f"Cannot reopen a registration page in status {self.status.value}")
        if self.was_closed_from_test():
            self.status = RegistrationPageStatus.TEST
            self._append_activity(RegistrationPageAction.REOPEN, author_id, text)
            return
        problems = self.readiness_problems(source)
        if problems:
            raise RegistrationPageNotReady(problems)
        self.status = RegistrationPageStatus.PUBLISHED
        self._append_activity(RegistrationPageAction.REOPEN, author_id, text)

    def is_publicly_loadable(self) -> bool:
        """True if the form should render at the public slug.

        Requires a non-empty ``url_slug`` (a slugless page has no canonical URL
        to render at) and a status of TEST or PUBLISHED. CLOSED redirects
        visitors to the registration-closed page, so it never renders the form.
        """
        if not self.url_slug:
            return False
        return self.status in (RegistrationPageStatus.TEST, RegistrationPageStatus.PUBLISHED)

    def create_detached_copy(self) -> RegistrationPage:
        """Create a detached copy for use outside SQLAlchemy sessions."""
        return RegistrationPage(
            assembly_id=self.assembly_id,
            url_slug=self.url_slug,
            short_url_slug=self.short_url_slug,
            status=self.status,
            source_type=self.source_type,
            thank_you_html=self.thank_you_html,
            thank_you_use_default=self.thank_you_use_default,
            activity=list(self.activity),
            registration_page_id=self.id,
            created_at=self.created_at,
            updated_at=self.updated_at,
            auto_reply_email_template_id=self.auto_reply_email_template_id,
            name=self.name,
            language=self.language,
            auto_reply_enabled=self.auto_reply_enabled,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RegistrationPage):
            return False
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)


class RegistrationPageHtml:
    """The HTML source-of-truth when RegistrationPage.source_type == HTML."""

    def __init__(
        self,
        registration_page_id: uuid.UUID,
        form_html: str = "",
        intro_html: str = "",
        html_id: uuid.UUID | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        content_style: ContentStyle = ContentStyle.GOVUK,
        form_updated_at: datetime | None = None,
        auto_generate_form: bool = False,
    ):
        now = datetime.now(UTC)
        self.id = html_id or uuid.uuid4()
        self.registration_page_id = registration_page_id
        self.form_html = form_html
        self.intro_html = intro_html
        self.content_style = content_style
        self.created_at = created_at or now
        self.updated_at = updated_at or now
        # When the form HTML alone last changed. The "questions changed since the
        # form was saved" warning compares against this, so editing the intro or
        # the style does not hide it.
        self.form_updated_at = form_updated_at or self.updated_at
        # When on, the form HTML is generated from the questions and rebuilt
        # whenever they change; the organiser does not edit it.
        self.auto_generate_form = auto_generate_form

    def set_auto_generate_form(self, on: bool) -> None:
        self.auto_generate_form = on
        self.updated_at = datetime.now(UTC)

    def regenerate_form(
        self, fields: Sequence[RespondentFieldDefinition], blocks: Sequence[RegistrationContentBlock]
    ) -> bool:
        """Replace the form HTML with the form generated from the questions, in this page's style.

        Returns whether the HTML changed. HTML that would not change is left
        alone, ``form_updated_at`` included.
        """
        generated = generate_form_html(self.content_style, fields, blocks)
        if generated == self.form_html:
            return False
        self.update_html(generated)
        return True

    def form_differs_from_generated(
        self, fields: Sequence[RespondentFieldDefinition], blocks: Sequence[RegistrationContentBlock]
    ) -> bool:
        """Whether regenerating the form would change it - so whether turning generation on would lose anything."""
        return generate_form_html(self.content_style, fields, blocks) != self.form_html

    def update_html(self, form_html: str) -> None:
        self.form_html = form_html
        self.updated_at = datetime.now(UTC)
        self.form_updated_at = self.updated_at

    def update_intro_html(self, intro_html: str) -> None:
        self.intro_html = intro_html
        self.updated_at = datetime.now(UTC)

    def update_content_style(self, content_style: ContentStyle) -> None:
        self.content_style = content_style
        self.updated_at = datetime.now(UTC)

    def render(self, ctx: RenderContext) -> str:
        """The intro followed by the form, each rendered as its own template.

        Rendering the two separately keeps a syntax error's line number
        pointing into the box the author typed it in, and stops a block
        opened in the intro from being closed in the form.

        Under the GOV.UK content style the rendered intro gets default GOV.UK
        classes; the form never does, since it carries its own.
        """
        kwargs = _render_kwargs(ctx)
        intro = _SANDBOX_ENV.from_string(self.intro_html).render(**kwargs)
        if self.content_style == ContentStyle.GOVUK:
            intro = apply_default_govuk_classes(intro)
        form = _SANDBOX_ENV.from_string(self.form_html).render(**kwargs)
        # An empty intro contributes nothing, so a page written before intros
        # existed renders byte-for-byte as it always did.
        return intro + "\n" + form if intro else form

    def readiness_problems(self) -> list[str]:
        """Everything stopping the page being published, from the intro and the form alike."""
        return self._intro_problems() + self._form_problems()

    def _intro_problems(self) -> list[str]:
        try:
            _SANDBOX_ENV.parse(self.intro_html)
        except TemplateSyntaxError as e:
            return [f"The intro HTML has a template syntax error on line {e.lineno}: {e.message}"]
        return []

    def _form_problems(self) -> list[str]:
        if not self.form_html.strip():
            return ["The form HTML is empty"]
        try:
            parsed = _SANDBOX_ENV.parse(self.form_html)
        except TemplateSyntaxError as e:
            return [f"The form HTML has a template syntax error on line {e.lineno}: {e.message}"]
        referenced = meta.find_undeclared_variables(parsed)
        return [
            f"The form HTML is missing the {{{{ {token} }}}} placeholder"
            for token in REQUIRED_TOKENS
            if token not in referenced
        ]

    def create_detached_copy(self) -> RegistrationPageHtml:
        """Create a detached copy for use outside SQLAlchemy sessions."""
        return RegistrationPageHtml(
            registration_page_id=self.registration_page_id,
            form_html=self.form_html,
            intro_html=self.intro_html,
            html_id=self.id,
            created_at=self.created_at,
            updated_at=self.updated_at,
            content_style=self.content_style,
            form_updated_at=self.form_updated_at,
            auto_generate_form=self.auto_generate_form,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RegistrationPageHtml):
            return False
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)


def _render_kwargs(ctx: RenderContext) -> dict[str, Any]:
    """The variables and helpers both the intro and the form HTML can use."""
    # csrf_form_element is the hidden <input> built by Flask-WTF (or its
    # CSRF middleware), never user-supplied; wrapping it in Markup so
    # autoescape doesn't escape the angle brackets is safe.
    return {
        "csrf_form_element": Markup(ctx.csrf_form_element),  # noqa: S704
        "form_action": ctx.form_action,
        "project_title": ctx.assembly_title,
        "project_question": ctx.assembly_question,
        "assembly_title": ctx.assembly_title,
        "assembly_question": ctx.assembly_question,
        "value": lambda k: ctx.values.get(k, ""),
        "checked": lambda k, v: "checked" if ctx.values.get(k) == v else "",
        "selected": lambda k, v: "selected" if ctx.values.get(k) == v else "",
        "field_errors": lambda k: _field_errors_html(ctx.errors.get(k, [])),
        "has_error": lambda k: bool(ctx.errors.get(k)),
        "first_error": lambda k: (ctx.errors.get(k) or [""])[0],
        "form_errors": lambda: _form_errors_html(ctx.form_level_errors),
    }


def _field_errors_html(errors: list[str]) -> Markup:
    if not errors:
        return Markup("")
    parts = [Markup('<p class="error">{}</p>').format(msg) for msg in errors]
    return Markup("\n").join(parts)


def _form_errors_html(errors: list[str]) -> Markup:
    if not errors:
        return Markup("")
    items = Markup("").join(Markup("<li>{}</li>").format(msg) for msg in errors)
    return Markup('<ul class="form-errors">{}</ul>').format(items)


def _jinja_str(value: str) -> str:
    # Escape a Python string for embedding inside a single-quoted Jinja string
    # literal. The pair backslash-then-quote in the rendered template lets the
    # Jinja parser see a single literal quote inside the string.
    return value.replace("\\", r"\\").replace("'", r"\'")


def _jinja_call(fn: str, *args: str) -> str:
    quoted = ", ".join(f"'{_jinja_str(a)}'" for a in args)
    return f"{{{{ {fn}({quoted}) }}}}"


def _hint_parts(field: RespondentFieldDefinition, hint_class: str = "hint", tag: str = "p") -> tuple[str, str]:
    """The hint element and the aria-describedby attribute for a field's help_text.

    Both are empty strings when the field has no help text, so callers can
    interpolate them unconditionally.
    """
    if not field.help_text:
        return "", ""
    key = html_lib.escape(field.field_key, quote=True)
    text = html_lib.escape(field.help_text)
    return f'<{tag} class="{hint_class}" id="{key}-hint">{text}</{tag}>', f' aria-describedby="{key}-hint"'


def _render_input(field: RespondentFieldDefinition, input_type: str, required_attr: str) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    value_expr = _jinja_call("value", field.field_key)
    hint_html, aria_attr = _hint_parts(field)
    parts = [f'<label for="{key}">{label}</label>']
    if hint_html:
        parts.append(hint_html)
    parts.append(f'<input type="{input_type}" id="{key}" name="{key}" value="{value_expr}"{aria_attr}{required_attr}>')
    parts.append(_jinja_call("field_errors", field.field_key))
    return parts


def _render_textarea(field: RespondentFieldDefinition, required_attr: str) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    value_expr = _jinja_call("value", field.field_key)
    hint_html, aria_attr = _hint_parts(field)
    parts = [f'<label for="{key}">{label}</label>']
    if hint_html:
        parts.append(hint_html)
    parts.append(f'<textarea id="{key}" name="{key}"{aria_attr}{required_attr}>{value_expr}</textarea>')
    parts.append(_jinja_call("field_errors", field.field_key))
    return parts


def _render_checkbox(field: RespondentFieldDefinition, required_attr: str) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    checked_expr = _jinja_call("checked", field.field_key, "yes")
    hint_html, aria_attr = _hint_parts(field)
    checkbox_html = (
        f'<label><input type="checkbox" id="{key}" name="{key}" value="yes" '
        f"{checked_expr}{aria_attr}{required_attr}> {label}</label>"
    )
    parts = [checkbox_html]
    if hint_html:
        parts.append(hint_html)
    parts.append(_jinja_call("field_errors", field.field_key))
    return parts


def _date_parts() -> list[tuple[str, str, str, str]]:
    """The day, month and year inputs: name suffix, width, escaped label and escaped placeholder.

    The labels and placeholders are translated when the starter form is
    generated, into the organiser's language - the same language as the
    question labels they sit beside, which the organiser typed. The generated
    HTML is theirs to edit from then on, so it carries the words, not a lookup.
    """
    return [
        ("day", "2", html_lib.escape(_("Day")), html_lib.escape(_("DD"), quote=True)),
        ("month", "2", html_lib.escape(_("Month")), html_lib.escape(_("MM"), quote=True)),
        ("year", "4", html_lib.escape(_("Year")), html_lib.escape(_("YYYY"), quote=True)),
    ]


def _render_date(field: RespondentFieldDefinition, required_attr: str) -> list[str]:
    """Day/month/year inputs in one flex row — the shape _date_form_value assembles.

    The inline flex style is the one bit of styling the unstyled generator
    carries, so the three parts share a line before the organiser adds CSS.
    """
    key = html_lib.escape(field.field_key, quote=True)
    legend = html_lib.escape(field.label)
    hint_html, aria_attr = _hint_parts(field)
    parts = [f"<fieldset{aria_attr}>", f"<legend>{legend}</legend>"]
    if hint_html:
        parts.append(hint_html)
    parts.append('<div style="display: flex; gap: 0.5em;">')
    for suffix, size, label, placeholder in _date_parts():
        value_expr = _jinja_call("value", f"{field.field_key}-{suffix}")
        parts.append(
            f"<label>{label} "
            f'<input type="text" inputmode="numeric" name="{key}-{suffix}" size="{size}" '
            f'placeholder="{placeholder}" value="{value_expr}"{required_attr}></label>'
        )
    parts.append("</div>")
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</fieldset>")
    return parts


def _render_choice_radios(field: RespondentFieldDefinition) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    legend = html_lib.escape(field.label)
    hint_html, aria_attr = _hint_parts(field)
    parts = [f"<fieldset{aria_attr}>", f"<legend>{legend}</legend>"]
    if hint_html:
        parts.append(hint_html)
    for i, opt in enumerate(field.options or [], start=1):
        value_attr = html_lib.escape(opt.value, quote=True)
        text = html_lib.escape(opt.value)
        checked_expr = _jinja_call("checked", field.field_key, opt.value)
        opt_aria = ""
        opt_hint = ""
        if opt.help_text:
            hint_id = f"{key}-{i}-item-hint"
            opt_aria = f' aria-describedby="{hint_id}"'
            opt_hint = f'<p class="hint" id="{hint_id}">{html_lib.escape(opt.help_text)}</p>'
        parts.append(
            f'<label><input type="radio" name="{key}" value="{value_attr}" {checked_expr}{opt_aria}> {text}</label>'
        )
        if opt_hint:
            parts.append(opt_hint)
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</fieldset>")
    return parts


def _render_choice_dropdown(field: RespondentFieldDefinition, is_required: bool) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    required_attr = " required" if is_required else ""
    hint_html, aria_attr = _hint_parts(field)
    parts = [f'<label for="{key}">{label}</label>']
    if hint_html:
        parts.append(hint_html)
    parts.append(f'<select id="{key}" name="{key}"{aria_attr}{required_attr}>')
    parts.append('<option value="">— Please choose —</option>')
    for opt in field.options or []:
        value_attr = html_lib.escape(opt.value, quote=True)
        text = html_lib.escape(opt.value)
        selected_expr = _jinja_call("selected", field.field_key, opt.value)
        parts.append(f'<option value="{value_attr}" {selected_expr}>{text}</option>')
    parts.append("</select>")
    parts.append(_jinja_call("field_errors", field.field_key))
    return parts


def _render_field(field: RespondentFieldDefinition) -> list[str]:
    is_required = field.on_registration_page == FieldOnRegistrationPage.YES_REQUIRED
    required_attr = " required" if is_required else ""
    field_type = field.effective_field_type

    if field_type == FieldType.TEXT:
        return _render_input(field, "text", required_attr)
    if field_type == FieldType.EMAIL:
        return _render_input(field, "email", required_attr)
    if field_type == FieldType.INTEGER:
        return _render_input(field, "number", required_attr)
    if field_type == FieldType.LONGTEXT:
        return _render_textarea(field, required_attr)
    if field_type in BOOL_TYPES:
        return _render_checkbox(field, required_attr)
    if field_type == FieldType.CHOICE_RADIO:
        return _render_choice_radios(field)
    if field_type == FieldType.CHOICE_DROPDOWN:
        return _render_choice_dropdown(field, is_required)
    if field_type == FieldType.DATE:
        return _render_date(field, required_attr)
    return _render_input(field, "text", required_attr)


def _render_date_govuk(field: RespondentFieldDefinition, required_attr: str) -> list[str]:
    """The GOV.UK date input pattern: three labelled parts inside a fieldset.

    Uses the ``{key}-day``/``-month``/``-year`` names the submission service's
    _date_form_value already assembles into a single value.
    """
    key = html_lib.escape(field.field_key, quote=True)
    legend = html_lib.escape(field.label)
    hint_html, aria_attr = _hint_parts(field, hint_class="govuk-hint", tag="div")
    parts = [
        '<div class="govuk-form-group">',
        f'<fieldset class="govuk-fieldset" role="group"{aria_attr}>',
        f'<legend class="govuk-fieldset__legend govuk-fieldset__legend--s">{legend}</legend>',
    ]
    if hint_html:
        parts.append(hint_html)
    parts.append(f'<div class="govuk-date-input" id="{key}">')
    for suffix, width, label, placeholder in _date_parts():
        item_id = f"{key}-{suffix}"
        value_expr = _jinja_call("value", f"{field.field_key}-{suffix}")
        parts.append('<div class="govuk-date-input__item">')
        parts.append('<div class="govuk-form-group">')
        parts.append(f'<label class="govuk-label govuk-date-input__label" for="{item_id}">{label}</label>')
        parts.append(
            f'<input class="govuk-input govuk-date-input__input govuk-input--width-{width}" '
            f'type="text" inputmode="numeric" id="{item_id}" name="{item_id}" '
            f'placeholder="{placeholder}" value="{value_expr}"{required_attr}>'
        )
        parts.append("</div>")
        parts.append("</div>")
    parts.append("</div>")
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</fieldset>")
    parts.append("</div>")
    return parts


def _render_input_govuk(field: RespondentFieldDefinition, input_type: str, required_attr: str) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    value_expr = _jinja_call("value", field.field_key)
    hint_html, aria_attr = _hint_parts(field, hint_class="govuk-hint", tag="div")
    parts = [
        '<div class="govuk-form-group">',
        f'<label class="govuk-label" for="{key}">{label}</label>',
    ]
    if hint_html:
        parts.append(hint_html)
    parts.append(
        f'<input class="govuk-input" type="{input_type}" id="{key}" name="{key}" '
        f'value="{value_expr}"{aria_attr}{required_attr}>'
    )
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</div>")
    return parts


def _render_textarea_govuk(field: RespondentFieldDefinition, required_attr: str) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    value_expr = _jinja_call("value", field.field_key)
    hint_html, aria_attr = _hint_parts(field, hint_class="govuk-hint", tag="div")
    parts = [
        '<div class="govuk-form-group">',
        f'<label class="govuk-label" for="{key}">{label}</label>',
    ]
    if hint_html:
        parts.append(hint_html)
    parts.append(
        f'<textarea class="govuk-textarea" id="{key}" name="{key}"{aria_attr}{required_attr}>{value_expr}</textarea>'
    )
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</div>")
    return parts


def _render_checkbox_govuk(field: RespondentFieldDefinition, required_attr: str) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    checked_expr = _jinja_call("checked", field.field_key, "yes")
    hint_html, aria_attr = _hint_parts(field, hint_class="govuk-hint govuk-checkboxes__hint", tag="div")
    parts = [
        '<div class="govuk-form-group">',
        '<div class="govuk-checkboxes" data-module="govuk-checkboxes">',
        '<div class="govuk-checkboxes__item">',
        (
            f'<input class="govuk-checkboxes__input" type="checkbox" id="{key}" name="{key}" value="yes" '
            f"{checked_expr}{aria_attr}{required_attr}>"
        ),
        f'<label class="govuk-label govuk-checkboxes__label" for="{key}">{label}</label>',
    ]
    if hint_html:
        parts.append(hint_html)
    parts.extend([
        "</div>",
        _jinja_call("field_errors", field.field_key),
        "</div>",
        "</div>",
    ])
    return parts


def _render_choice_radios_govuk(field: RespondentFieldDefinition) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    legend = html_lib.escape(field.label)
    hint_html, aria_attr = _hint_parts(field, hint_class="govuk-hint", tag="div")
    parts = [
        '<div class="govuk-form-group">',
        f'<fieldset class="govuk-fieldset" role="group"{aria_attr}>',
        f'<legend class="govuk-fieldset__legend govuk-fieldset__legend--s">{legend}</legend>',
    ]
    if hint_html:
        parts.append(hint_html)
    parts.append('<div class="govuk-radios" data-module="govuk-radios">')
    for i, opt in enumerate(field.options or [], start=1):
        item_id = key if i == 1 else f"{key}-{i}"
        value_attr = html_lib.escape(opt.value, quote=True)
        text = html_lib.escape(opt.value)
        checked_expr = _jinja_call("checked", field.field_key, opt.value)
        opt_aria = ""
        opt_hint = ""
        if opt.help_text:
            # "-item-hint" keeps the id clear of the field-level "{key}-hint".
            hint_id = f"{item_id}-item-hint"
            opt_aria = f' aria-describedby="{hint_id}"'
            opt_hint = (
                f'<div class="govuk-hint govuk-radios__hint" id="{hint_id}">{html_lib.escape(opt.help_text)}</div>'
            )
        parts.append('<div class="govuk-radios__item">')
        parts.append(
            f'<input class="govuk-radios__input" type="radio" id="{item_id}" name="{key}" '
            f'value="{value_attr}" {checked_expr}{opt_aria}>'
        )
        parts.append(f'<label class="govuk-label govuk-radios__label" for="{item_id}">{text}</label>')
        if opt_hint:
            parts.append(opt_hint)
        parts.append("</div>")
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</div>")
    parts.append("</fieldset>")
    parts.append("</div>")
    return parts


def _render_choice_dropdown_govuk(field: RespondentFieldDefinition, is_required: bool) -> list[str]:
    key = html_lib.escape(field.field_key, quote=True)
    label = html_lib.escape(field.label)
    required_attr = " required" if is_required else ""
    hint_html, aria_attr = _hint_parts(field, hint_class="govuk-hint", tag="div")
    parts = [
        '<div class="govuk-form-group">',
        f'<label class="govuk-label govuk-label--s" for="{key}">{label}</label>',
    ]
    if hint_html:
        parts.append(hint_html)
    parts.append(f'<select class="govuk-select" id="{key}" name="{key}"{aria_attr}{required_attr}>')
    parts.append('<option value="" disabled hidden selected>Please select...</option>')
    for opt in field.options or []:
        value_attr = html_lib.escape(opt.value, quote=True)
        text = html_lib.escape(opt.value)
        selected_expr = _jinja_call("selected", field.field_key, opt.value)
        parts.append(f'<option value="{value_attr}" {selected_expr}>{text}</option>')
    parts.append("</select>")
    parts.append(_jinja_call("field_errors", field.field_key))
    parts.append("</div>")
    return parts


def _render_field_govuk(field: RespondentFieldDefinition) -> list[str]:
    is_required = field.on_registration_page == FieldOnRegistrationPage.YES_REQUIRED
    required_attr = " required" if is_required else ""
    field_type = field.effective_field_type

    if field_type == FieldType.TEXT:
        return _render_input_govuk(field, "text", required_attr)
    if field_type == FieldType.EMAIL:
        return _render_input_govuk(field, "email", required_attr)
    if field_type == FieldType.INTEGER:
        return _render_input_govuk(field, "number", required_attr)
    if field_type == FieldType.LONGTEXT:
        return _render_textarea_govuk(field, required_attr)
    if field_type in BOOL_TYPES:
        return _render_checkbox_govuk(field, required_attr)
    if field_type == FieldType.CHOICE_RADIO:
        return _render_choice_radios_govuk(field)
    if field_type == FieldType.CHOICE_DROPDOWN:
        return _render_choice_dropdown_govuk(field, is_required)
    if field_type == FieldType.DATE:
        return _render_date_govuk(field, required_attr)
    return _render_input_govuk(field, "text", required_attr)


def _literal_html_text(text: str) -> str:
    """Escape text for HTML, braces included, so it can never open a template tag."""
    return html_lib.escape(text).replace("{", "&#123;").replace("}", "&#125;")


def generate_initial_intro_html(assembly_title: str, assembly_question: str) -> str:
    """Generate a new page's intro: the assembly's title and question, written in literally.

    The author edits the words directly, so no template variables are needed.
    The GOV.UK grid wrapper lines the intro up with a GOV.UK styled form; the
    heading and paragraph carry no classes, since the default intro style adds
    them when the page is shown. A blank question gets no paragraph.
    """
    parts = [
        '<div class="govuk-grid-row">',
        '<div class="govuk-grid-column-two-thirds" style="float: none; margin: 0 auto;">',
        f"<h1>{_literal_html_text(assembly_title)}</h1>",
    ]
    if assembly_question.strip():
        parts.append(f"<p>{_literal_html_text(assembly_question)}</p>")
    parts += ["</div>", "</div>"]
    return "\n".join(parts) + "\n"


def _escape_template_braces(html: str) -> str:
    """Neutralise braces in HTML so it can never open a template tag."""
    return html.replace("{", "&#123;").replace("}", "&#125;")


def _render_block(block: RegistrationContentBlock, heading_class: str = "", govuk: bool = False) -> list[str]:
    """A heading/text block as starter HTML: the heading as an h2, then the body.

    Neither may open a template tag - blocks carry no variables, so a block
    reads the same wherever it is shown.
    """
    parts: list[str] = []
    if block.heading:
        class_attr = f' class="{heading_class}"' if heading_class else ""
        parts.append(f"<h2{class_attr}>{_literal_html_text(block.heading)}</h2>")
    if block.body_html.strip():
        body = _escape_template_braces(block.body_html)
        parts.append(apply_default_govuk_classes(body) if govuk else body)
    return parts


def _starter_items(
    fields: list[RespondentFieldDefinition], blocks: Sequence[RegistrationContentBlock]
) -> list[RespondentFieldDefinition | RegistrationContentBlock]:
    """The questions on the page and the blocks among them, in list order."""
    return [
        item
        for item in form_items(fields, list(blocks))
        if isinstance(item, RegistrationContentBlock) or item.on_registration_page != FieldOnRegistrationPage.NO
    ]


def generate_starter_form_html(
    fields: list[RespondentFieldDefinition], blocks: Sequence[RegistrationContentBlock] = ()
) -> str:
    """Generate an unstyled starter HTML form from a respondent field schema.

    Output uses ``{{ csrf_form_element }}`` and ``{{ form_action }}`` so it is
    a valid input for ``RegistrationPageHtml.render``. The heading and intro
    paragraph live in the page's intro, not here. Questions and the heading/text
    blocks among them come in list order (``form_items``); a block's heading is
    an ``<h2>``, followed by its text. Fields whose ``on_registration_page`` is
    ``NO`` are omitted, and a field is marked ``required`` when it is
    ``YES_REQUIRED``.
    """
    parts: list[str] = [
        '<form action="{{ form_action }}" method="post">',
        "{{ csrf_form_element }}",
        "{{ form_errors() }}",
    ]
    for item in _starter_items(fields, blocks):
        if isinstance(item, RegistrationContentBlock):
            parts.extend(_render_block(item))
        else:
            parts.extend(_render_field(item))
    parts.append('<button type="submit">Register</button>')
    parts.append("</form>")
    return "\n".join(parts) + "\n"


def generate_starter_form_html_govuk(
    fields: list[RespondentFieldDefinition], blocks: Sequence[RegistrationContentBlock] = ()
) -> str:
    """Generate a GOV.UK Design System-styled starter HTML form from a respondent field schema.

    Structurally identical to ``generate_starter_form_html`` (same ordering,
    omission and required-field rules; see its docstring), but each field is
    wrapped in GOV.UK component markup (``govuk-input``, ``govuk-checkboxes``,
    ``govuk-radios``, ``govuk-select``, ...) instead of bare HTML, a block's
    heading is a ``govuk-heading-l`` and its text gets the default GOV.UK
    classes the intro gets. Fields are always laid out one per row, since the
    generator has no way to know which fields an author would want side by
    side. The CSS needed to make the fixed ``field_errors()``/``form_errors()``
    markup look right in this styling lives in the main SCSS build, not inline
    here.

    The titles of dates, radios and dropdowns are bold, through the ``--s``
    label and legend classes. Every other label is regular weight, and all are
    the same size.
    """
    parts: list[str] = [
        '<div class="govuk-grid-row">',
        '<div class="govuk-grid-column-two-thirds" style="float: none; margin: 0 auto;">',
        '<form action="{{ form_action }}" method="post">',
        "{{ csrf_form_element }}",
        "{{ form_errors() }}",
    ]
    for item in _starter_items(fields, blocks):
        if isinstance(item, RegistrationContentBlock):
            parts.extend(_render_block(item, heading_class="govuk-heading-l", govuk=True))
        else:
            parts.extend(_render_field_govuk(item))
    parts.append('<button type="submit" class="govuk-button" data-module="govuk-button">Register</button>')
    parts.append("</form>")
    parts.append("</div>")
    parts.append("</div>")
    return "\n".join(parts) + "\n"


def generate_form_html(
    style: ContentStyle,
    fields: Sequence[RespondentFieldDefinition],
    blocks: Sequence[RegistrationContentBlock] = (),
) -> str:
    """The form generated from the questions: accessible (GOV.UK) markup, or plain under the plain style."""
    if style == ContentStyle.GOVUK:
        return generate_starter_form_html_govuk(list(fields), blocks)
    return generate_starter_form_html(list(fields), blocks)


def form_has_questions(fields: Iterable[RespondentFieldDefinition]) -> bool:
    """Whether any of the fields is asked on the registration page."""
    return any(field.on_registration_page != FieldOnRegistrationPage.NO for field in fields)
