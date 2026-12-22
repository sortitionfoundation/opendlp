"""ABOUTME: Unit tests for the RegistrationPage domain model
ABOUTME: Covers the page aggregate, its HTML source, rendering and readiness"""

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from jinja2 import TemplateSyntaxError, UndefinedError
from jinja2.exceptions import SecurityError

from opendlp.domain import registration_page as registration_page_module
from opendlp.domain.registration_content_block import RegistrationContentBlock
from opendlp.domain.registration_page import (
    REQUIRED_TOKENS,
    STARTER_THANK_YOU_HTML,
    THANK_YOU_VARIABLES,
    HtmlSource,
    RegistrationPage,
    RegistrationPageAction,
    RegistrationPageActivity,
    RegistrationPageHtml,
    RegistrationPageNotReady,
    RegistrationPageSource,
    RegistrationPageStatus,
    RenderContext,
    ThankYouContext,
    find_thank_you_problems,
    form_has_questions,
    generate_form_html,
    generate_initial_intro_html,
    generate_starter_form_html,
    generate_starter_form_html_govuk,
)
from opendlp.domain.respondent_field_schema import (
    ChoiceOption,
    FieldOnRegistrationPage,
    FieldType,
    RespondentFieldDefinition,
    humanise_field_key,
)
from opendlp.domain.validators import SlugError
from opendlp.domain.value_objects import ContentStyle

ASSEMBLY_ID = uuid.uuid4()


def _block(sort_order: int, heading: str = "", body_html: str = "") -> RegistrationContentBlock:
    return RegistrationContentBlock(
        assembly_id=ASSEMBLY_ID, sort_order=sort_order, heading=heading, body_html=body_html
    )


def _field(
    field_key: str,
    sort_order: int,
    *,
    label: str = "",
    field_type: FieldType = FieldType.TEXT,
    options: list[ChoiceOption] | None = None,
    is_fixed: bool = False,
    on_registration_page: FieldOnRegistrationPage = FieldOnRegistrationPage.YES_OPTIONAL,
    help_text: str = "",
) -> RespondentFieldDefinition:
    return RespondentFieldDefinition(
        assembly_id=ASSEMBLY_ID,
        field_key=field_key,
        label=label or humanise_field_key(field_key),
        sort_order=sort_order,
        is_fixed=is_fixed,
        field_type=field_type,
        options=options,
        on_registration_page=on_registration_page,
        help_text=help_text,
    )


READY_HTML = "<form>{{ csrf_form_element }} posts to {{ form_action }}</form>"


class _StubSource:
    def __init__(self, problems: list[str] | None = None):
        self._problems = problems or []

    def render(self, ctx: RenderContext) -> str:
        return ""

    def readiness_problems(self) -> list[str]:
        return list(self._problems)


def _published_page(url_slug: str = "a-page") -> RegistrationPage:
    page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug=url_slug)
    page.publish(_StubSource(), author_id=uuid.uuid4())
    return page


class TestRegistrationPageSource:
    def test_registration_page_source_has_html_member(self):
        assert RegistrationPageSource.HTML.value == "html"


class TestRegistrationPageStatus:
    def test_members_are_test_published_closed(self):
        assert RegistrationPageStatus.TEST.value == "TEST"
        assert RegistrationPageStatus.PUBLISHED.value == "PUBLISHED"
        assert RegistrationPageStatus.CLOSED.value == "CLOSED"
        assert set(RegistrationPageStatus) == {
            RegistrationPageStatus.TEST,
            RegistrationPageStatus.PUBLISHED,
            RegistrationPageStatus.CLOSED,
        }


class TestRegistrationPageAction:
    def test_members(self):
        names = {a.value for a in RegistrationPageAction}
        assert names == {"CREATE", "EDIT", "PUBLISH", "UNPUBLISH", "CLOSE", "REOPEN"}


class TestRegistrationPageActivity:
    def test_init_with_explicit_fields(self):
        author_id = uuid.uuid4()
        when = datetime.now(UTC)
        entry = RegistrationPageActivity(
            text="hello", author_id=author_id, created_at=when, action=RegistrationPageAction.PUBLISH
        )
        assert entry.text == "hello"
        assert entry.author_id == author_id
        assert entry.created_at == when
        assert entry.action is RegistrationPageAction.PUBLISH

    def test_action_defaults_to_edit(self):
        entry = RegistrationPageActivity(text="x", author_id=uuid.uuid4(), created_at=datetime.now(UTC))
        assert entry.action is RegistrationPageAction.EDIT

    def test_to_dict_round_trip(self):
        original = RegistrationPageActivity(
            text="hi",
            author_id=uuid.uuid4(),
            created_at=datetime.now(UTC),
            action=RegistrationPageAction.CLOSE,
        )
        data = original.to_dict()
        assert isinstance(data["author_id"], str)
        assert isinstance(data["created_at"], str)
        assert data["action"] == "CLOSE"

        restored = RegistrationPageActivity.from_dict(data)
        assert restored == original

    def test_from_dict_with_unknown_action_falls_back_to_edit(self):
        data = {
            "text": "x",
            "author_id": str(uuid.uuid4()),
            "created_at": datetime.now(UTC).isoformat(),
            "action": "BANANA",
        }
        entry = RegistrationPageActivity.from_dict(data)
        assert entry.action is RegistrationPageAction.EDIT


class TestStarterThankYouHtml:
    def test_starter_has_the_confirmation_panel(self):
        assert '<h1 class="govuk-panel__title">Thank you for registering</h1>' in STARTER_THANK_YOU_HTML
        assert "govuk-panel--confirmation" in STARTER_THANK_YOU_HTML

    def test_panel_body_is_a_paragraph_so_the_visual_editor_can_hold_it(self):
        """A bare-text div makes the visual editor open the HTML view instead."""
        assert '<p class="govuk-panel__body">' in STARTER_THANK_YOU_HTML
        assert '<div class="govuk-panel__body">' not in STARTER_THANK_YOU_HTML

    def test_starter_links_back_to_the_form(self):
        assert 'href="{{ restart_url }}"' in STARTER_THANK_YOU_HTML

    def test_starter_passes_the_thank_you_check(self):
        page = RegistrationPage(
            assembly_id=uuid.uuid4(), thank_you_html=STARTER_THANK_YOU_HTML, thank_you_use_default=False
        )
        assert page.thank_you_problems() == []

    def test_starter_matches_the_js_fixture(self):
        """The JS round-trip test reads the fixture, so it must match the constant."""
        fixture = Path(__file__).parents[2] / "fixtures" / "registration_thank_you" / "starter.html"
        assert fixture.read_text() == STARTER_THANK_YOU_HTML


class TestRenderContext:
    def test_render_context_holds_csrf_and_form_action(self):
        ctx = RenderContext(csrf_form_element="<input>", form_action="/submit")
        assert ctx.csrf_form_element == "<input>"
        assert ctx.form_action == "/submit"

    def test_render_context_validation_fields_default_empty(self):
        ctx = RenderContext(csrf_form_element="<input>", form_action="/submit")
        assert ctx.values == {}
        assert ctx.errors == {}
        assert ctx.form_level_errors == []

    def test_render_context_carries_validation_state(self):
        ctx = RenderContext(
            csrf_form_element="<input>",
            form_action="/submit",
            values={"email": "alice@example.com"},
            errors={"email": ["bad address"]},
            form_level_errors=["please fix the field above"],
        )
        assert ctx.values == {"email": "alice@example.com"}
        assert ctx.errors == {"email": ["bad address"]}
        assert ctx.form_level_errors == ["please fix the field above"]

    def test_required_tokens_are_csrf_and_form_action(self):
        assert REQUIRED_TOKENS == ("csrf_form_element", "form_action")


