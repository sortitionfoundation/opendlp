"""ABOUTME: Guards the visible edges of controls: form fields use --color-input-border (3:1 against the page),
ABOUTME: tertiary buttons have a resting border lighter than a secondary button's that still reaches 3:1, and a select's optgroup labels are not left to the platform's grey"""

import re
from pathlib import Path

import pytest

from opendlp import config

TOKENS = config.get_static_path() / "backoffice" / "tokens"
MAIN_CSS = config.get_static_path() / "backoffice" / "src" / "main.css"
TEMPLATES = config.get_templates_path()

DEFINITION_RE = re.compile(r"(--[a-z0-9-]+)\s*:\s*([^;]+);")
VAR_RE = re.compile(r"^var\(\s*(--[a-z0-9-]+)\s*\)$")
FORM_CONTROL_TAGS = {"input", "select", "textarea"}
# WCAG 2.2 SC 1.4.11 Non-text Contrast: the boundary that identifies a control needs 3:1.
NON_TEXT_CONTRAST = 3.0


def _tokens() -> dict[str, str]:
    found: dict[str, str] = {}
    for name in ("primitive.css", "semantic.css"):
        found.update({k: v.strip() for k, v in DEFINITION_RE.findall((TOKENS / name).read_text())})
    return found


def _resolve(token: str, tokens: dict[str, str]) -> str:
    value = tokens[token]
    while match := VAR_RE.match(value):
        value = tokens[match.group(1)]
    return value


def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _css_rule(selector: str) -> str:
    match = re.search(r"(?m)^\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", MAIN_CSS.read_text())
    assert match is not None, f"no {selector} rule in main.css"
    return match.group(1)


def _controls_using(token: str, root: Path) -> list[str]:
    """Form controls (input, select, textarea) whose start tag references the token."""
    found = []
    for template in sorted(root.rglob("*.html")):
        text = template.read_text()
        for match in re.finditer(re.escape(token), text):
            tag = re.match(r"<\s*([a-zA-Z0-9]+)", text[text.rfind("<", 0, match.start()) :])
            if tag and tag.group(1).lower() in FORM_CONTROL_TAGS:
                line = text.count("\n", 0, match.start()) + 1
                found.append(f"{template.relative_to(root)}:{line}")
    return found


class TestBorderContrast:
    @pytest.mark.parametrize("token", ["--color-input-border", "--color-button-tertiary-border"])
    @pytest.mark.parametrize("background", ["--color-page-background", "--color-subtle-background-panels"])
    def test_a_control_edge_has_3_to_1_against_the_background(self, token: str, background: str) -> None:
        tokens = _tokens()

        ratio = _contrast(_resolve(token, tokens), _resolve(background, tokens))

        assert ratio >= NON_TEXT_CONTRAST, f"{token} on {background} is {ratio:.2f}:1"

    def test_the_divider_token_is_too_faint_for_a_control(self) -> None:
        # Why form controls have their own token: the divider colour stays light on purpose.
        tokens = _tokens()

        ratio = _contrast(_resolve("--color-borders-dividers", tokens), _resolve("--color-page-background", tokens))

        assert ratio < NON_TEXT_CONTRAST


class TestFormControlBorders:
    def test_the_scan_finds_a_control_and_skips_other_elements(self, tmp_path: Path) -> None:
        (tmp_path / "page.html").write_text(
            '<div style="border: 1px solid var(--x)"></div>\n'
            '<input type="text"\n       style="border: 1px solid var(--x)" />\n'
            '<select x-on:change="a => b" style="border: 1px solid var(--x)"></select>'
        )

        assert _controls_using("--x", tmp_path) == ["page.html:3", "page.html:4"]

    def test_no_form_control_is_edged_in_the_divider_colour(self) -> None:
        offenders = _controls_using("--color-borders-dividers", TEMPLATES)

        assert not offenders, f"use var(--color-input-border) for a form control's border: {offenders}"

    def test_no_template_edges_a_control_in_a_tailwind_grey(self) -> None:
        offenders = [
            str(template.relative_to(TEMPLATES))
            for template in sorted(TEMPLATES.rglob("*.html"))
            if re.search(r"<(?:input|select|textarea)\b[^>]*\bborder-gray-\d+", template.read_text())
        ]

        assert not offenders


class TestTertiaryButton:
    def test_it_has_a_resting_border_in_the_tertiary_border_colour(self) -> None:
        rule = _css_rule(".btn--tertiary")

        assert "border: 1px solid var(--color-button-tertiary-border)" in rule

    def test_its_border_is_lighter_than_a_secondary_buttons(self) -> None:
        # Lighter edge, so a tertiary button does not pass for a secondary one; the 3:1 floor is checked above.
        tokens = _tokens()
        tertiary = _luminance(_resolve("--color-button-tertiary-border", tokens))

        assert tertiary > _luminance(_resolve("--color-button-secondary-border", tokens))

    def test_its_border_is_no_darker_than_a_fields(self) -> None:
        # A tertiary button never outweighs the fields around it.
        tokens = _tokens()
        tertiary = _luminance(_resolve("--color-button-tertiary-border", tokens))

        assert tertiary >= _luminance(_resolve("--color-input-border", tokens))

    def test_its_border_is_as_wide_as_the_secondary_buttons(self) -> None:
        # Same box size, so swapping one variant for the other does not move a layout.
        assert "border: 1px solid" in _css_rule(".btn--secondary")

    def test_an_icon_only_button_has_no_resting_border(self) -> None:
        assert "border" not in _css_rule(".btn--icon")


class TestSelectOptions:
    def test_optgroup_labels_are_in_the_input_text_colour_and_bold(self) -> None:
        rule = _css_rule("optgroup")

        assert "color: var(--color-input-text)" in rule
        assert "font-weight: 700" in rule

    def test_options_are_in_the_input_text_colour(self) -> None:
        assert "color: var(--color-input-text)" in _css_rule("option")


class TestSelectChevron:
    def test_a_select_draws_its_own_chevron(self) -> None:
        # The platform arrow sat about 4px from the edge, and Safari's pop-up button ignored the padding.
        rule = _css_rule("select:not([multiple]):not([size])")

        assert "appearance: none" in rule
        assert "background-image: url(" in rule

    def test_the_chevron_sits_as_far_in_as_the_text_and_the_text_stops_before_it(self) -> None:
        rule = _css_rule("select:not([multiple]):not([size])")

        assert "background-position: right 1rem center" in rule
        assert "background-size: 1.25rem" in rule
        assert "padding-right: 3rem" in rule

    @pytest.mark.parametrize("name", ["components/input.html", "components/select_dropdown.html"])
    def test_the_select_macros_leave_the_chevron_to_main_css(self, name: str) -> None:
        # An inline background-image or padding-right would win over the shared rule.
        source = (TEMPLATES / "backoffice" / name).read_text()

        assert "background-image" not in source
        assert "padding-right" not in source


class TestNumberSpinner:
    def test_the_spin_button_spans_the_fields_padding(self) -> None:
        # Full-height up/down targets in Chrome, Edge and Safari; the margin is the input macro's py-2.5.
        rule = _css_rule('input[type="number"]::-webkit-inner-spin-button')

        assert "align-self: stretch" in rule
        assert "margin-block: -0.625rem" in rule
