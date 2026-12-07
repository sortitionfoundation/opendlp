// ABOUTME: Unit tests for the submitOnChange Alpine component
// ABOUTME: Covers that submit() submits the form the component sits on

import { describe, expect, it, vi } from "vitest";

import { submitOnChange } from "./submit-on-change.js";

describe("submitOnChange", () => {
  it("submits the form it sits on", () => {
    const form = document.createElement("form");
    form.requestSubmit = vi.fn();
    const component = submitOnChange();
    component.$root = form;

    component.submit();

    expect(form.requestSubmit).toHaveBeenCalledTimes(1);
  });
});