class TestRegistrationPageHtml:
    def test_html_init_defaults(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        assert html.form_html == ""
        assert html.intro_html == ""
        assert isinstance(html.id, uuid.UUID)
        assert html.created_at is not None
        assert html.updated_at is not None

    def test_html_init_keeps_given_id(self):
        html_id = uuid.uuid4()
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), html_id=html_id)
        assert html.id == html_id

    def test_update_html_sets_value_and_bumps_updated_at(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        original = html.updated_at
        html.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        html.update_html("<form></form>")
        assert html.form_html == "<form></form>"
        assert html.updated_at > datetime(2000, 1, 1, tzinfo=UTC)
        assert html.updated_at >= original

    def test_update_intro_html_sets_value_and_bumps_updated_at(self):
        """The intro is edited on its own; the form HTML is left alone."""
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=READY_HTML)
        html.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        html.update_intro_html("<h1>Welcome</h1>")
        assert html.intro_html == "<h1>Welcome</h1>"
        assert html.form_html == READY_HTML
        assert html.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_update_html_bumps_form_updated_at(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        html.form_updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        html.update_html(READY_HTML)
        assert html.form_updated_at == html.updated_at

    def test_update_intro_html_leaves_form_updated_at_alone(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        html.form_updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        html.update_intro_html("<h1>Welcome</h1>")
        assert html.form_updated_at == datetime(2000, 1, 1, tzinfo=UTC)

    def test_update_content_style_leaves_form_updated_at_alone(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        html.form_updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        html.update_content_style(ContentStyle.PLAIN)
        assert html.form_updated_at == datetime(2000, 1, 1, tzinfo=UTC)

    def test_detached_copy_keeps_form_updated_at(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_updated_at=datetime(2000, 1, 1, tzinfo=UTC))
        assert html.create_detached_copy().form_updated_at == datetime(2000, 1, 1, tzinfo=UTC)

    def test_update_html_leaves_intro_alone(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), intro_html="<h1>Welcome</h1>")
        html.update_html(READY_HTML)
        assert html.intro_html == "<h1>Welcome</h1>"

    def test_render_substitutes_both_tokens(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=READY_HTML)
        rendered = html.render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))
        assert rendered == "<form><csrf> posts to /r/submit</form>"

    def test_render_raises_undefined_error_on_unknown_variable(self):
        # Under StrictUndefined the renderer surfaces template typos as
        # UndefinedError instead of silently rendering nothing.
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html="{{ something_else }} {{ form_action }}",
        )
        with pytest.raises(UndefinedError):
            html.render(RenderContext(csrf_form_element="x", form_action="/u"))

    def test_render_does_not_expose_csp_nonce(self):
        # Security guard: author HTML is rendered in a sandbox that is NOT given
        # the request CSP nonce. If it were, an assembly manager could write
        # <script nonce="{{ csp_nonce }}">...</script> and bypass the CSP that
        # otherwise blocks their inline JavaScript. Under StrictUndefined a
        # reference to the absent nonce raises rather than rendering empty, so
        # the nonce can never reach the output.
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html='<script nonce="{{ csp_nonce }}">alert(1)</script> {{ form_action }}',
        )
        with pytest.raises(UndefinedError):
            html.render(RenderContext(csrf_form_element="x", form_action="/u"))

    def test_render_with_no_tokens_returns_html_unchanged(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html="<p>hello</p>")
        rendered = html.render(RenderContext(csrf_form_element="x", form_action="/u"))
        assert rendered == "<p>hello</p>"

    def test_render_puts_intro_before_form(self):
        """The intro and the form render separately and are joined by a newline."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>Welcome</h1>",
            form_html=READY_HTML,
            content_style=ContentStyle.PLAIN,
        )
        rendered = html.render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))
        assert rendered == "<h1>Welcome</h1>\n<form><csrf> posts to /r/submit</form>"

    def test_render_gives_intro_the_assembly_copy_and_helpers(self):
        """Everything the form can reference, the intro can reference too."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>{{ assembly_title }}</h1><p>{{ assembly_question }}</p>{{ form_errors() }}",
            form_html="<form></form>",
            content_style=ContentStyle.PLAIN,
        )
        rendered = html.render(
            RenderContext(
                csrf_form_element="x",
                form_action="/u",
                assembly_title="Town Hall",
                assembly_question="How?",
                form_level_errors=["oops"],
            )
        )
        assert rendered.startswith('<h1>Town Hall</h1><p>How?</p><ul class="form-errors"><li>oops</li></ul>')

    def test_new_html_defaults_to_the_govuk_content_style(self):
        """Q2: pages created from now on get the accessible default; existing rows stay plain via the migration."""
        assert RegistrationPageHtml(registration_page_id=uuid.uuid4()).content_style == ContentStyle.GOVUK

    def test_update_content_style_sets_value_and_bumps_updated_at(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        html.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        html.update_content_style(ContentStyle.PLAIN)
        assert html.content_style == ContentStyle.PLAIN
        assert html.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_detached_copy_keeps_the_content_style(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), content_style=ContentStyle.PLAIN)
        assert html.create_detached_copy().content_style == ContentStyle.PLAIN

    def test_govuk_style_adds_classes_to_the_rendered_intro(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>{{ assembly_title }}</h1><p>{{ assembly_question }}</p>",
            form_html=READY_HTML,
            content_style=ContentStyle.GOVUK,
        )
        rendered = html.render(
            RenderContext(csrf_form_element="<csrf>", form_action="/r/submit", assembly_title="Town Hall")
        )
        assert rendered.startswith('<h1 class="govuk-heading-xl">Town Hall</h1><p class="govuk-body"></p>\n')

    def test_project_variables_mean_the_same_as_the_assembly_ones(self):
        """The interface says project; intros written before the rename say assembly."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>{{ project_title }}</h1><p>{{ project_question }}</p><p>{{ assembly_title }}</p>",
            form_html=READY_HTML,
            content_style=ContentStyle.PLAIN,
        )
        rendered = html.render(
            RenderContext(
                csrf_form_element="<csrf>",
                form_action="/r/submit",
                assembly_title="Town Hall",
                assembly_question="How?",
            )
        )
        assert rendered.startswith("<h1>Town Hall</h1><p>How?</p><p>Town Hall</p>")

    def test_govuk_style_leaves_the_form_alone(self):
        form = '<form>{{ csrf_form_element }}<p>Question</p><a href="{{ form_action }}">x</a></form>'
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<p>Intro</p>",
            form_html=form,
            content_style=ContentStyle.GOVUK,
        )
        rendered = html.render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))
        assert rendered.endswith('\n<form><csrf><p>Question</p><a href="/r/submit">x</a></form>')

    def test_plain_style_renders_the_intro_as_written(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<p>Intro</p>",
            form_html=READY_HTML,
            content_style=ContentStyle.PLAIN,
        )
        rendered = html.render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))
        assert rendered.startswith("<p>Intro</p>\n")

    def test_govuk_style_cannot_be_tricked_by_markup_in_a_variable(self):
        """Variables are autoescaped before the classes are added, so they cannot inject elements to style."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>{{ assembly_title }}</h1>",
            form_html=READY_HTML,
            content_style=ContentStyle.GOVUK,
        )
        rendered = html.render(RenderContext(csrf_form_element="x", form_action="/u", assembly_title="<p>Bad</p>"))
        assert rendered.startswith('<h1 class="govuk-heading-xl">&lt;p&gt;Bad&lt;/p&gt;</h1>')

    def test_render_with_empty_intro_matches_the_form_alone(self):
        """A page created before intros existed renders byte-for-byte as it did."""
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=READY_HTML)
        rendered = html.render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))
        assert rendered == "<form><csrf> posts to /r/submit</form>"

    def test_render_blocks_are_not_shared_between_intro_and_form(self):
        """A block opened in the intro cannot be closed in the form - each is its own template."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="{% if assembly_title %}",
            form_html="{% endif %}<form></form>",
        )
        with pytest.raises(TemplateSyntaxError):
            html.render(RenderContext(csrf_form_element="x", form_action="/u"))

    def test_readiness_problems_empty_when_html_ready(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=READY_HTML)
        assert html.readiness_problems() == []

    def test_readiness_problems_reports_empty_html(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html="   \n  ")
        assert html.readiness_problems() == ["The form HTML is empty"]

    def test_readiness_problems_reports_missing_token(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html="<form>{{ csrf_form_element }}</form>",
        )
        problems = html.readiness_problems()
        assert len(problems) == 1
        assert "form_action" in problems[0]

    def test_readiness_problems_accepts_token_without_surrounding_whitespace(self):
        # Parser-based check tolerates whitespace variants that the old
        # substring check rejected.
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html="<form action='{{form_action}}'>{{  csrf_form_element  }}</form>",
        )
        assert html.readiness_problems() == []

    def test_readiness_problems_reports_template_syntax_error(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html="<form>{% if errors.email</form>",
        )
        problems = html.readiness_problems()
        assert len(problems) == 1
        assert "template syntax error" in problems[0]
        assert "line" in problems[0]

    def test_readiness_problems_syntax_error_short_circuits_token_check(self):
        # A template that won't parse can't usefully be inspected for token
        # presence; report only the parse problem so the author sees one
        # actionable message at a time.
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html="<form>{% if errors.email</form>",
        )
        problems = html.readiness_problems()
        assert len(problems) == 1
        assert "csrf_form_element" not in problems[0]
        assert "form_action" not in problems[0]

    def test_readiness_problems_empty_intro_is_fine(self):
        """The intro is optional, so a page with only a form is publishable."""
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), intro_html="", form_html=READY_HTML)
        assert html.readiness_problems() == []

    def test_readiness_problems_reports_intro_template_syntax_error(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>{% if assembly_title</h1>",
            form_html=READY_HTML,
        )
        problems = html.readiness_problems()
        assert len(problems) == 1
        assert problems[0].startswith("The intro HTML has a template syntax error on line 1")

    def test_readiness_problems_reports_intro_and_form_problems_together(self):
        """A broken intro does not hide what is wrong with the form."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="<h1>{% if assembly_title</h1>",
            form_html="",
        )
        problems = html.readiness_problems()
        assert len(problems) == 2
        assert problems[0].startswith("The intro HTML has a template syntax error on line 1")
        assert problems[1] == "The form HTML is empty"

    def test_readiness_problems_tokens_in_intro_do_not_count(self):
        """The form must carry the tokens itself; an intro with them is not a working form."""
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            intro_html="{{ csrf_form_element }} {{ form_action }}",
            form_html="<form></form>",
        )
        problems = html.readiness_problems()
        assert len(problems) == 2
        assert all("form HTML is missing" in p for p in problems)

    def test_html_create_detached_copy(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(), form_html=READY_HTML, intro_html="<h1>Welcome</h1>"
        )
        copy = html.create_detached_copy()
        assert copy is not html
        assert copy.id == html.id
        assert copy.registration_page_id == html.registration_page_id
        assert copy.form_html == html.form_html
        assert copy.intro_html == html.intro_html


class TestHtmlSourceProtocol:
    def test_registration_page_html_is_an_html_source(self):
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        assert isinstance(html, HtmlSource)


def _render(form_html: str, **ctx_kwargs) -> str:
    """Render form_html with a RenderContext built from defaults + kwargs."""
    base = {"csrf_form_element": "", "form_action": "/submit"}
    base.update(ctx_kwargs)
    html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=form_html)
    return html.render(RenderContext(**base))


class TestRenderHelpers:
    # value() round-trips submitted text into input value attributes and
    # textarea bodies, autoescaping HTML-special characters in the process.

    def test_value_returns_submitted_value(self):
        rendered = _render("{{ value('email') }}", values={"email": "alice@example.com"})
        assert rendered == "alice@example.com"

    def test_value_returns_empty_for_unknown_key(self):
        rendered = _render("[{{ value('missing') }}]", values={"other": "v"})
        assert rendered == "[]"

    def test_value_autoescapes_html_special_chars(self):
        rendered = _render("value=\"{{ value('name') }}\"", values={"name": "<script>"})
        assert rendered == 'value="&lt;script&gt;"'

    def test_value_autoescapes_double_quote_in_attribute(self):
        rendered = _render("value=\"{{ value('name') }}\"", values={"name": 'O"Brien'})
        assert "&#34;" in rendered or "&quot;" in rendered

    def test_checked_returns_attribute_when_value_matches(self):
        rendered = _render(
            "<input value=\"yes\" {{ checked('eligible', 'yes') }}>",
            values={"eligible": "yes"},
        )
        assert rendered == '<input value="yes" checked>'

    def test_checked_returns_empty_when_value_differs(self):
        rendered = _render(
            "<input value=\"yes\" {{ checked('eligible', 'yes') }}>",
            values={"eligible": "no"},
        )
        assert rendered == '<input value="yes" >'

    def test_checked_returns_empty_when_field_absent(self):
        rendered = _render(
            "<input value=\"yes\" {{ checked('eligible', 'yes') }}>",
            values={},
        )
        assert rendered == '<input value="yes" >'

    def test_selected_returns_attribute_when_value_matches(self):
        rendered = _render(
            "<option value=\"N\" {{ selected('geo', 'N') }}>",
            values={"geo": "N"},
        )
        assert rendered == '<option value="N" selected>'

    def test_selected_returns_empty_when_value_differs(self):
        rendered = _render(
            "<option value=\"N\" {{ selected('geo', 'N') }}>",
            values={"geo": "S"},
        )
        assert rendered == '<option value="N" >'

    # field_errors() renders one <p class="error"> per error message; empty
    # when no errors. Error text is HTML-escaped to defend against XSS.

    def test_field_errors_renders_paragraph_per_message(self):
        rendered = _render(
            "{{ field_errors('email') }}",
            errors={"email": ["bad address", "domain blocked"]},
        )
        assert '<p class="error">bad address</p>' in rendered
        assert '<p class="error">domain blocked</p>' in rendered

    def test_field_errors_empty_when_no_errors(self):
        rendered = _render("[{{ field_errors('email') }}]", errors={})
        assert rendered == "[]"

    def test_field_errors_escapes_html_in_message(self):
        rendered = _render(
            "{{ field_errors('x') }}",
            errors={"x": ["<script>alert(1)</script>"]},
        )
        assert "<script>" not in rendered
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered

    def test_has_error_true_when_errors_present(self):
        rendered = _render("{{ has_error('email') }}", errors={"email": ["bad"]})
        assert rendered == "True"

    def test_has_error_false_when_field_absent(self):
        rendered = _render("{{ has_error('email') }}", errors={})
        assert rendered == "False"

    def test_first_error_returns_first_message(self):
        rendered = _render("{{ first_error('x') }}", errors={"x": ["one", "two"]})
        assert rendered == "one"

    def test_first_error_returns_empty_string_when_field_absent(self):
        rendered = _render("[{{ first_error('x') }}]", errors={})
        assert rendered == "[]"

    def test_first_error_autoescapes_html(self):
        rendered = _render("{{ first_error('x') }}", errors={"x": ["<b>oh</b>"]})
        assert rendered == "&lt;b&gt;oh&lt;/b&gt;"

    # form_errors() collects cross-field validation messages into an
    # unordered list. Empty when there are no form-level errors.

    def test_form_errors_renders_list_when_populated(self):
        rendered = _render("{{ form_errors() }}", form_level_errors=["a", "b"])
        assert '<ul class="form-errors">' in rendered
        assert "<li>a</li>" in rendered
        assert "<li>b</li>" in rendered

    def test_form_errors_empty_when_no_messages(self):
        rendered = _render("[{{ form_errors() }}]", form_level_errors=[])
        assert rendered == "[]"

    def test_form_errors_escapes_html_in_message(self):
        rendered = _render("{{ form_errors() }}", form_level_errors=["<b>x</b>"])
        assert "<b>x</b>" not in rendered
        assert "&lt;b&gt;x&lt;/b&gt;" in rendered


