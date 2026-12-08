// ABOUTME: Unit tests for the statusEdit Alpine component
// ABOUTME: Covers opening the status dropdown, picking a status, confirming a change and putting it back

import { describe, expect, it, vi } from "vitest";

import { statusEdit } from "./status-edit.js";

function buildRow(stored = "active") {
  const state = statusEdit();
  state.$el = { dataset: { status: stored } };
  state.$refs = {
    edit: { focus: vi.fn() },
    menuToggle: { focus: vi.fn() },
    initialFocus: { focus: vi.fn() },
  };
  state.$nextTick = (fn) => fn();
  state.init();
  return state;
}

describe("statusEdit", () => {
  it("starts at rest on the stored status", () => {
    const state = buildRow("archived");

    expect(state.editing).toBe(false);
    expect(state.isOpen).toBe(false);
    expect(state.isChosen("archived")).toBe(true);
  });

  it("opens the dropdown from the pencil and focuses it", () => {
    const state = buildRow();

    state.startEditing();

    expect(state.editing).toBe(true);
    expect(state.open).toBe(false);
    expect(state.$refs.menuToggle.focus).toHaveBeenCalled();
  });

  it("shows a picked status, shuts the menu and gives the focus back to the field", () => {
    const state = buildRow();
    state.startEditing();
    state.open = true;
    state.$refs.menuToggle.focus.mockClear();

    state.choose("archived");

    expect(state.isChosen("archived")).toBe(true);
    expect(state.isChosen("active")).toBe(false);
    expect(state.open).toBe(false);
    expect(state.$refs.menuToggle.focus).toHaveBeenCalled();
  });

  it("takes a changed status to its confirmation from the tick", () => {
    const state = buildRow();
    state.startEditing();
    state.choose("archived");

    state.save();

    expect(state.isOpen).toBe(true);
    expect(state.$refs.initialFocus.focus).toHaveBeenCalled();
  });

  it("closes the row from the tick when the status is unchanged", () => {
    const state = buildRow();
    state.startEditing();

    state.save();

    expect(state.isOpen).toBe(false);
    expect(state.editing).toBe(false);
    expect(state.$refs.edit.focus).toHaveBeenCalled();
  });

  it("puts the stored status back when the confirmation is cancelled", () => {
    const state = buildRow();
    state.startEditing();
    state.choose("archived");
    state.save();

    state.cancel();

    expect(state.isOpen).toBe(false);
    expect(state.editing).toBe(false);
    expect(state.isChosen("active")).toBe(true);
    expect(state.$refs.edit.focus).toHaveBeenCalled();
  });

  it("finds the pencil while the dialog is still there", () => {
    // As in confirmDialog: cancel() comes from inside the dialog, which can no
    // longer reach any ref once it is gone.
    const state = buildRow();
    const refs = state.$refs;
    Object.defineProperty(state, "$refs", {
      get: () => (state.isOpen ? refs : {}),
    });
    state.isOpen = true;
    state.editing = true;

    state.cancel();

    expect(refs.edit.focus).toHaveBeenCalled();
  });

  it("closes the row on Escape, and leaves an open dialog to close itself", () => {
    const state = buildRow();
    state.startEditing();
    state.choose("archived");
    state.save();

    state.onEscape();
    expect(state.isOpen).toBe(true);

    state.isOpen = false;
    state.onEscape();
    expect(state.editing).toBe(false);
    expect(state.isChosen("active")).toBe(true);
  });

  it("ignores Escape at rest", () => {
    const state = buildRow();

    state.onEscape();

    expect(state.$refs.edit.focus).not.toHaveBeenCalled();
  });
});
