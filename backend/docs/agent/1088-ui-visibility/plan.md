# sc-1088 · UI visibility and cross-platform consistency

Three pieces of feedback on the backoffice, each where people missed something
the interface should have shown them, or a platform drew it badly:

1. On Windows, the borders of input fields are faint and hard to see.
2. On a Mac, the group labels (`<optgroup>`) in a select's list are grey.
3. Tertiary buttons have no border until hovered, so people did not realise
   they could click them.

The design showcase (`/backoffice/showcase`) is the place to check all three:
the Input component section now includes a native select with option groups,
and the Button component section shows every variant and state.

## 1. Form-control borders

**Before.** Inputs, selects and textareas drew their edge in
`--color-borders-dividers` (neutral-200, `#E1E2E5`): 1.30:1 against white and
1.21:1 against the neutral-50 panels. WCAG 2.2 SC 1.4.11 (Non-text Contrast)
asks 3:1 for the boundary that identifies a control. Windows' ClearType
rendering and many office monitors make a 1.3:1 hairline close to invisible.

**After.** A new semantic token, `--color-input-border`, in
`static/backoffice/tokens/semantic.css`, points at neutral-500 (`#6F7482`).

| Neutral | Hex | on white (`--color-page-background`) | on neutral-50 (`--color-subtle-background-panels`) |
| --- | --- | --- | --- |
| 200 (dividers) | `#E1E2E5` | 1.30:1 | 1.21:1 |
| 300 (disabled borders) | `#C8CAD0` | 1.64:1 | 1.53:1 |
| 400 | `#9EA2AC` | 2.56:1 | 2.39:1 |
| 450 (tertiary button border, new) | `#878B96` | 3.41:1 | 3.18:1 |
| **500 (input border)** | `#6F7482` | **4.67:1** | **4.36:1** |

neutral-500 is the lightest of the original neutrals that reaches 3:1 on both
backgrounds; neutral-400 does not. Form fields use it. The new neutral-450
(section 3) also passes on both and is used only for tertiary buttons.

What uses the new token:

- The field macros in `components/input.html` (`input`, `textarea`,
  `select`, and the password field's Show button, which is part of the field),
  `components/select_dropdown.html`, `components/search_dropdown.html` and the
  outer edge of `components/prefixed_url_input.html`.
- Hand-written controls: the respondents status filter, the export dialog's
  status select, the replacement dialogs' number inputs, the number-to-select
  dialog, the rich editor's link dialog, the registration copy fields and their
  copy buttons, the registration dialogs' textareas, the respondent status
  and delete-reason textareas (which used Tailwind's `border-gray-300`, about
  1.5:1), the rich editor's editing area (`.rich-editor__content` in
  `main.css`) and the code editor (`src/js/backoffice/code-editor.js`).
- The showcase's own "Jump to section" selects, the interactive patterns page
  and the dev service-docs page, so copies taken from them start right.

What keeps `--color-borders-dividers`: dividers, cards, tables, dialog panels,
menus, the search dropdown's listbox panel, and the divider between a prefixed
input's prefix and its text.

**States.**

- Error: `--color-error-border` (error-400, 4.77:1 on white), unchanged.
- Disabled: `--color-disabled-borders` (neutral-300) together with the
  existing panel background and dimmed text, so a disabled field still looks
  disabled next to the darker enabled edge. Disabled controls are exempt from
  SC 1.4.11. A disabled field shown with `dim=false` keeps the normal edge, as
  it keeps the normal text colour.
- Focus: unchanged, the browser's default outline.

## 2. Option-group labels in a select

**Before.** No rule coloured `<optgroup>` or `<option>`, so the list was left
to the platform's defaults, and on a Mac the group labels came out grey, which
makes a group heading look disabled.

**After.** In the base layer of `static/backoffice/src/main.css`:

- `optgroup`: `--color-input-text`, `font-weight: 700`, `font-style: normal`.
- `option`: `--color-input-text`, `font-weight: 400` (so the options do not
  inherit the group's bold).
- `option:disabled`: `--color-placeholder-text`, so a disabled option still
  reads as disabled.

**Which browsers honour it.**

- On Windows and Linux, Chrome, Edge and Firefox draw the popup themselves and
  apply `color` and `font-weight` to `optgroup` and `option`. Checked in
  headless Chromium with the showcase select rendered as a list box
  (`size` set, which uses the same rules as the popup's rows): group labels
  bold and dark, options regular.
- On macOS, Safari and Chrome open the system menu for a select. That menu
  takes only some of the page's styling, and a group label is drawn as a
  system section header, so these rules may not change it there. This was
  not checked on a real Mac browser for this change; it needs a look on Safari
  and Chrome on macOS. If the label stays grey there, the remaining remedies
  are to avoid option groups in that select, or to use a custom listbox.
- Firefox on macOS draws its own popup and applies the rules.
- The closed select is unaffected: it already showed the chosen option in the
  input text colour.

## 3. Tertiary buttons

**Before.** `.btn--tertiary` was transparent with no border; only hover added
a background.

**After.** A resting border, `1px solid var(--color-button-tertiary-border)`,
a new button token that points at a new primitive, neutral-450 (`#878B96`,
between neutral-400 and neutral-500): 3.41:1 on white and 3.18:1 on the
neutral-50 panels, so it meets the 3:1 of WCAG 1.4.11 on both. It is lighter
than the form fields' neutral-500 on purpose: with neutral-500 a tertiary
button looked almost like a secondary one. The secondary button's border is
neutral-700 (12.42:1) on a white fill, so the two variants stay apart while
the tertiary edge still reads as a control. The border is 1px like the
secondary button's, so a tertiary button is now the same size as a secondary
one (2px taller and wider than before). Hover keeps its neutral-200 background.
Disabled: border `--color-disabled-borders`, text `--color-placeholder-text`,
transparent fill.

**Icon-only buttons (`.btn--icon`) get no border.** They sit in toolbars,
table rows and dialog headers in runs of several, where a box round each glyph
would be noise, and the glyph already marks them as controls. Danger buttons
(`.btn--danger`, red text) are also left as they were: they were not part of
the feedback, and their red text already sets them apart.

## After review (10 December)

Agreed at the daily: neutral-500 made every field edge too heavy. The field edge
moves halfway back towards the old look: `--color-input-border` now points at
neutral-450 (`#878B96`, 3.41:1 on white, 3.18:1 on neutral-50), the same grey
as the tertiary button border. A lighter grey (`#999`, 2.85:1 and 2.66:1) would
drop below the 3:1 of WCAG 1.4.11. The tertiary button's border stays lighter
than the secondary button's and is no darker than a field's.

## Select chevron and number spinner (design review)

Two further requests from design review, measured with Playwright in Chromium
159, WebKit 27.2 and Firefox 159 on macOS, on the input macro's 46px fields.

**Select chevron.** The input macro's `select` left the arrow to the platform:
Chrome and Firefox drew it about 4px from the right edge, and WebKit drew a
small macOS pop-up button that ignored the field's padding (23px tall, against
42px in Chrome and 39px in Firefox). `select_dropdown` had its own inline
chevron 12px from the edge. Now one rule in `main.css` (utilities layer, so
its padding wins over a `px-*` utility) gives every single-choice select
`appearance: none`, the chevron glyph of `icon_chevron_down` (20px,
neutral-500) 16px from the right edge, the same inset as the text on the left,
and `padding-right: 3rem`. `select_dropdown` drops its inline copy. All three
engines now draw the closed select the same: 46px tall, chevron 16px in. The
open list is unchanged (still the platform's menu, section 2).

**Number spinner.** The up/down arrows sat in the content box, so only the
middle 24px of the 46px field stepped the value (Chrome and WebKit; Firefox
about 18px). `input[type="number"]::-webkit-inner-spin-button` now stretches
over the field's vertical padding (`margin-block: -0.625rem`, the macro's
`py-2.5`); the field clips anything beyond its border, so hand-written number
inputs with less padding are covered too. Measured by clicking every 2px down
the arrow column: Chrome and WebKit step the value over 44px of 46px (all but
the border), top half up, bottom half down. Firefox exposes no styleable spin
button, so its arrows stay about 18px tall in the middle of the field. Full
height there would need custom stepper buttons in place of the native ones,
which this change does not add.

## Tests

- `tests/unit/test_control_borders.py`: both border tokens reach 3:1 against
  the page and panel backgrounds (computed from the token files); the tertiary
  border is lighter than the secondary button's and no darker than the fields'; no
  `<input>`, `<select>` or `<textarea>` in a template is edged in
  `--color-borders-dividers` or a Tailwind grey; `.btn--tertiary` has its
  border, `.btn--icon` none; `optgroup` and `option` have their colours.
- `tests/unit/test_input_macros.py`: the field macros use
  `--color-input-border`, the disabled border appears only when disabled, and
  the password toggle is edged like its field.
- `tests/unit/test_control_borders.py` also checks the select chevron rule
  (no native arrow, 16px inset, 3rem text stop, no inline chevron in the
  select macros) and the full-height spin button rule.