class TestRenderContextSubstitution:
    # The original render-time tokens still work, but now via Jinja
    # rather than flat str.replace. csrf_form_element must render as raw
    # HTML (it carries the <input>); form_action is plain text.

    def test_csrf_form_element_inserted_as_raw_html(self):
        rendered = _render(
            "{{ csrf_form_element }}",
            csrf_form_element='<input name="csrf_token" value="abc">',
        )
        assert rendered == '<input name="csrf_token" value="abc">'

    def test_form_action_substituted(self):
        rendered = _render('<form action="{{ form_action }}">', form_action="/r/submit")
        assert rendered == '<form action="/r/submit">'


class TestRenderSandbox:
    def test_dunder_attribute_access_blocked(self):
        html = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html="{{ ''.__class__ }}",
        )
        with pytest.raises(SecurityError):
            html.render(RenderContext(csrf_form_element="", form_action="/u"))


class TestRenderGeneratedStarterEndToEnd:
    # Exercise the helper API against a starter form built from a small
    # realistic schema, with values and errors set.

    def test_pre_filled_values_and_errors_round_trip(self):
        fields = [
            _field("email", 0, field_type=FieldType.EMAIL),
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female"), ChoiceOption(value="Male")],
            ),
            _field(
                "geo",
                0,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North"), ChoiceOption(value="South")],
            ),
        ]
        starter = generate_starter_form_html(fields)
        rendered = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html=starter,
        ).render(
            RenderContext(
                csrf_form_element="<input name='csrf' value='tok'>",
                form_action="/r/submit",
                values={"email": "alice@example.com", "gender": "Female", "geo": "South"},
                errors={"email": ["already registered"]},
                form_level_errors=["please review the form"],
            )
        )

        # CSRF + form action substituted, no Jinja markers leaking through.
        assert "<input name='csrf' value='tok'>" in rendered
        assert '<form action="/r/submit"' in rendered
        assert "{{" not in rendered

        # Pre-filled email value.
        assert 'value="alice@example.com"' in rendered

        # Pre-filled radio + dropdown selections; unmatched options stay empty.
        assert 'value="Female" checked' in rendered
        assert 'value="Male" checked' not in rendered
        assert 'value="South" selected' in rendered
        assert 'value="North" selected' not in rendered

        # Field error rendered next to the email field.
        assert '<p class="error">already registered</p>' in rendered

        # Form-level error rendered near the top.
        assert '<ul class="form-errors">' in rendered
        assert "<li>please review the form</li>" in rendered


