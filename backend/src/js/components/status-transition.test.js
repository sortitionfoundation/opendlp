// ABOUTME: Unit tests for the statusTransition Alpine component
// ABOUTME: Covers picking a status from the Change status menu and cancelling its reason form

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { statusTransition } from "./status-transition.js";

function buildBlock() {
  document.body.innerHTML = `
    <details id="selection-status-details">
      <textarea id="transition-comment-CONFIRMED"></textarea>
      <textarea id="transition-comment-WITHDRAWN"></textarea>
    </details>
    <button id="change-status-toggle" type="button">Change status</button>
  `;
  const state = statusTransition();
  state.$nextTick = (fn) => fn();
  return state;
}

describe("statusTransition", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
  });
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("starts with no reason form shown", () => {
    const state = buildBlock();

    expect(state.target).toBe("");
    expect(state.isTarget("CONFIRMED")).toBe(false);
  });

  it("shows the picked status's form and focuses its reason field", () => {
    const state = buildBlock();

    state.pick("CONFIRMED");

    expect(state.isTarget("CONFIRMED")).toBe(true);
    expect(state.isTarget("WITHDRAWN")).toBe(false);
    expect(document.activeElement.id).toBe("transition-comment-CONFIRMED");
  });

  it("opens a folded section when a status is picked", () => {
    const state = buildBlock();
    const details = document.getElementById("selection-status-details");
    expect(details.open).toBe(false);

    state.pick("WITHDRAWN");

    expect(details.open).toBe(true);
  });

  it("switches forms when another status is picked", () => {
    const state = buildBlock();
    state.pick("CONFIRMED");

    state.pick("WITHDRAWN");

    expect(state.isTarget("CONFIRMED")).toBe(false);
    expect(state.isTarget("WITHDRAWN")).toBe(true);
  });

  it("hides the form on cancel and focuses the menu button", () => {
    const state = buildBlock();
    state.pick("CONFIRMED");

    state.cancel();

    expect(state.target).toBe("");
    expect(document.activeElement.id).toBe("change-status-toggle");
  });

  it("does not fail when the block's elements are missing", () => {
    document.body.innerHTML = "";
    const state = statusTransition();
    state.$nextTick = (fn) => fn();

    expect(() => state.pick("CONFIRMED")).not.toThrow();
    expect(() => state.cancel()).not.toThrow();
  });
});
