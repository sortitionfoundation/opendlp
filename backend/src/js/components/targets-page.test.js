// ABOUTME: Unit tests for the targetsPage Alpine component
// ABOUTME: Covers the add-target dialog and cloning a category from the blank block template

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { targetsPage } from "./targets-page.js";

const BLOCK_TEMPLATE = `
  <template id="category-template">
    <div id="bulk-category-__CAT__">
      <input type="hidden" data-sort-order="true" name="cat[__CAT__][sort_order]" value="" />
      <label for="bulk-name-__CAT__">Category Name</label>
      <input data-category-name="true" id="bulk-name-__CAT__" name="cat[__CAT__][name]" value="" />
      <table><tbody>
        <tr data-value-row="true">
          <td><input data-field="value" id="bulk-__CAT__-__ROW__-value" name="cat[__CAT__][values][__ROW__][value]" value="" /></td>
        </tr>
        <template>
          <tr>
            <td><input data-field="value" id="bulk-__CAT__-__ID__-value" name="cat[__CAT__][values][__ID__][value]" value="" /></td>
          </tr>
        </template>
      </tbody></table>
    </div>
  </template>`;

function pageState(existing = "", options = {}) {
  document.body.innerHTML = `
    <div>
      <button id="add-target-button">Add target</button>
      <input id="new-target-name" />
      <form>
        <div id="categories">${existing}</div>
        ${BLOCK_TEMPLATE}
      </form>
    </div>`;
  const state = targetsPage(options);
  state.$refs = {
    categories: document.getElementById("categories"),
    categoryTemplate: document.getElementById("category-template"),
    addTargetButton: document.getElementById("add-target-button"),
    newTargetName: document.getElementById("new-target-name"),
  };
  // Alpine's, reduced to what these tests need: run the callback now.
  state.$nextTick = (fn) => fn();
  return state;
}

function existingBlock(id, sortOrder) {
  // The name matters: it is how the page works out which "new-<n>" ids the
  // server has already rendered, so it has to match the real template.
  return `<div id="bulk-category-${id}"><input type="hidden" data-sort-order="true" name="cat[${id}][sort_order]" value="${sortOrder}" /></div>`;
}

let realLocation;

beforeEach(() => {
  realLocation = window.location;
  delete window.location;
  window.location = {
    assign: vi.fn(),
    replace: vi.fn(),
    href: "https://example.org/targets?edit=1",
  };
  document.body.innerHTML = "";
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  window.location = realLocation;
  vi.restoreAllMocks();
});

