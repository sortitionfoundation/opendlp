// ABOUTME: Unit tests for the projectRow Alpine component
// ABOUTME: Covers the menu it inherits and the archive and unarchive confirmations' focus handling

import { describe, expect, it, vi } from "vitest";

import { projectRow } from "./project-row.js";

function buildRow() {
  const state = projectRow();
  state.$refs = {
    menuToggle: { focus: vi.fn() },
    initialFocus: { focus: vi.fn() },
  };
  state.$nextTick = (fn) => fn();
  return state;
}

describe("projectRow menu", () => {
  it("starts with the menu and the confirmation closed", () => {
    const state = buildRow();

    expect(state.open).toBe(false);
    expect(state.archiveOpen).toBe(false);
  });

  it("closes the menu on demand", () => {
    const state = buildRow();
    state.open = true;

    state.closeMenu();

    expect(state.open).toBe(false);
  });
});

describe("projectRow archive confirmation", () => {
  it("dismisses the menu and opens the dialog", () => {
    const state = buildRow();
    state.open = true;

    state.openArchive();

    expect(state.open).toBe(false);
    expect(state.archiveOpen).toBe(true);
  });

  it("focuses the archive action when the dialog opens", () => {
    const state = buildRow();

    state.openArchive();

    expect(state.$refs.initialFocus.focus).toHaveBeenCalled();
  });

  it("closes the dialog and gives focus back to the kebab on cancel", () => {
    const state = buildRow();
    state.openArchive();

    state.cancelArchive();

    expect(state.archiveOpen).toBe(false);
    expect(state.$refs.menuToggle.focus).toHaveBeenCalled();
  });
});

describe("projectRow unarchive confirmation", () => {
  it("starts closed", () => {
    expect(buildRow().unarchiveOpen).toBe(false);
  });

  it("dismisses the menu, opens the dialog and focuses its action", () => {
    const state = buildRow();
    state.open = true;

    state.openUnarchive();

    expect(state.open).toBe(false);
    expect(state.unarchiveOpen).toBe(true);
    expect(state.archiveOpen).toBe(false);
    expect(state.$refs.initialFocus.focus).toHaveBeenCalled();
  });

  it("closes the dialog and gives focus back to the kebab on cancel", () => {
    const state = buildRow();
    state.openUnarchive();

    state.cancelUnarchive();

    expect(state.unarchiveOpen).toBe(false);
    expect(state.$refs.menuToggle.focus).toHaveBeenCalled();
  });
});