class TestRegistrationPageInit:
    def test_init_sets_id_when_not_given(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert isinstance(page.id, uuid.UUID)

    def test_init_keeps_given_id(self):
        page_id = uuid.uuid4()
        page = RegistrationPage(assembly_id=uuid.uuid4(), registration_page_id=page_id)
        assert page.id == page_id

    def test_init_defaults(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.TEST
        assert page.activity == []
        assert page.source_type is RegistrationPageSource.HTML
        assert page.url_slug == ""
        assert page.short_url_slug == ""
        assert page.thank_you_html == ""
        assert page.thank_you_use_default is True

    def test_init_sets_created_and_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.created_at is not None
        assert page.updated_at is not None

    def test_init_validates_url_slug(self):
        with pytest.raises(SlugError) as exc:
            RegistrationPage(assembly_id=uuid.uuid4(), url_slug="admin")
        assert exc.value.field == "url_slug"
        assert exc.value.reason == "reserved"

    def test_init_validates_short_url_slug(self):
        with pytest.raises(SlugError) as exc:
            RegistrationPage(assembly_id=uuid.uuid4(), short_url_slug="Bad Slug")
        assert exc.value.field == "short_url_slug"
        assert exc.value.reason == "malformed"

    def test_init_allows_empty_slugs(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="", short_url_slug="")
        assert page.url_slug == ""
        assert page.short_url_slug == ""


class TestUpdateSlugs:
    def test_update_slugs_changes_url_slug(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.update_slugs(url_slug="my-page")
        assert page.url_slug == "my-page"

    def test_update_slugs_changes_short_url_slug(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.update_slugs(short_url_slug="mp")
        assert page.short_url_slug == "mp"

    def test_update_slugs_changes_both(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.update_slugs(url_slug="my-page", short_url_slug="mp")
        assert page.url_slug == "my-page"
        assert page.short_url_slug == "mp"

    def test_update_slugs_none_leaves_value_alone(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="keep-me")
        page.update_slugs(short_url_slug="mp")
        assert page.url_slug == "keep-me"

    def test_update_slugs_empty_string_clears(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="clear-me")
        page.update_slugs(url_slug="")
        assert page.url_slug == ""

    def test_update_slugs_validates(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        with pytest.raises(ValueError):
            page.update_slugs(url_slug="Bad Slug")

    def test_update_slugs_raises_while_published(self):
        page = _published_page("a-page")
        with pytest.raises(ValueError, match="published or closed"):
            page.update_slugs(url_slug="new-page")

    def test_update_slugs_allowed_when_never_published_even_if_status_draft(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.update_slugs(url_slug="a-page")
        assert page.url_slug == "a-page"

    def test_update_slugs_raises_in_closed_state(self):
        page = _published_page("a-page")
        page.close(author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.CLOSED
        with pytest.raises(ValueError, match="published or closed"):
            page.update_slugs(url_slug="changed")

    def test_update_slugs_allowed_on_a_closed_page_while_its_project_is_archived(self):
        page = _published_page("a-page")
        page.close(author_id=uuid.uuid4())
        page.update_slugs(url_slug="a-page-2025", short_url_slug="old123", project_archived=True)
        assert (page.url_slug, page.short_url_slug) == ("a-page-2025", "old123")

    def test_update_slugs_allowed_after_unpublish_back_to_test(self):
        page = _published_page("a-page")
        page.unpublish(author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.TEST
        page.update_slugs(url_slug="changed")
        assert page.url_slug == "changed"

    def test_update_slugs_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.update_slugs(url_slug="my-page")
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)


class TestUpdateThankYouHtml:
    def test_update_thank_you_html_sets_value(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.update_thank_you_html("<p>thanks</p>")
        assert page.thank_you_html == "<p>thanks</p>"

    def test_update_thank_you_html_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.update_thank_you_html("<p>thanks</p>")
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_set_thank_you_use_default_sets_value_and_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.set_thank_you_use_default(False)
        assert page.thank_you_use_default is False
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_switching_to_the_standard_page_keeps_the_html(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), thank_you_html="<p>mine</p>", thank_you_use_default=False)
        page.set_thank_you_use_default(True)
        assert page.thank_you_html == "<p>mine</p>"


def _own_thank_you(html: str) -> RegistrationPage:
    return RegistrationPage(
        assembly_id=uuid.uuid4(), url_slug="a-page", thank_you_html=html, thank_you_use_default=False
    )


class TestThankYouProblems:
    def test_html_can_be_checked_without_a_page(self):
        """The service checks HTML before it changes the page."""
        assert find_thank_you_problems("<p>{{ assembly_title }}</p>") == []
        assert "{{ name }}" in find_thank_you_problems("<p>{{ name }}</p>")[0]

    def test_variables_on_offer(self):
        assert THANK_YOU_VARIABLES == (
            "project_title",
            "project_question",
            "assembly_title",
            "assembly_question",
            "restart_url",
        )

    def test_no_problems_with_the_offered_variables(self):
        page = _own_thank_you("<p>{{ assembly_title }} {{ assembly_question }} {{ restart_url }}</p>")
        assert page.thank_you_problems() == []
        page = _own_thank_you("<p>{{ project_title }} {{ project_question }} {{ restart_url }}</p>")
        assert page.thank_you_problems() == []

    def test_reports_a_syntax_error_with_its_line(self):
        page = _own_thank_you("<p>ok</p>\n<p>{{ broken </p>")
        problems = page.thank_you_problems()
        assert len(problems) == 1
        assert "line 2" in problems[0]
        assert "thank-you page" in problems[0]

    def test_reports_an_unknown_variable_by_name(self):
        page = _own_thank_you("<p>{{ name }}</p>")
        problems = page.thank_you_problems()
        assert len(problems) == 1
        assert "{{ name }}" in problems[0]

    def test_form_helpers_are_not_offered(self):
        page = _own_thank_you("{{ csrf_form_element }}")
        assert page.thank_you_problems() != []

    def test_blank_own_html_is_fine(self):
        assert _own_thank_you("  ").thank_you_problems() == []

    def test_broken_html_is_ignored_while_the_standard_page_is_used(self):
        page = _own_thank_you("{{ broken")
        page.set_thank_you_use_default(True)
        assert page.thank_you_problems() == []


class TestRenderThankYou:
    CTX = ThankYouContext(assembly_title="Climate <Assembly>", assembly_question="What now?", restart_url="https://x/r")

    def test_fills_the_variables(self):
        page = _own_thank_you('<p>{{ assembly_title }}: {{ assembly_question }}</p><a href="{{ restart_url }}">x</a>')
        rendered = page.render_thank_you(self.CTX, ContentStyle.PLAIN)
        assert "Climate &lt;Assembly&gt;: What now?" in rendered
        assert 'href="https://x/r"' in rendered

    def test_project_variables_fill_in_the_same_values(self):
        page = _own_thank_you("<p>{{ project_title }}: {{ project_question }}</p>")
        assert "Climate &lt;Assembly&gt;: What now?" in page.render_thank_you(self.CTX, ContentStyle.PLAIN)

    def test_govuk_style_adds_default_classes(self):
        page = _own_thank_you("<p>hello</p>")
        assert page.render_thank_you(self.CTX, ContentStyle.GOVUK) == '<p class="govuk-body">hello</p>'

    def test_plain_style_leaves_elements_alone(self):
        page = _own_thank_you("<p>hello</p>")
        assert page.render_thank_you(self.CTX, ContentStyle.PLAIN) == "<p>hello</p>"

    def test_standard_page_renders_nothing(self):
        """An empty result tells the caller to show the standard page."""
        page = _own_thank_you("<p>mine</p>")
        page.set_thank_you_use_default(True)
        assert page.render_thank_you(self.CTX, ContentStyle.GOVUK) == ""

    def test_blank_own_html_renders_nothing(self):
        assert _own_thank_you(" \n").render_thank_you(self.CTX, ContentStyle.GOVUK) == ""

    def test_unknown_variable_raises(self):
        with pytest.raises(UndefinedError):
            _own_thank_you("{{ name }}").render_thank_you(self.CTX, ContentStyle.PLAIN)

    def test_runs_in_the_sandbox(self):
        with pytest.raises(SecurityError):
            _own_thank_you("{{ assembly_title.__class__.__mro__ }}").render_thank_you(self.CTX, ContentStyle.PLAIN)

    def test_own_html_can_be_rendered_while_the_standard_page_is_chosen(self):
        """So an author can look at the HTML they keep while showing the standard page."""
        page = _own_thank_you("<p>mine</p>")
        page.set_thank_you_use_default(True)
        assert page.render_thank_you(self.CTX, ContentStyle.PLAIN, use_default=False) == "<p>mine</p>"

    def test_the_standard_page_can_be_asked_for_while_own_html_is_chosen(self):
        page = _own_thank_you("<p>mine</p>")
        assert page.render_thank_you(self.CTX, ContentStyle.PLAIN, use_default=True) == ""

    def test_blank_own_html_renders_nothing_even_when_asked_for(self):
        assert _own_thank_you(" \n").render_thank_you(self.CTX, ContentStyle.GOVUK, use_default=False) == ""


class TestPublishAndReadiness:
    def test_readiness_problems_empty_when_ready(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        assert page.readiness_problems(_StubSource()) == []

    def test_readiness_problems_reports_missing_url_slug(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        problems = page.readiness_problems(_StubSource())
        assert any("URL slug" in p for p in problems)

    def test_readiness_problems_includes_source_problems(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        problems = page.readiness_problems(_StubSource(["bad html"]))
        assert "bad html" in problems

    def test_readiness_problems_includes_a_broken_own_thank_you(self):
        page = _own_thank_you("{{ name }}")
        problems = page.readiness_problems(_StubSource())
        assert any("{{ name }}" in p for p in problems)

    def test_publish_refuses_a_broken_own_thank_you(self):
        page = _own_thank_you("{{ broken")
        with pytest.raises(RegistrationPageNotReady):
            page.publish(_StubSource(), author_id=uuid.uuid4())

    def test_publish_sets_status_published(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.publish(_StubSource(), author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.PUBLISHED
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_publish_appends_publish_activity(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        author_id = uuid.uuid4()
        page.publish(_StubSource(), author_id=author_id, text="going live")
        assert len(page.activity) == 1
        entry = page.activity[0]
        assert entry.action is RegistrationPageAction.PUBLISH
        assert entry.author_id == author_id
        assert entry.text == "going live"

    def test_publish_text_default_is_empty_string(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        page.publish(_StubSource(), author_id=uuid.uuid4())
        assert page.activity[0].text == ""

    def test_publish_raises_when_not_ready(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        with pytest.raises(RegistrationPageNotReady) as exc_info:
            page.publish(_StubSource(["bad html"]), author_id=uuid.uuid4())
        assert "bad html" in exc_info.value.problems
        assert page.status is RegistrationPageStatus.TEST
        assert page.activity == []

    def test_publish_from_published_raises(self):
        page = _published_page()
        with pytest.raises(ValueError, match="PUBLISHED"):
            page.publish(_StubSource(), author_id=uuid.uuid4())

    def test_publish_from_closed_raises(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        with pytest.raises(ValueError, match="CLOSED"):
            page.publish(_StubSource(), author_id=uuid.uuid4())

    def test_unpublish_sets_status_test(self):
        page = _published_page()
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.unpublish(author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.TEST
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_unpublish_appends_unpublish_activity(self):
        page = _published_page()
        author_id = uuid.uuid4()
        page.unpublish(author_id=author_id, text="typo")
        last = page.activity[-1]
        assert last.action is RegistrationPageAction.UNPUBLISH
        assert last.author_id == author_id
        assert last.text == "typo"

    def test_unpublish_from_test_raises(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        with pytest.raises(ValueError, match="TEST"):
            page.unpublish(author_id=uuid.uuid4())

    def test_unpublish_from_closed_raises(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        with pytest.raises(ValueError, match="CLOSED"):
            page.unpublish(author_id=uuid.uuid4())

    def test_publish_with_real_html_source(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        html = RegistrationPageHtml(registration_page_id=page.id, form_html=READY_HTML)
        page.publish(html, author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.PUBLISHED


class TestCloseAndReopen:
    def test_close_from_published_sets_status_closed(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.CLOSED

    def test_close_appends_close_activity(self):
        page = _published_page()
        author_id = uuid.uuid4()
        page.close(author_id=author_id, text="sortition done")
        last = page.activity[-1]
        assert last.action is RegistrationPageAction.CLOSE
        assert last.author_id == author_id
        assert last.text == "sortition done"

    def test_close_from_test_raises(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        with pytest.raises(ValueError, match="TEST"):
            page.close(author_id=uuid.uuid4())

    def test_close_from_test_is_allowed_when_asked_for(self):
        """Archiving closes test pages too."""
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        page.close(author_id=uuid.uuid4(), text="archived", from_test=True)
        assert page.status is RegistrationPageStatus.CLOSED
        assert page.activity[-1].action is RegistrationPageAction.CLOSE

    def test_close_from_closed_raises(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        with pytest.raises(ValueError, match="CLOSED"):
            page.close(author_id=uuid.uuid4())

    def test_reopen_from_closed_sets_status_published(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        page.reopen(_StubSource(), author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.PUBLISHED

    def test_reopen_appends_reopen_activity(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        author_id = uuid.uuid4()
        page.reopen(_StubSource(), author_id=author_id, text="resuming")
        last = page.activity[-1]
        assert last.action is RegistrationPageAction.REOPEN
        assert last.author_id == author_id
        assert last.text == "resuming"

    def test_reopen_runs_readiness_check(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        with pytest.raises(RegistrationPageNotReady):
            page.reopen(_StubSource(["bad html"]), author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.CLOSED

    def test_reopen_of_a_page_closed_from_test_goes_back_to_test(self):
        """Not live: it never was. No readiness check, as nothing goes live."""
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        page.record_create(uuid.uuid4())
        page.close(author_id=uuid.uuid4(), from_test=True)
        page.reopen(_StubSource(["bad html"]), author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.TEST
        assert page.activity[-1].action is RegistrationPageAction.REOPEN

    def test_reopen_after_unpublish_then_close_from_test_goes_back_to_test(self):
        page = _published_page()
        page.unpublish(author_id=uuid.uuid4())
        page.close(author_id=uuid.uuid4(), from_test=True)
        page.reopen(_StubSource(), author_id=uuid.uuid4())
        assert page.status is RegistrationPageStatus.TEST

    def test_a_page_closed_with_nothing_recorded_before_reopens_to_test(self):
        """Older than the activity log: test is the safe side, it can be published from there."""
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        page.close(author_id=uuid.uuid4(), from_test=True)
        assert page.was_closed_from_test() is True

    def test_a_page_closed_with_no_close_recorded_reopens_live(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page", status=RegistrationPageStatus.CLOSED)
        assert page.was_closed_from_test() is False

    def test_reopen_from_test_raises(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        with pytest.raises(ValueError, match="TEST"):
            page.reopen(_StubSource(), author_id=uuid.uuid4())

    def test_reopen_from_published_raises(self):
        page = _published_page()
        with pytest.raises(ValueError, match="PUBLISHED"):
            page.reopen(_StubSource(), author_id=uuid.uuid4())


class TestHasEverBeenPublished:
    def test_false_when_no_activity(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.has_ever_been_published() is False

    def test_false_with_only_edit_activity(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.record_edit(uuid.uuid4(), "something")
        assert page.has_ever_been_published() is False

    def test_true_after_publish(self):
        page = _published_page()
        assert page.has_ever_been_published() is True

    def test_true_after_publish_then_unpublish(self):
        page = _published_page()
        page.unpublish(author_id=uuid.uuid4())
        assert page.has_ever_been_published() is True

    def test_true_after_publish_then_close(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        assert page.has_ever_been_published() is True


class TestLastPublishedAt:
    def test_none_when_never_published(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.last_published_at() is None

    def test_returns_the_publish_timestamp(self):
        page = _published_page()
        assert page.last_published_at() == page.activity[-1].created_at

    def test_returns_the_most_recent_publish(self):
        page = _published_page()
        page.unpublish(author_id=uuid.uuid4())
        page.publish(_StubSource(), author_id=uuid.uuid4())
        assert page.last_published_at() == page.activity[-1].created_at

    def test_kept_after_unpublish(self):
        """Back in Test, the page keeps its publish history."""
        page = _published_page()
        published_at = page.last_published_at()
        page.unpublish(author_id=uuid.uuid4())
        assert page.last_published_at() == published_at

    def test_kept_through_close_and_reopen(self):
        """Closing keeps the publish history, and reopening is not a publish."""
        page = _published_page()
        published_at = page.last_published_at()
        page.close(author_id=uuid.uuid4())
        assert page.last_published_at() == published_at
        page.reopen(_StubSource(), author_id=uuid.uuid4())
        assert page.last_published_at() == published_at


class TestNameAndLanguage:
    def test_default_to_empty_strings(self):
        """A page created without a name or language carries empty strings."""
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.name == ""
        assert page.language == ""

    def test_init_keeps_name_and_language(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), name="Español", language="es")
        assert page.name == "Español"
        assert page.language == "es"

    def test_rename_changes_name(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), name="Draft")
        page.rename("Variant A")
        assert page.name == "Variant A"

    def test_rename_strips_whitespace(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.rename("  Variant A  ")
        assert page.name == "Variant A"

    def test_rename_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.rename("Variant A")
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)

    def test_set_language_changes_language(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.set_language("cy")
        assert page.language == "cy"

    def test_set_language_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.set_language("cy")
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)


class TestCanBeDeleted:
    def test_true_for_a_never_published_page(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.can_be_deleted() is True

    def test_true_after_edits_only(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.record_edit(uuid.uuid4(), "something")
        assert page.can_be_deleted() is True

    def test_false_once_published(self):
        page = _published_page()
        assert page.can_be_deleted() is False

    def test_false_after_publish_then_unpublish(self):
        """Unpublishing does not undo the fact the slug was once live."""
        page = _published_page()
        page.unpublish(author_id=uuid.uuid4())
        assert page.can_be_deleted() is False

    def test_false_for_a_public_status_without_the_matching_activity(self):
        """A page that arrived at PUBLISHED without going through publish() is still public."""
        page = RegistrationPage(assembly_id=uuid.uuid4(), status=RegistrationPageStatus.PUBLISHED)
        assert page.can_be_deleted() is False

    def test_false_for_a_closed_page_without_the_matching_activity(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), status=RegistrationPageStatus.CLOSED)
        assert page.can_be_deleted() is False


class TestSlugsFrozen:
    def test_unfrozen_initially(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        assert page.slugs_frozen is False

    def test_frozen_after_publish(self):
        page = _published_page()
        assert page.slugs_frozen is True

    def test_unfrozen_after_publish_then_unpublish(self):
        page = _published_page()
        page.unpublish(author_id=uuid.uuid4())
        assert page.slugs_frozen is False

    def test_frozen_after_publish_then_close(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        assert page.slugs_frozen is True


class TestRecordEdit:
    def test_appends_one_entry(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        author_id = uuid.uuid4()
        page.record_edit(author_id, "Updated form HTML")
        assert len(page.activity) == 1
        entry = page.activity[0]
        assert entry.action is RegistrationPageAction.EDIT
        assert entry.author_id == author_id
        assert entry.text == "Updated form HTML"

    def test_uses_list_reassignment(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        old = page.activity
        page.record_edit(uuid.uuid4(), "foo")
        assert page.activity is not old

    def test_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        page.updated_at = datetime(2000, 1, 1, tzinfo=UTC)
        page.record_edit(uuid.uuid4(), "foo")
        assert page.updated_at > datetime(2000, 1, 1, tzinfo=UTC)


class TestRecordCreate:
    def test_appends_create_entry(self):
        page = RegistrationPage(assembly_id=uuid.uuid4())
        author_id = uuid.uuid4()
        page.record_create(author_id)
        entry = page.activity[0]
        assert entry.action is RegistrationPageAction.CREATE
        assert entry.author_id == author_id
        assert entry.text


class TestPublicLoadability:
    def test_published_is_publicly_loadable(self):
        page = _published_page()
        assert page.is_publicly_loadable() is True

    def test_test_status_is_publicly_loadable(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="a-page")
        assert page.status is RegistrationPageStatus.TEST
        assert page.is_publicly_loadable() is True

    def test_closed_is_not_publicly_loadable(self):
        page = _published_page()
        page.close(author_id=uuid.uuid4())
        assert page.is_publicly_loadable() is False

    def test_empty_url_slug_is_not_publicly_loadable(self):
        # A freshly created page is TEST with no slug; it has no URL to render at.
        page = RegistrationPage(assembly_id=uuid.uuid4(), url_slug="")
        assert page.status is RegistrationPageStatus.TEST
        assert page.is_publicly_loadable() is False


class TestCreateDetachedCopyAndIdentity:
    def test_create_detached_copy_is_equal_independent_object(self):
        page = RegistrationPage(
            assembly_id=uuid.uuid4(),
            url_slug="a-page",
            short_url_slug="ap",
            thank_you_html="<p>thanks</p>",
            thank_you_use_default=False,
            name="Cymraeg",
            language="cy",
        )
        page.record_create(uuid.uuid4())
        copy = page.create_detached_copy()
        assert copy is not page
        assert copy == page
        assert copy.assembly_id == page.assembly_id
        assert copy.name == page.name
        assert copy.language == page.language
        assert copy.url_slug == page.url_slug
        assert copy.short_url_slug == page.short_url_slug
        assert copy.source_type == page.source_type
        assert copy.thank_you_html == page.thank_you_html
        assert copy.thank_you_use_default is False
        assert copy.status == page.status
        assert copy.activity == page.activity
        assert copy.activity is not page.activity
        assert copy.created_at == page.created_at
        assert copy.updated_at == page.updated_at

    def test_eq_by_id(self):
        page_id = uuid.uuid4()
        page_a = RegistrationPage(assembly_id=uuid.uuid4(), registration_page_id=page_id)
        page_b = RegistrationPage(assembly_id=uuid.uuid4(), registration_page_id=page_id)
        assert page_a == page_b

    def test_hash_by_id(self):
        page_id = uuid.uuid4()
        page_a = RegistrationPage(assembly_id=uuid.uuid4(), registration_page_id=page_id)
        page_b = RegistrationPage(assembly_id=uuid.uuid4(), registration_page_id=page_id)
        assert hash(page_a) == hash(page_b)


class TestGenerateStarterFormHtml:
    def test_empty_schema_minimal_form(self):
        html = generate_starter_form_html([])

        assert '<form action="{{ form_action }}" method="post">' in html
        assert "{{ csrf_form_element }}" in html
        assert "{{ form_errors() }}" in html
        assert '<button type="submit">Register</button>' in html
        assert html.rstrip().endswith("</form>")

    def test_form_errors_appears_between_csrf_and_button(self):
        html = generate_starter_form_html([])

        csrf_pos = html.find("{{ csrf_form_element }}")
        form_errors_pos = html.find("{{ form_errors() }}")
        button_pos = html.find('<button type="submit">')
        assert -1 < csrf_pos < form_errors_pos < button_pos

    def test_text_field_renders_input_with_value_helper(self):
        fields = [_field("first_name", 0)]
        html = generate_starter_form_html(fields)

        assert '<label for="first_name">First name</label>' in html
        assert ('<input type="text" id="first_name" name="first_name" value="{{ value(\'first_name\') }}">') in html
        assert "{{ field_errors('first_name') }}" in html

    def test_email_field_renders_email_input_with_value_helper(self):
        fields = [_field("email", 0, field_type=FieldType.EMAIL)]
        html = generate_starter_form_html(fields)

        assert ('<input type="email" id="email" name="email" value="{{ value(\'email\') }}">') in html
        assert "{{ field_errors('email') }}" in html

    def test_longtext_field_renders_textarea_with_value_helper(self):
        fields = [_field("about", 0, field_type=FieldType.LONGTEXT)]
        html = generate_starter_form_html(fields)

        assert ('<textarea id="about" name="about">{{ value(\'about\') }}</textarea>') in html
        assert "{{ field_errors('about') }}" in html

    def test_integer_field_renders_number_input_with_value_helper(self):
        fields = [_field("age", 0, field_type=FieldType.INTEGER)]
        html = generate_starter_form_html(fields)

        assert ('<input type="number" id="age" name="age" value="{{ value(\'age\') }}">') in html
        assert "{{ field_errors('age') }}" in html

    def test_bool_field_renders_checkbox_with_checked_helper(self):
        fields = [_field("eligible", 0, field_type=FieldType.BOOL)]
        html = generate_starter_form_html(fields)

        assert (
            '<label><input type="checkbox" id="eligible" name="eligible" value="yes" '
            "{{ checked('eligible', 'yes') }}> Eligible</label>"
        ) in html
        assert "{{ field_errors('eligible') }}" in html
        assert 'type="radio"' not in html

    def test_bool_or_none_field_renders_single_checkbox(self):
        fields = [_field("can_attend", 0, is_fixed=True)]
        html = generate_starter_form_html(fields)

        assert html.count('name="can_attend"') == 1
        assert 'type="checkbox" id="can_attend" name="can_attend" value="yes"' in html
        assert "Not set" not in html

    def test_choice_radio_renders_per_option_radios_with_checked_helpers(self):
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female"), ChoiceOption(value="Male")],
            ),
        ]
        html = generate_starter_form_html(fields)

        assert "<legend>Gender</legend>" in html
        assert ('<input type="radio" name="gender" value="Female" {{ checked(\'gender\', \'Female\') }}>') in html
        assert "Female</label>" in html
        assert ('<input type="radio" name="gender" value="Male" {{ checked(\'gender\', \'Male\') }}>') in html
        assert "Male</label>" in html
        assert html.find('value="Female"') < html.find('value="Male"')
        assert "{{ field_errors('gender') }}" in html

    def test_choice_dropdown_not_required_includes_placeholder_and_selected_helpers(self):
        fields = [
            _field(
                "geo",
                0,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North"), ChoiceOption(value="South")],
            ),
        ]
        html = generate_starter_form_html(fields)

        assert '<select id="geo" name="geo">' in html
        assert '<option value="">' in html
        assert ("<option value=\"North\" {{ selected('geo', 'North') }}>North</option>") in html
        assert ("<option value=\"South\" {{ selected('geo', 'South') }}>South</option>") in html
        assert "{{ field_errors('geo') }}" in html

    def test_html_escapes_label_and_option_value(self):
        # Labels are HTML-escaped in <legend>, option values are HTML-escaped in
        # value="..." attributes. Inside Jinja string literals the raw value is
        # used (Jinja literals do not interpret HTML entities) so the helper can
        # compare against the literal value the browser submits.
        fields = [
            _field(
                "company",
                0,
                label="AT&T",
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="<Yes>")],
            ),
        ]
        html = generate_starter_form_html(fields)

        assert "AT&amp;T" in html
        assert "AT&T<" not in html
        assert "&lt;Yes&gt;" in html
        assert " {{ checked('company', '<Yes>') }}" in html

    def test_single_quote_in_option_value_is_escaped_in_jinja_literal(self):
        # An apostrophe inside the Jinja string literal must be escaped so the
        # template still parses; the raw character stays inside the HTML
        # attribute (where html.escape keeps it as the &#x27; entity).
        fields = [
            _field(
                "name_prefix",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="O'Brien")],
            ),
        ]
        html = generate_starter_form_html(fields)

        assert "checked('name_prefix', 'O\\'Brien')" in html

    def test_questions_alone_get_no_headings(self):
        """The fixed sections are gone: a heading appears only where a block puts one."""
        fields = [
            _field("first_name", 10),
            _field("eligible", 20, field_type=FieldType.BOOL),
        ]
        html = generate_starter_form_html(fields)

        assert "<h2" not in html
        assert html.find('name="first_name"') < html.find('name="eligible"')

    def test_fields_follow_sort_order(self):
        fields = [
            _field("second", 20),
            _field("first", 10),
        ]
        html = generate_starter_form_html(fields)

        assert html.find('name="first"') < html.find('name="second"')

    def test_a_block_sits_between_the_questions_around_it(self):
        fields = [
            _field("first_name", 10),
            _field("consent", 30),
        ]
        blocks = [_block(20, heading="The small print", body_html="<p>We keep your <strong>data</strong> safe.</p>")]
        html = generate_starter_form_html(fields, blocks)

        heading = html.find("<h2>The small print</h2>")
        body = html.find("<p>We keep your <strong>data</strong> safe.</p>")
        assert html.find('name="first_name"') < heading < body < html.find('name="consent"')

    def test_a_block_heading_is_escaped_and_cannot_open_a_template_tag(self):
        html = generate_starter_form_html([], [_block(10, heading="Tom & {{ Jerry }}")])

        assert "<h2>Tom &amp; &#123;&#123; Jerry &#125;&#125;</h2>" in html
        RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=html).render(
            RenderContext(csrf_form_element="", form_action="/r")
        )

    def test_a_block_body_cannot_open_a_template_tag(self):
        """No variables in blocks: a block reads the same in the starter HTML and anywhere else."""
        html = generate_starter_form_html([], [_block(10, body_html="<p>{{ project_title }} {% if %}</p>")])

        assert "<p>&#123;&#123; project_title &#125;&#125; &#123;% if %&#125;</p>" in html
        assert html.count("{{") == html.count("}}")

    def test_a_text_only_block_has_no_heading(self):
        html = generate_starter_form_html([], [_block(10, body_html="<p>Read this first.</p>")])

        assert "<h2" not in html
        assert "<p>Read this first.</p>" in html

    def test_effective_field_type_honoured_for_fixed_fields(self):
        fields = [_field("eligible", 0, is_fixed=True)]
        html = generate_starter_form_html(fields)

        assert 'type="checkbox" id="eligible" name="eligible" value="yes"' in html

    def test_required_attribute_on_required_text_field(self):
        fields = [
            _field(
                "email",
                0,
                field_type=FieldType.EMAIL,
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            )
        ]
        html = generate_starter_form_html(fields)

        assert ('<input type="email" id="email" name="email" value="{{ value(\'email\') }}" required>') in html

    def test_required_attribute_on_required_checkbox(self):
        fields = [
            _field(
                "consent",
                0,
                field_type=FieldType.BOOL_OR_NONE,
                is_fixed=True,
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            )
        ]
        html = generate_starter_form_html(fields)

        assert "{{ checked('consent', 'yes') }} required>" in html

    def test_no_field_is_omitted(self):
        fields = [
            _field("first_name", 0),
            _field(
                "internal_note",
                0,
                on_registration_page=FieldOnRegistrationPage.NO,
            ),
        ]
        html = generate_starter_form_html(fields)

        assert 'name="first_name"' in html
        assert 'name="internal_note"' not in html

    def test_required_dropdown_starts_on_placeholder_and_marks_required(self):
        fields = [
            _field(
                "geo",
                0,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North")],
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            ),
        ]
        html = generate_starter_form_html(fields)

        assert '<select id="geo" name="geo" required>' in html
        assert '<option value="">— Please choose —</option>\n<option value="North"' in html

    def test_render_round_trip_substitutes_tokens(self):
        fields = [_field("first_name", 0)]
        starter = generate_starter_form_html(fields)
        rendered = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html=starter,
        ).render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))

        assert "<csrf>" in rendered
        assert '<form action="/r/submit"' in rendered
        assert "{{ form_action }}" not in rendered
        assert "{{ csrf_form_element }}" not in rendered

    def test_generated_html_passes_readiness_check(self):
        fields = [_field("first_name", 0)]
        starter = generate_starter_form_html(fields)
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=starter)

        assert html.readiness_problems() == []

    def test_realistic_schema_shape(self):
        fields = [
            _field("eligible", 0, is_fixed=True),
            _field("can_attend", 10, is_fixed=True),
            _field("email", 0, field_type=FieldType.EMAIL, is_fixed=True),
            _field("first_name", 10),
            _field("last_name", 20),
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female"), ChoiceOption(value="Male")],
            ),
            _field(
                "geo_bucket",
                10,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North"), ChoiceOption(value="South")],
            ),
        ]
        html = generate_starter_form_html(fields)

        for key in ("eligible", "can_attend", "email", "first_name", "last_name", "gender", "geo_bucket"):
            assert f'name="{key}"' in html
            assert f"{{{{ field_errors('{key}') }}}}" in html
        for value in ("Female", "Male", "North", "South"):
            assert f'value="{value}"' in html
        assert html.find('name="eligible"') < html.find('name="email"') < html.find('name="gender"')

    def test_help_text_renders_hint_paragraph_linked_by_aria_describedby(self):
        """A text field's help_text becomes a hint paragraph the input points at."""
        fields = [_field("first_name", 0, help_text="As shown on your passport")]
        html = generate_starter_form_html(fields)

        assert '<p class="hint" id="first_name-hint">As shown on your passport</p>' in html
        assert 'aria-describedby="first_name-hint"' in html

    def test_help_text_is_escaped(self):
        """Organiser-typed help text is HTML-escaped in the generated form."""
        fields = [_field("nickname", 0, help_text="e.g. <b>Bob</b> & co")]
        html = generate_starter_form_html(fields)

        assert "e.g. &lt;b&gt;Bob&lt;/b&gt; &amp; co" in html
        assert "<b>Bob</b>" not in html

    def test_no_hint_markup_when_help_text_empty(self):
        """Without help_text there is no hint element and no aria-describedby."""
        fields = [_field("first_name", 0)]
        html = generate_starter_form_html(fields)

        assert "hint" not in html
        assert "aria-describedby" not in html

    def test_choice_radio_hint_sits_after_legend_and_describes_fieldset(self):
        """A radio group's hint follows the legend and the fieldset points at it."""
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female")],
                help_text="As you describe yourself",
            ),
        ]
        html = generate_starter_form_html(fields)

        assert '<fieldset aria-describedby="gender-hint">' in html
        legend_pos = html.find("<legend>Gender</legend>")
        hint_pos = html.find('<p class="hint" id="gender-hint">As you describe yourself</p>')
        assert -1 < legend_pos < hint_pos

    def test_checkbox_hint_follows_the_label(self):
        """A checkbox's hint renders after its label with the input pointing at it."""
        fields = [
            _field(
                "eligible",
                0,
                field_type=FieldType.BOOL,
                help_text="You must live in the area",
            ),
        ]
        html = generate_starter_form_html(fields)

        assert '<p class="hint" id="eligible-hint">You must live in the area</p>' in html
        assert 'aria-describedby="eligible-hint"' in html

    def test_choice_radio_option_help_text_renders_hints(self):
        """A ChoiceOption's help_text becomes a hint paragraph its radio points at."""
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[
                    ChoiceOption(value="Female", help_text="Includes trans women"),
                    ChoiceOption(value="Male"),
                ],
            ),
        ]
        html = generate_starter_form_html(fields)

        assert '<p class="hint" id="gender-1-item-hint">Includes trans women</p>' in html
        assert 'aria-describedby="gender-1-item-hint"' in html
        assert "gender-2-item-hint" not in html

    def test_date_field_renders_three_part_inputs_on_one_line(self):
        """A DATE field becomes day/month/year inputs the submission service already accepts."""
        fields = [_field("date_of_birth", 0, field_type=FieldType.DATE)]
        html = generate_starter_form_html(fields)

        assert "<legend>Date of birth</legend>" in html
        for part, size, placeholder in (("day", "2", "DD"), ("month", "2", "MM"), ("year", "4", "YYYY")):
            assert (
                f'<input type="text" inputmode="numeric" name="date_of_birth-{part}" size="{size}" '
                f'placeholder="{placeholder}" '
                f"value=\"{{{{ value('date_of_birth-{part}') }}}}\">"
            ) in html
        # The parts sit in a flex row so they share a line even unstyled.
        assert "display: flex" in html
        assert "{{ field_errors('date_of_birth') }}" in html
        # No single bare input remains for the field itself.
        assert 'name="date_of_birth"' not in html

    def test_required_date_field_marks_each_part_required(self):
        fields = [
            _field(
                "date_of_birth",
                0,
                field_type=FieldType.DATE,
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            )
        ]
        html = generate_starter_form_html(fields)

        for part in ("day", "month", "year"):
            assert f"value=\"{{{{ value('date_of_birth-{part}') }}}}\" required>" in html

    @pytest.mark.parametrize("generate", [generate_starter_form_html, generate_starter_form_html_govuk])
    def test_date_part_labels_and_placeholders_are_translated_and_escaped(self, generate, monkeypatch):
        """They are words on the organiser's form, so they come in the organiser's language."""
        translated = {"Day": "Nap", "Month": "Hónap", "Year": "<Év>", "DD": "NN", "MM": "HH", "YYYY": '"ÉÉÉÉ"'}
        monkeypatch.setattr(registration_page_module, "_", lambda message: translated[message])
        fields = [_field("date_of_birth", 0, field_type=FieldType.DATE)]

        html = generate(fields)

        assert "Nap" in html
        assert "Hónap" in html
        assert "&lt;Év&gt;" in html
        assert ">Day" not in html
        assert 'placeholder="NN"' in html
        assert 'placeholder="HH"' in html
        assert 'placeholder="&quot;ÉÉÉÉ&quot;"' in html
        assert 'placeholder="DD"' not in html

    def test_date_field_hint_describes_the_fieldset(self):
        fields = [
            _field(
                "date_of_birth",
                0,
                field_type=FieldType.DATE,
                help_text="For example, 27 3 1985",
            )
        ]
        html = generate_starter_form_html(fields)

        assert '<fieldset aria-describedby="date_of_birth-hint">' in html
        assert '<p class="hint" id="date_of_birth-hint">For example, 27 3 1985</p>' in html


class TestGenerateInitialIntroHtml:
    def test_writes_the_title_and_question_in_literally(self):
        html = generate_initial_intro_html("Town Hall Assembly", "How should we travel?")

        assert "<h1>Town Hall Assembly</h1>" in html
        assert "<p>How should we travel?</p>" in html
        assert "assembly_title" not in html

    def test_sits_in_the_govuk_grid_so_it_lines_up_with_the_form(self):
        html = generate_initial_intro_html("Title", "Question")

        assert html.startswith('<div class="govuk-grid-row">\n<div class="govuk-grid-column-two-thirds"')
        assert html.rstrip().endswith("</div>\n</div>")

    def test_leaves_out_the_paragraph_when_there_is_no_question(self):
        html = generate_initial_intro_html("Title", "  ")

        assert "<p>" not in html

    def test_escapes_html_in_the_assembly_text(self):
        html = generate_initial_intro_html("Fish & <Chips>", 'Say "hi"')

        assert "<h1>Fish &amp; &lt;Chips&gt;</h1>" in html
        assert "<p>Say &quot;hi&quot;</p>" in html

    def test_braces_in_the_assembly_text_render_as_written(self):
        intro = generate_initial_intro_html("{{ form_action }}", "{% if x %}")
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), intro_html=intro, form_html=READY_HTML)

        rendered = html.render(RenderContext(csrf_form_element="x", form_action="/u"))

        assert "&#123;&#123; form_action &#125;&#125;" in rendered
        assert html.readiness_problems() == []


class TestGenerateStarterFormHtmlLeavesOutTheIntro:
    def test_plain_form_does_not_carry_the_assembly_copy(self):
        html = generate_starter_form_html([])

        assert "{{ assembly_title }}" not in html
        assert "{{ assembly_question }}" not in html


class TestGenerateStarterFormHtmlGovuk:
    def test_empty_schema_minimal_form(self):
        html = generate_starter_form_html_govuk([])

        assert '<form action="{{ form_action }}" method="post">' in html
        assert "{{ csrf_form_element }}" in html
        assert "{{ form_errors() }}" in html
        assert '<button type="submit" class="govuk-button" data-module="govuk-button">Register</button>' in html
        assert html.rstrip().endswith("</div>\n</div>")

    def test_wraps_form_in_two_thirds_grid_column(self):
        html = generate_starter_form_html_govuk([])

        assert '<div class="govuk-grid-row">' in html
        assert 'class="govuk-grid-column-two-thirds"' in html

    def test_assembly_copy_lives_in_the_intro_not_the_form(self):
        html = generate_starter_form_html_govuk([])

        assert "{{ assembly_title }}" not in html
        assert "{{ assembly_question }}" not in html

    def test_no_inline_style_block(self):
        # The CSS needed for this markup lives in the main SCSS build, not
        # inline in the generated form HTML.
        html = generate_starter_form_html_govuk([])

        assert "<style>" not in html

    def test_text_field_renders_govuk_input_in_form_group(self):
        fields = [_field("first_name", 0)]
        html = generate_starter_form_html_govuk(fields)

        assert '<div class="govuk-form-group">' in html
        assert '<label class="govuk-label" for="first_name">First name</label>' in html
        assert (
            '<input class="govuk-input" type="text" id="first_name" name="first_name" '
            "value=\"{{ value('first_name') }}\">"
        ) in html
        assert "{{ field_errors('first_name') }}" in html

    def test_email_field_renders_govuk_email_input(self):
        fields = [_field("email", 0, field_type=FieldType.EMAIL)]
        html = generate_starter_form_html_govuk(fields)

        assert (
            '<input class="govuk-input" type="email" id="email" name="email" value="{{ value(\'email\') }}">'
        ) in html

    def test_integer_field_renders_govuk_number_input_with_no_width_modifier(self):
        fields = [_field("age", 0, field_type=FieldType.INTEGER)]
        html = generate_starter_form_html_govuk(fields)

        assert ('<input class="govuk-input" type="number" id="age" name="age" value="{{ value(\'age\') }}">') in html
        assert "govuk-input--width" not in html

    def test_longtext_field_renders_govuk_textarea(self):
        fields = [_field("about", 0, field_type=FieldType.LONGTEXT)]
        html = generate_starter_form_html_govuk(fields)

        assert ('<textarea class="govuk-textarea" id="about" name="about">{{ value(\'about\') }}</textarea>') in html
        assert "{{ field_errors('about') }}" in html

    def test_bool_field_renders_single_govuk_checkbox(self):
        fields = [_field("eligible", 0, field_type=FieldType.BOOL)]
        html = generate_starter_form_html_govuk(fields)

        assert '<div class="govuk-checkboxes" data-module="govuk-checkboxes">' in html
        assert '<div class="govuk-checkboxes__item">' in html
        assert (
            '<input class="govuk-checkboxes__input" type="checkbox" id="eligible" name="eligible" value="yes" '
            "{{ checked('eligible', 'yes') }}>"
        ) in html
        assert '<label class="govuk-label govuk-checkboxes__label" for="eligible">Eligible</label>' in html
        assert 'type="radio"' not in html

    def test_bool_or_none_field_renders_single_checkbox_not_three_options(self):
        fields = [_field("can_attend", 0, is_fixed=True)]
        html = generate_starter_form_html_govuk(fields)

        assert html.count('name="can_attend"') == 1
        assert "Not set" not in html

    def test_choice_radio_renders_govuk_radios_with_unique_ids(self):
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female"), ChoiceOption(value="Male")],
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<fieldset class="govuk-fieldset" role="group">' in html
        assert '<legend class="govuk-fieldset__legend govuk-fieldset__legend--s">Gender</legend>' in html
        assert '<div class="govuk-radios" data-module="govuk-radios">' in html
        assert (
            '<input class="govuk-radios__input" type="radio" id="gender" name="gender" value="Female" '
            "{{ checked('gender', 'Female') }}>"
        ) in html
        assert '<label class="govuk-label govuk-radios__label" for="gender">Female</label>' in html
        assert (
            '<input class="govuk-radios__input" type="radio" id="gender-2" name="gender" value="Male" '
            "{{ checked('gender', 'Male') }}>"
        ) in html
        assert '<label class="govuk-label govuk-radios__label" for="gender-2">Male</label>' in html
        assert html.find('value="Female"') < html.find('value="Male"')
        assert "{{ field_errors('gender') }}" in html

    def test_choice_dropdown_not_required_includes_govuk_placeholder(self):
        fields = [
            _field(
                "geo",
                0,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North"), ChoiceOption(value="South")],
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<select class="govuk-select" id="geo" name="geo">' in html
        assert '<option value="" disabled hidden selected>Please select...</option>' in html
        assert ("<option value=\"North\" {{ selected('geo', 'North') }}>North</option>") in html
        assert ("<option value=\"South\" {{ selected('geo', 'South') }}>South</option>") in html
        assert "{{ field_errors('geo') }}" in html
        assert "govuk-select govuk-!-width-full" not in html

    def test_required_dropdown_starts_on_placeholder_and_marks_required(self):
        fields = [
            _field(
                "geo",
                0,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North")],
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<select class="govuk-select" id="geo" name="geo" required>' in html
        assert '<option value="" disabled hidden selected>Please select...</option>\n<option value="North"' in html

    @pytest.mark.parametrize(
        ("field_type", "title"),
        [
            (FieldType.DATE, '<legend class="govuk-fieldset__legend govuk-fieldset__legend--s">Your area</legend>'),
            (
                FieldType.CHOICE_RADIO,
                '<legend class="govuk-fieldset__legend govuk-fieldset__legend--s">Your area</legend>',
            ),
            (FieldType.CHOICE_DROPDOWN, '<label class="govuk-label govuk-label--s" for="geo">Your area</label>'),
        ],
    )
    def test_date_and_choice_titles_are_bold(self, field_type, title):
        options = [ChoiceOption(value="North")] if field_type != FieldType.DATE else None
        html = generate_starter_form_html_govuk([
            _field("geo", 0, label="Your area", field_type=field_type, options=options)
        ])

        assert title in html
        # Only the title: the radio options and the date parts stay regular weight.
        assert len(re.findall(r"govuk-(?:label|fieldset__legend)--", html)) == 1

    @pytest.mark.parametrize(
        "field_type",
        [t for t in FieldType if t not in (FieldType.DATE, FieldType.CHOICE_RADIO, FieldType.CHOICE_DROPDOWN)],
    )
    def test_text_and_checkbox_labels_are_not_bold(self, field_type):
        html = generate_starter_form_html_govuk([_field("geo", 0, label="Your area", field_type=field_type)])

        assert ">Your area</label>" in html
        assert "govuk-label--" not in html

    def test_html_escapes_label_and_option_value(self):
        fields = [
            _field(
                "company",
                0,
                label="AT&T",
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="<Yes>")],
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert "AT&amp;T" in html
        assert "AT&T<" not in html
        assert "&lt;Yes&gt;" in html
        assert " {{ checked('company', '<Yes>') }}" in html

    def test_single_quote_in_option_value_is_escaped_in_jinja_literal(self):
        fields = [
            _field(
                "name_prefix",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="O'Brien")],
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert "checked('name_prefix', 'O\\'Brien')" in html

    def test_a_block_heading_gets_the_govuk_heading_class(self):
        fields = [_field("first_name", 20)]
        html = generate_starter_form_html_govuk(fields, [_block(10, heading="Your name")])

        assert '<h2 class="govuk-heading-l">Your name</h2>' in html
        assert html.find("Your name") < html.find('name="first_name"')

    def test_a_block_body_gets_default_govuk_classes(self):
        html = generate_starter_form_html_govuk([], [_block(10, body_html="<p>Hi</p><ul><li>One</li></ul>")])

        assert '<p class="govuk-body">Hi</p>' in html
        assert '<ul class="govuk-list govuk-list--bullet">' in html

    def test_fields_follow_sort_order(self):
        fields = [
            _field("second", 20),
            _field("first", 10),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert html.find('name="first"') < html.find('name="second"')
        assert "<h2" not in html

    def test_no_field_is_omitted(self):
        fields = [
            _field("first_name", 0),
            _field(
                "internal_note",
                0,
                on_registration_page=FieldOnRegistrationPage.NO,
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert 'name="first_name"' in html
        assert 'name="internal_note"' not in html

    def test_required_attribute_on_required_text_field(self):
        fields = [
            _field(
                "email",
                0,
                field_type=FieldType.EMAIL,
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            )
        ]
        html = generate_starter_form_html_govuk(fields)

        assert (
            '<input class="govuk-input" type="email" id="email" name="email" value="{{ value(\'email\') }}" required>'
        ) in html

    def test_required_attribute_on_required_checkbox(self):
        fields = [
            _field(
                "consent",
                0,
                field_type=FieldType.BOOL_OR_NONE,
                is_fixed=True,
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            )
        ]
        html = generate_starter_form_html_govuk(fields)

        assert "{{ checked('consent', 'yes') }} required>" in html

    def test_one_field_per_row_no_grid_columns_inside_form_group(self):
        # Fields are not known to relate to each other ahead of time, so
        # unlike a hand-authored form we never place two of them side by
        # side in a govuk-grid-row.
        fields = [
            _field("first_name", 0),
            _field("last_name", 10),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert "govuk-grid-column-one-half" not in html
        assert "govuk-grid-column-one-third" not in html

    def test_render_round_trip_substitutes_tokens(self):
        fields = [_field("first_name", 0)]
        starter = generate_starter_form_html_govuk(fields)
        rendered = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html=starter,
        ).render(RenderContext(csrf_form_element="<csrf>", form_action="/r/submit"))

        assert "<csrf>" in rendered
        assert '<form action="/r/submit"' in rendered
        assert "{{ form_action }}" not in rendered
        assert "{{ csrf_form_element }}" not in rendered

    def test_generated_html_passes_readiness_check(self):
        fields = [_field("first_name", 0)]
        starter = generate_starter_form_html_govuk(fields)
        html = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_html=starter)

        assert html.readiness_problems() == []

    def test_help_text_renders_govuk_hint_linked_by_aria_describedby(self):
        """A text field's help_text becomes a govuk-hint div the input points at."""
        fields = [_field("first_name", 0, help_text="As shown on your passport")]
        html = generate_starter_form_html_govuk(fields)

        assert '<div class="govuk-hint" id="first_name-hint">As shown on your passport</div>' in html
        assert 'aria-describedby="first_name-hint"' in html
        label_pos = html.find('<label class="govuk-label" for="first_name">')
        hint_pos = html.find('id="first_name-hint"')
        input_pos = html.find('<input class="govuk-input"')
        assert -1 < label_pos < hint_pos < input_pos

    def test_no_hint_markup_when_help_text_empty(self):
        """Without help_text there is no govuk-hint and no aria-describedby."""
        fields = [_field("first_name", 0)]
        html = generate_starter_form_html_govuk(fields)

        assert "govuk-hint" not in html
        assert "aria-describedby" not in html

    def test_choice_radio_hint_describes_the_fieldset(self):
        """A radio group's hint follows the legend and the fieldset points at it."""
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female")],
                help_text="As you describe yourself",
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<fieldset class="govuk-fieldset" role="group" aria-describedby="gender-hint">' in html
        assert '<div class="govuk-hint" id="gender-hint">As you describe yourself</div>' in html

    def test_checkbox_hint_uses_the_checkboxes_hint_class(self):
        """A checkbox's hint renders inside the item with the govuk-checkboxes__hint class."""
        fields = [
            _field(
                "eligible",
                0,
                field_type=FieldType.BOOL,
                help_text="You must live in the area",
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<div class="govuk-hint govuk-checkboxes__hint" id="eligible-hint">You must live in the area</div>' in (
            html
        )
        assert 'aria-describedby="eligible-hint"' in html

    def test_dropdown_hint_sits_between_label_and_select(self):
        """A dropdown's hint follows the label and the select points at it."""
        fields = [
            _field(
                "region",
                0,
                field_type=FieldType.CHOICE_DROPDOWN,
                options=[ChoiceOption(value="North")],
                help_text="The region you live in",
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<div class="govuk-hint" id="region-hint">The region you live in</div>' in html
        hint_pos = html.find('id="region-hint"')
        select_pos = html.find('<select class="govuk-select"')
        assert -1 < hint_pos < select_pos
        assert 'aria-describedby="region-hint"' in html

    def test_choice_radio_option_help_text_renders_as_item_hints(self):
        """A ChoiceOption's help_text becomes a govuk-radios__hint its radio points at."""
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[
                    ChoiceOption(value="Female", help_text="Includes trans women"),
                    ChoiceOption(value="Male"),
                ],
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert ('<div class="govuk-hint govuk-radios__hint" id="gender-item-hint">Includes trans women</div>') in html
        assert 'aria-describedby="gender-item-hint"' in html
        # The option without help text gets no hint element and no aria-describedby.
        assert "gender-2-item-hint" not in html

    def test_choice_radio_option_help_text_is_escaped(self):
        """Organiser-typed option help text is HTML-escaped."""
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Other", help_text="e.g. <b>self-described</b> & more")],
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert "e.g. &lt;b&gt;self-described&lt;/b&gt; &amp; more" in html
        assert "<b>self-described</b>" not in html

    def test_option_and_field_hints_coexist_with_distinct_ids(self):
        """A field-level hint and an option hint don't collide on ids."""
        fields = [
            _field(
                "gender",
                0,
                field_type=FieldType.CHOICE_RADIO,
                options=[ChoiceOption(value="Female", help_text="option hint")],
                help_text="field hint",
            ),
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<div class="govuk-hint" id="gender-hint">field hint</div>' in html
        assert '<div class="govuk-hint govuk-radios__hint" id="gender-item-hint">option hint</div>' in html

    def test_date_field_renders_the_govuk_date_input_pattern(self):
        """A DATE field renders the design-system date input: three labelled parts in a fieldset."""
        fields = [_field("date_of_birth", 0, field_type=FieldType.DATE)]
        html = generate_starter_form_html_govuk(fields)

        assert '<fieldset class="govuk-fieldset" role="group">' in html
        assert ('<legend class="govuk-fieldset__legend govuk-fieldset__legend--s">Date of birth</legend>') in html
        assert '<div class="govuk-date-input" id="date_of_birth">' in html
        for part, width, label, placeholder in (
            ("day", "2", "Day", "DD"),
            ("month", "2", "Month", "MM"),
            ("year", "4", "Year", "YYYY"),
        ):
            assert (
                f'<label class="govuk-label govuk-date-input__label" for="date_of_birth-{part}">{label}</label>'
            ) in html
            assert (
                f'<input class="govuk-input govuk-date-input__input govuk-input--width-{width}" '
                f'type="text" inputmode="numeric" id="date_of_birth-{part}" name="date_of_birth-{part}" '
                f'placeholder="{placeholder}" '
                f"value=\"{{{{ value('date_of_birth-{part}') }}}}\">"
            ) in html
        assert "{{ field_errors('date_of_birth') }}" in html
        assert html.count("govuk-date-input__item") == 3
        assert 'name="date_of_birth"' not in html

    def test_required_date_field_marks_each_part_required(self):
        fields = [
            _field(
                "date_of_birth",
                0,
                field_type=FieldType.DATE,
                on_registration_page=FieldOnRegistrationPage.YES_REQUIRED,
            )
        ]
        html = generate_starter_form_html_govuk(fields)

        for part in ("day", "month", "year"):
            assert f"value=\"{{{{ value('date_of_birth-{part}') }}}}\" required>" in html

    def test_date_field_hint_describes_the_fieldset(self):
        fields = [
            _field(
                "date_of_birth",
                0,
                field_type=FieldType.DATE,
                help_text="For example, 27 3 1985",
            )
        ]
        html = generate_starter_form_html_govuk(fields)

        assert '<fieldset class="govuk-fieldset" role="group" aria-describedby="date_of_birth-hint">' in html
        assert '<div class="govuk-hint" id="date_of_birth-hint">For example, 27 3 1985</div>' in html


class TestAutoReplyEnabled:
    def test_a_new_page_has_the_auto_reply_on(self):
        """Every page sent its auto-reply before it could be turned off, so on is the default."""
        assert RegistrationPage(assembly_id=uuid.uuid4()).auto_reply_enabled is True

    def test_set_auto_reply_enabled_turns_it_off_and_bumps_updated_at(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), updated_at=datetime(2026, 1, 1, tzinfo=UTC))

        page.set_auto_reply_enabled(False)

        assert page.auto_reply_enabled is False
        assert page.updated_at > datetime(2026, 1, 1, tzinfo=UTC)

    @pytest.mark.parametrize(
        ("enabled", "has_template", "sends"),
        [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
    )
    def test_sends_auto_reply_needs_it_on_and_a_template(self, enabled, has_template, sends):
        page = RegistrationPage(
            assembly_id=uuid.uuid4(),
            auto_reply_enabled=enabled,
            auto_reply_email_template_id=uuid.uuid4() if has_template else None,
        )
        assert page.sends_auto_reply() is sends

    def test_detached_copy_keeps_the_flag(self):
        page = RegistrationPage(assembly_id=uuid.uuid4(), auto_reply_enabled=False)
        assert page.create_detached_copy().auto_reply_enabled is False


class TestGenerateFormHtml:
    def test_accessible_style_uses_the_govuk_generator(self):
        """The accessible style gets the GOV.UK form."""
        fields = [_field("first_name", 10)]
        assert generate_form_html(ContentStyle.GOVUK, fields) == generate_starter_form_html_govuk(fields)

    def test_plain_style_uses_the_plain_generator(self):
        """The plain style gets the unstyled form."""
        fields = [_field("first_name", 10)]
        assert generate_form_html(ContentStyle.PLAIN, fields) == generate_starter_form_html(fields)

    def test_blocks_are_included(self):
        """Headings among the questions reach the generated form."""
        html = generate_form_html(ContentStyle.PLAIN, [], [_block(10, heading="About you")])
        assert "About you" in html


class TestFormHasQuestions:
    def test_no_fields(self):
        assert form_has_questions([]) is False

    def test_only_fields_off_the_page(self):
        """A field not asked on the registration page is not a question on the form."""
        assert form_has_questions([_field("notes", 10, on_registration_page=FieldOnRegistrationPage.NO)]) is False

    def test_a_field_on_the_page(self):
        assert form_has_questions([_field("first_name", 10)]) is True


class TestAutoGenerateForm:
    def test_off_by_default(self):
        """A source built without saying so keeps hand-edited behaviour."""
        assert RegistrationPageHtml(registration_page_id=uuid.uuid4()).auto_generate_form is False

    def test_set_auto_generate_form(self):
        source = RegistrationPageHtml(registration_page_id=uuid.uuid4())
        source.set_auto_generate_form(True)
        assert source.auto_generate_form is True
        source.set_auto_generate_form(False)
        assert source.auto_generate_form is False

    def test_regenerate_form_uses_the_page_style(self):
        """A plain-style page gets the plain form."""
        fields = [_field("first_name", 10)]
        source = RegistrationPageHtml(registration_page_id=uuid.uuid4(), content_style=ContentStyle.PLAIN)
        assert source.regenerate_form(fields, []) is True
        assert source.form_html == generate_starter_form_html(fields)

    def test_regenerate_form_moves_form_updated_at(self):
        """Regenerating counts as the form changing, so the "form is behind" warning stays quiet."""
        old = datetime(2020, 1, 1, tzinfo=UTC)
        source = RegistrationPageHtml(registration_page_id=uuid.uuid4(), form_updated_at=old)
        source.regenerate_form([_field("first_name", 10)], [])
        assert source.form_updated_at > old

    def test_regenerate_form_leaves_unchanged_html_alone(self):
        """No change, no new form_updated_at."""
        fields = [_field("first_name", 10)]
        old = datetime(2020, 1, 1, tzinfo=UTC)
        source = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(),
            form_html=generate_starter_form_html_govuk(fields),
            form_updated_at=old,
        )
        assert source.regenerate_form(fields, []) is False
        assert source.form_updated_at == old

    def test_form_differs_from_generated_when_edited(self):
        fields = [_field("first_name", 10)]
        source = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(), form_html=generate_starter_form_html_govuk(fields) + "<p>Mine</p>"
        )
        assert source.form_differs_from_generated(fields, []) is True

    def test_form_matches_generated(self):
        fields = [_field("first_name", 10)]
        source = RegistrationPageHtml(
            registration_page_id=uuid.uuid4(), form_html=generate_starter_form_html_govuk(fields)
        )
        assert source.form_differs_from_generated(fields, []) is False

    def test_detached_copy_keeps_the_flag(self):
        source = RegistrationPageHtml(registration_page_id=uuid.uuid4(), auto_generate_form=True)
        assert source.create_detached_copy().auto_generate_form is True
