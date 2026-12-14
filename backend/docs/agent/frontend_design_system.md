# Frontend Design System

## GOV.UK Design System with Sortition Foundation Branding

This project uses the GOV.UK Frontend framework v5.11.1 with custom Sortition Foundation styling. The design system is built using Sass/SCSS compilation.

## Key Files

- `src/scss/application.scss` - Main SCSS file importing govuk-frontend and custom styles
- `src/scss/_sortition.scss` - Sortition Foundation color palette variables
- `static/css/application.css` - Compiled CSS output (never edit directly)

## Build Pipeline

Frontend assets (CSS and JavaScript) must be built using npm before running the application.
There are three build tools: Dart Sass (GOV.UK CSS), Tailwind (backoffice CSS), and esbuild
(backoffice JavaScript bundles). See [Frontend Build](../frontend_build.md) for the full picture.

```bash
# Build everything (CSS + JS) once
just build-all
# or: npm run build

# Build CSS only
just build-css        # GOV.UK (npm run build:sass)
just build-backoffice # backoffice Tailwind (npm run build:backoffice)

# Build JS only
just build-js         # esbuild (npm run build:js)

# Watch and rebuild on changes
just watch-css        # or watch-backoffice / watch-js

# Build and run application
just run  # Automatically runs build-all first
```

### Tailwind v4 notes for the backoffice CSS

- **Classes Tailwind cannot see** — built by string concatenation in a Jinja
  macro, or added by JavaScript at runtime — go in the `@source inline(...)`
  line at the top of `static/backoffice/src/main.css`. v4 ignores a `safelist`
  key in `tailwind.config.js`, so a class listed there is silently purged.
- **A class used with a variant** (`file:`, `hover:`, `md:` …) must be declared
  with `@utility`, as the `text-*` typography classes are. v4 generates no
  variants for classes inside `@layer components`, and says nothing about it.

## Sortition Foundation Color Palette

Custom color variables defined in `_sortition.scss`:

```scss
$hot-pink: #e91e63;
$burnt-orange: #ff7043;
$purple-red: #9c27b0;
$blood-red: #c62828;
$sap-green: #4caf50;
$woad-blue: #3f51b5;
$scarlet-red: #f44336;
$saffron-yellow: #ffeb3b;
$buttermilk: #f5f5dc;
$dark-grey: #424242;
$white: #ffffff;
```

## Backoffice Design Tokens

The backoffice (Tailwind) side uses CSS custom properties as design tokens:

- `static/backoffice/tokens/primitive.css` - raw palette (`--color-brand-400`, `--color-neutral-600`, spacing, fonts, radii, shadows)
- `static/backoffice/tokens/semantic.css` - purpose-based aliases (`--color-primary-action`, `--color-body-text`, `--color-links`, status colours)

Rules for using tokens in templates:

- **Every `var(--...)` referenced in a template must be defined in one of the two token files.** An undefined token is not an error - `var(--x)` with no fallback silently resolves to the inherited value, so links render in body-text colour and status banners lose their background. `tests/unit/test_design_tokens.py` enforces this in CI.
- Prefer semantic tokens over primitives (`--color-links`, not `--color-info-600`).
- Never invent a token name in a template. If no existing token fits, add a semantic alias to `semantic.css` first.
- Status colours use a `100/400/600` scale (background/border/text), with purpose-named aliases `--color-{success,warning,error,info}-{background,border,text}`. There are no `-500`/`-700` shades - use `-400` for borders/strokes and `-600` for text.
- Errors are drawn in the error tokens, never in a brand colour. The error reds are the design's own (the Colors section of the OpenDLP UI Figma file: error-100 #FCEBE7, error-400 #D6361A, error-600 #B42318), kept apart from the brand crimson so an error never looks like a primary action. A field in error has its border in `--color-error-border` and its message in `--color-error-text`, and a link inside an error (an error summary's links) takes `--color-error-text` like the text around it. `tests/unit/test_error_colours.py` pins the values and fails if a template draws an error in `--color-primary-action`; the field macros' own tests are in `tests/unit/test_input_macros.py`.
- A form control's edge is `--color-input-border` (neutral-450, 3.41:1 on white, 3.18:1 on the neutral-50 panels), never `--color-borders-dividers` (neutral-200, 1.30:1), which is for dividers, cards, tables and panels. WCAG 1.4.11 asks 3:1 for a control's boundary, and the divider grey all but disappears on many Windows screens. That covers every `<input>`, `<select>` and `<textarea>`, a button that is part of a field (the password Show button, a copy button beside a read-only field) and the rich and code editors. A disabled field takes `--color-disabled-borders`; a field in error `--color-error-border`. `tests/unit/test_control_borders.py` computes the contrast from the token files and fails on a form control edged in the divider colour or a Tailwind grey.
- A select's `optgroup` labels are bold in `--color-input-text`, and its options are in `--color-input-text` (base layer of `main.css`). The macOS system menu that Safari and Chrome use for a select may ignore this; see `docs/agent/1088-ui-visibility/plan.md`.
- A single-choice `<select>` draws its own chevron (`main.css`, utilities layer): `appearance: none`, a 20px chevron 16px from the right edge and `padding-right: 3rem`, so the text stops 12px before it. Don't set a `background-image` or `padding-right` inline on a select; that overrides the shared chevron.
- A number field's up/down arrows take the field's full height in Chrome, Edge and Safari (`::-webkit-inner-spin-button` in `main.css`, its negative margin matching the input macro's `py-2.5`). Firefox has no styleable spin button and keeps its own, shorter arrows.
- Links are link blue. Both link tokens, `--color-links` and `--color-link-text`, are the design's info-600 (#2B5FA6), and a link needs one of them set explicitly because the Tailwind preflight sets `a { color: inherit }`. A link is never coloured with `--color-primary-action`, the brand crimson of primary buttons: `tests/unit/test_link_colours.py` fails on one, apart from the one exception it names, the page header's back arrow, an icon control.

## Button Variants

The `button` macro (`templates/backoffice/components/button.html`) renders
`.btn` plus one variant class from `static/backoffice/src/main.css`:

| Variant | Resting look | Border |
| --- | --- | --- |
| `primary` | brand fill, white text | none |
| `secondary` | white fill | 1px `--color-button-secondary-border` (neutral-700) |
| `tertiary` | transparent | 1px `--color-button-tertiary-border` (neutral-450, 3.41:1 on white, 3.18:1 on neutral-50) |
| `danger` | transparent, error-red text | none |
| `icon` | transparent, glyph only | none |

- Secondary and tertiary have the same 1px border, so they are the same size
  and swapping one for the other does not move a layout. Primary, danger and
  icon have none and are 2px smaller each way.
- Tertiary has a resting border because without one people did not see it was
  a button until they hovered it. Its border is neutral-450, lighter than the
  form fields' neutral-500, so it stays distinct from secondary's neutral-700
  while still passing 3:1 (WCAG 1.4.11). Icon-only buttons have none: they sit in
  toolbars, table rows and dialog headers, and the glyph marks them as
  controls.
- Disabled: secondary and tertiary keep their shape with a lighter border
  (`--color-placeholder-text` and `--color-disabled-borders`); text in
  `--color-placeholder-text`.

## HTML Template Requirements

All templates must extend `base.html` which includes:

### 1. Required CSS classes on body element

```html
<body class="govuk-template__body govuk-frontend-supported"></body>
```

### 2. CSS import (compiled, not CDN)

```html
<link
  rel="stylesheet"
  href="{{ url_for('static', filename='css/application.css') }}"
/>
```

### 3. JavaScript initialization

```html
<script
  nonce="{{ csp_nonce }}"
  src="{{ url_for('static', filename='js/vendor/govuk-frontend.js', v=static_hashes('js/vendor/govuk-frontend.js')) }}"
></script>
<script nonce="{{ csp_nonce }}">
  document.addEventListener("DOMContentLoaded", function () {
    if (typeof window.GOVUKFrontend !== "undefined") {
      window.GOVUKFrontend.initAll();
    }
  });
</script>
```

## Jinja Macro Composition: `caller` Scope

Composable wrapper macros (dialog atoms, cards, etc.) use `{% call my_macro() %}...{% endcall %}`
blocks as content slots. Jinja has one sharp edge here: **the special `caller` variable is
unreachable inside a nested `{% call %}` block.** When a macro body opens a `{% call %}` block,
Jinja rebinds `caller` for the inner macro, shadowing the outer macro's own caller. Referencing
`{{ caller() }}` inside the block raises `UndefinedError: No caller defined` at render time —
there is no compile-time warning, and it broke every modal once (see PR #195 / commit 5d884ea).

```jinja
{# ❌ BROKEN — caller() inside a {% call %} block cannot see modal's caller #}
{% macro modal() %}
    {% call dialog_body() %}{{ caller() }}{% endcall %}
{% endmacro %}

{# ✅ CORRECT — capture the content first, then pass it into the nested slot #}
{% macro modal() %}
    {% set body_content = caller() %}
    {% call dialog_body() %}{{ body_content }}{% endcall %}
{% endmacro %}
```

Rules of thumb:

- Never reference `caller()` inside a `{% call %}` block. Capture it first with
  `{% set content = caller() %}` — `caller()` returns `Markup`, so autoescaping does not
  double-escape the captured content.
- Nesting wrapper macros arbitrarily deep is fine; only the bare `caller` name is affected.
- A `{% call %}` block containing only static markup (e.g. a close button passed to
  `dialog_header`) is safe — the problem is exclusively the `caller()` reference.
- Prefer this capture pattern over inlining the wrapped macro's HTML: inlining duplicates the
  atom's markup and the copies drift apart when the atom changes.

## Dialogs Over Dialogs

A dialog dims everything beneath it, including any dialog it opened over. That
only holds if it is drawn on a higher layer, and the layer comes from a fixed
z-index table in `static/backoffice/src/main.css`, chosen by where the dialog
sits in the page - not by when it opened. Two dialogs in the same host get the
same layer, and the second one's backdrop ends up beneath the first one's panel.

- A dialog that can open while another dialog is open - a confirmation, the Link
  dialog, "Discard changes?" - passes `stacked=true` to `controlled_modal()` or
  `controlled_alert_dialog()`. The leave guard (`components/leave_guard_modal.html`)
  and the Link dialog (`components/rich_editor_link_modal.html`) always do.
- A dialog swapped into a fragment host over a takeover panel is lifted by the
  `[data-fragment-dialog-host]` / `[data-takeover-dialog-host]` rules - mark the
  host and it is handled.
- Adding a layer to the table? Update the table at the top of the dialog styles
  in `main.css` with it.
- Every BDD step ends with a check that at most one open dialog is undimmed (see
  "Open dialogs are checked after every step" in `docs/testing.md`), so a
  scenario that reaches the nesting catches a mistake. A nesting no scenario
  reaches is not checked.

This has gone wrong three times. Two ways to make the layer follow opening
order instead are written up in `docs/agent/future_work/dialog_stacking.md`.

## Logo

The OpenDLP logo files live in `static/img/`. Use these for the product logo and favicon:

| File                           | Use                                                                    |
| ------------------------------ | ---------------------------------------------------------------------- |
| `opendlp-logo-light.svg`       | Full logo for **light** backgrounds (dark burgundy wordmark)           |
| `opendlp-logo-dark.svg`        | Full logo for **dark** backgrounds (pale pink wordmark)                |
| `opendlp-small-sized-logo.svg` | Compact logo for tight spaces such as a header bar (light backgrounds) |
| `opendlp-favicon.svg`          | Favicon / browser tab icon (16×16 viewBox)                             |

- "Light" and "dark" name the **background** the logo sits on, not the colour of the logo.
- The arch alone, without the words, is `opendlp-favicon.svg`: the set has no separate
  arch file. Above the sign in and sign up titles (`public/_page_heading.html`) it is
  scaled up and cut to the arch with `object-cover`, as the favicon's square frame leaves
  space above and below it.
- For general OpenDLP branding - headers, the favicon, anywhere the product identifies
  itself - use the OpenDLP logo. `favicon.ico` is the older favicon; do not use it for new
  work.
- `logosortition.svg`/`logosortition.png` is the **Sortition Foundation** logo. Show it only
  where the page is talking about, or linking to, the Sortition Foundation - never as the
  OpenDLP product logo.
- The logo is not an icon - it does not go in `icons.html` (see Icons below).

## Icons

- Every UI icon lives in `templates/backoffice/components/icons.html`, one macro per glyph.
  Import the macro; never paste an inline `<svg>` into a template
  (`tests/unit/test_icons.py` fails the build on a raw `<svg>` outside a short allowlist).
- The house family is **Lucide**, taken verbatim from the "Icons" sheet of the
  OpenDLP - UI Figma file (node `5032:8946`): stroke-width 2, round caps and joins,
  24-grid, `fill="none"`, `stroke="currentColor"`. Need a new icon? Export it from
  that sheet and add a macro; do not draw your own or mix in another family.
- Uniform signature `icon_name(classes="w-4 h-4")` (classes in `w-* h-*` order); an empty
  `classes` emits no class attribute for call sites that size the glyph from CSS
  (a `.btn-icon` slot, `.dialog-close`). A few status icons also take `style` for a colour.
- Every glyph carries `aria-hidden="true"`. The accessible name belongs to the wrapping
  control, per `docs/agent/component_accessibility.md`.
- What counts as an icon: the glyph names an action or a status. Brand marks
  (`components/brand_marks.html`), the product logo, diagram illustrations and GOV.UK
  pagination arrows are not icons and stay where they are.
- Three deliberate exceptions are drawn to fill their slot instead of the 24 grid:
  the stepper's `icon_check_20`/`icon_warning_20` and the checkbox's `icon_check_12`.
  Do not reuse them elsewhere.

## Accessibility Requirements

- All interactive elements must be keyboard accessible
- Color contrast ratios must meet WCAG standards
- Screen reader compatibility maintained
- Mobile navigation close button hidden but functional for assistive technology
- Focus styles use saffron-yellow highlighting