describe("targetsPage", () => {
  describe("the add-target dialog", () => {
    it("starts closed", () => {
      expect(pageState().addTargetOpen).toBe(false);
    });

    it("opens on an empty name and focuses the field", () => {
      const state = pageState();
      state.newCategoryName = "left over";
      state.openAddTarget();

      expect(state.addTargetOpen).toBe(true);
      expect(state.newCategoryName).toBe("");
      expect(document.activeElement).toBe(state.$refs.newTargetName);
    });

    it("gives focus back to the button when cancelled", () => {
      const state = pageState();
      state.openAddTarget();
      state.newCategoryName = "Age";
      state.cancelAddTarget();

      expect(state.addTargetOpen).toBe(false);
      expect(state.newCategoryName).toBe("");
      expect(document.activeElement).toBe(state.$refs.addTargetButton);
    });

    it("adds nothing when the name is empty", () => {
      const state = pageState();
      state.addTargetOpen = true;
      state.confirmAddTarget();

      expect(state.$refs.categories.children.length).toBe(0);
      // Still open, because there is nothing to close on.
      expect(state.addTargetOpen).toBe(true);
    });

    it("adds nothing when the name is only spaces", () => {
      const state = pageState();
      state.newCategoryName = "   ";
      state.confirmAddTarget();

      expect(state.$refs.categories.children.length).toBe(0);
    });

    it("closes and clears the name", () => {
      const state = pageState("", { editingAll: true });
      state.addTargetOpen = true;
      state.newCategoryName = "Age";
      state.confirmAddTarget();

      expect(state.addTargetOpen).toBe(false);
      expect(state.newCategoryName).toBe("");
    });

    it("brings the new block into view with its value box focused", () => {
      const state = pageState();
      state.newCategoryName = "Age";
      state.confirmAddTarget();

      const added = state.$refs.categories.lastElementChild;
      expect(added.scrollIntoView).toHaveBeenCalled();
      expect(document.activeElement).toBe(
        added.querySelector('[data-field="value"]'),
      );
    });
  });

  describe("cloning a category block", () => {
    it("does not reuse a category id the redisplayed form already carries", () => {
      // Same trap as the value rows: after a rejected save the form comes back
      // holding "new-1", and a counter starting at 0 names the next block the
      // same thing.
      const state = pageState(existingBlock("new-1", 10));
      state.init();
      const added = state.addCategory("Age");
      expect(added.id).not.toBe("bulk-category-new-1");
      expect(added.querySelector("[data-category-name]").name).toBe(
        "cat[new-2][name]",
      );
    });

    it("appends a block named for the new category", () => {
      const state = pageState();
      const added = state.addCategory("Age");

      expect(added.id).toBe("bulk-category-new-1");
      expect(added.querySelector("[data-category-name]").name).toBe(
        "cat[new-1][name]",
      );
      expect(added.querySelector("[data-category-name]").value).toBe("Age");
    });

    it("trims the name it was given", () => {
      const state = pageState();
      state.newCategoryName = "  Age  ";
      state.confirmAddTarget();

      expect(
        state.$refs.categories.querySelector("[data-category-name]").value,
      ).toBe("Age");
    });

    it("carries one blank value row, under an id addValue will not reissue", () => {
      const state = pageState();
      const added = state.addCategory("Age");

      const rows = added.querySelectorAll("[data-value-row]");
      expect(rows.length).toBe(1);
      expect(rows[0].querySelector("[data-field]").name).toBe(
        "cat[new-1][values][new-0][value]",
      );
    });

    it("gives each added category its own id", () => {
      const state = pageState();
      state.addCategory("Age");
      state.addCategory("Region");

      const ids = Array.from(state.$refs.categories.children).map(
        (el) => el.id,
      );
      expect(ids).toEqual(["bulk-category-new-1", "bulk-category-new-2"]);
    });

    it("points the block's labels at the fields they name", () => {
      const state = pageState();
      const added = state.addCategory("Age");

      expect(added.querySelector("label").htmlFor).toBe("bulk-name-new-1");
      expect(added.querySelector("[data-category-name]").id).toBe(
        "bulk-name-new-1",
      );
    });

    it("substitutes the category id inside the block's own row template", () => {
      const state = pageState();
      state.addCategory("Age");

      const rowTemplate = state.$refs.categories.querySelector("template");
      const rowInput = rowTemplate.content.querySelector("input");
      expect(rowInput.name).toBe("cat[new-1][values][__ID__][value]");
    });

    it("re-issues sort order across every block", () => {
      const state = pageState(
        existingBlock("a", "10") + existingBlock("b", "20"),
      );
      state.addCategory("Age");

      const orders = Array.from(
        state.$refs.categories.querySelectorAll("[data-sort-order]"),
      ).map((el) => el.value);
      expect(orders).toEqual(["10", "20", "30"]);
    });
  });

  describe("the unsaved-changes guard", () => {
    it("starts clean", () => {
      expect(pageState().editDirty).toBe(false);
    });

    it("is wired up when the page starts, links and all", () => {
      const listeners = vi.spyOn(document, "addEventListener");
      const windowListeners = vi.spyOn(window, "addEventListener");
      pageState().init();

      expect(listeners.mock.calls.some((c) => c[0] === "click")).toBe(true);
      expect(
        windowListeners.mock.calls.some((c) => c[0] === "beforeunload"),
      ).toBe(true);
    });

    it("counts an added target as an edit to lose", () => {
      const state = pageState("", { editingAll: true });
      state.newCategoryName = "Age";
      state.confirmAddTarget();

      expect(state.editDirty).toBe(true);
    });

    it("is not tripped by opening and cancelling the dialog", () => {
      const state = pageState();
      state.openAddTarget();
      state.newCategoryName = "Age";
      state.cancelAddTarget();

      expect(state.editDirty).toBe(false);
    });
  });

  describe("which mode the page opens in", () => {
    it("is the read-only view by default", () => {
      expect(pageState().editingAll).toBe(false);
    });

    it("is the edit form when the server says so", () => {
      expect(pageState("", { editingAll: true }).editingAll).toBe(true);
    });
  });

  describe("opening the add-target dialog as the page loads", () => {
    const OPTIONS = { editingAll: true, addTargetOnLoad: true };

    it("does not open it unless asked", () => {
      const state = pageState("", { editingAll: true });
      state.init();

      expect(state.addTargetOpen).toBe(false);
    });

    it("opens it, focused on the name, when asked", () => {
      window.location.href = "https://example.org/targets?edit=1&add=1";
      vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
      const state = pageState("", OPTIONS);
      state.init();

      expect(state.addTargetOpen).toBe(true);
      expect(document.activeElement).toBe(state.$refs.newTargetName);
    });

    it("takes add=1 off the address bar, so a reload does not open it again", () => {
      window.location.href = "https://example.org/targets?edit=1&add=1";
      const replaceState = vi
        .spyOn(window.history, "replaceState")
        .mockImplementation(() => {});
      pageState("", OPTIONS).init();

      expect(replaceState).toHaveBeenCalledWith(
        window.history.state,
        "",
        "https://example.org/targets?edit=1",
      );
    });
  });

  describe("discarding the edits", () => {
    const OPTIONS = { editingAll: true, discardUrl: "/targets" };

    it("goes straight back to the read-only page when there is nothing to lose", () => {
      const state = pageState("", OPTIONS);
      state.discardEdits();

      expect(state.leaveModalOpen).toBe(false);
      // In place of the form in the history, so back does not return to it.
      expect(window.location.replace).toHaveBeenCalledWith("/targets");
      expect(window.location.assign).not.toHaveBeenCalled();
    });

    it("asks first when there are edits to lose", () => {
      const state = pageState("", OPTIONS);
      state.markEditDirty();
      state.discardEdits();

      expect(state.leaveModalOpen).toBe(true);
      // Still editing: nothing is thrown away until the dialog is answered.
      expect(state.editingAll).toBe(true);
    });

    it("fetches the page again rather than hiding the form", () => {
      const state = pageState("", OPTIONS);
      state.markEditDirty();
      state.discardEdits();

      // The url the template passed in, not the one in the address bar: a
      // rejected save renders this page at the save-all POST url.
      expect(state.leaveUrl).toBe("/targets");
    });

    it("replaces the form in the history once the dialog agrees", () => {
      const state = pageState("", OPTIONS);
      state.markEditDirty();
      state.discardEdits();
      state.discardAndLeave();

      expect(window.location.replace).toHaveBeenCalledWith("/targets");
      expect(window.location.assign).not.toHaveBeenCalled();
    });
  });

  describe("the accept-all banner", () => {
    const TWO_SUGGESTIONS = `
      <tr data-suggestion-row="true" data-apply='{"a": 1}'></tr>
      <tr data-suggestion-row="true" data-apply='{"b": 2}'></tr>
      <tr data-suggestion-row="true"></tr>`;

    function withSuggestions(rows) {
      const state = pageState();
      document.body.insertAdjacentHTML(
        "beforeend",
        `<table><tbody>${rows}</tbody></table>`,
      );
      state.init();
      return state;
    }

    it("counts only the rows that write into the form", () => {
      const state = withSuggestions(TWO_SUGGESTIONS);
      expect(state.suggestionCount).toBe(2);
      expect(state.allSuggestionsAccepted).toBe(false);
    });

    it("says all are accepted once every row has been", () => {
      const state = withSuggestions(TWO_SUGGESTIONS);
      state.suggestionAccepted();
      expect(state.allSuggestionsAccepted).toBe(false);
      state.suggestionAccepted();
      expect(state.allSuggestionsAccepted).toBe(true);
    });

    it("offers to accept all again when one is undone", () => {
      const state = withSuggestions(TWO_SUGGESTIONS);
      state.suggestionAccepted();
      state.suggestionAccepted();
      state.suggestionUndone();
      expect(state.allSuggestionsAccepted).toBe(false);
      expect(state.suggestionsPending).toBe(1);
    });

    it("never says all are accepted when there were none to accept", () => {
      const state = withSuggestions("");
      state.suggestionAccepted();
      expect(state.allSuggestionsAccepted).toBe(false);
    });
  });
});
