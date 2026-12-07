// ABOUTME: Tests for the switch that generates the registration form from the questions
// ABOUTME: Covers when turning it on asks first, and what each answer does

import { describe, expect, it, vi } from "vitest";

import { registrationAutoGenerate } from "./registration-auto-generate.js";

/**
 * The slice reaches for Alpine's $nextTick and $refs, which Alpine supplies at
 * runtime. Driving the returned object directly means supplying them here.
 */
function slice(formHasEdits) {
  const state = registrationAutoGenerate({ formHasEdits: formHasEdits });
  state.$nextTick = (callback) => callback();
  state.$refs = {
    autoGenerateForm: { requestSubmit: vi.fn() },
    autoGenerateSwitch: { checked: false, focus: vi.fn() },
    keepFormHtmlBtn: { focus: vi.fn() },
  };
  return state;
}

function change(checked) {
  return { target: { checked: checked } };
}

describe("registrationAutoGenerate", () => {
  it("submits at once when turned off", () => {
    const state = slice(true);

    state.autoGenerateChanged(change(false));

    expect(state.$refs.autoGenerateForm.requestSubmit).toHaveBeenCalledTimes(1);
    expect(state.autoGenerateConfirmOpen).toBe(false);
  });

  it("submits at once when turned on and the form has no edits to lose", () => {
    const state = slice(false);

    state.autoGenerateChanged(change(true));

    expect(state.$refs.autoGenerateForm.requestSubmit).toHaveBeenCalledTimes(1);
    expect(state.autoGenerateConfirmOpen).toBe(false);
  });

  it("asks first when turned on and the form has edits", () => {
    const state = slice(true);
    const event = change(true);

    state.autoGenerateChanged(event);

    expect(state.$refs.autoGenerateForm.requestSubmit).not.toHaveBeenCalled();
    expect(state.autoGenerateConfirmOpen).toBe(true);
    expect(event.target.checked).toBe(false);
    expect(state.$refs.keepFormHtmlBtn.focus).toHaveBeenCalled();
  });

  it("keeping the HTML leaves the switch off and submits nothing", () => {
    const state = slice(true);
    state.autoGenerateChanged(change(true));

    state.keepFormHtml();

    expect(state.autoGenerateConfirmOpen).toBe(false);
    expect(state.$refs.autoGenerateSwitch.checked).toBe(false);
    expect(state.$refs.autoGenerateForm.requestSubmit).not.toHaveBeenCalled();
    expect(state.$refs.autoGenerateSwitch.focus).toHaveBeenCalled();
  });

  it("discarding the edits turns the switch on and submits", () => {
    const state = slice(true);
    state.autoGenerateChanged(change(true));

    state.discardEditsAndRegenerate();

    expect(state.autoGenerateConfirmOpen).toBe(false);
    expect(state.$refs.autoGenerateSwitch.checked).toBe(true);
    expect(state.$refs.autoGenerateForm.requestSubmit).toHaveBeenCalledTimes(1);
  });
});
