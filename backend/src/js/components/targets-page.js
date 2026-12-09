// ABOUTME: Alpine component for the targets page - which mode it is showing, and adding a target
// ABOUTME: A new target is cloned client-side; nothing exists until the form is saved

import {
  applyPlaceholder,
  highestNewIndex,
  renumberSortOrder,
} from "../lib/bulk-targets-dom.js";
import { urlRemoveParam } from "../lib/url-utils.js";
import { editGuard } from "./edit-guard.js";

// The blank row the template carries. addValue() issues new-1 onwards, so the
// row that arrives with the block takes the one id it will never reach.
var FIRST_ROW_ID = "new-0";

// Category ids, as save_all_parser names them.
var NEW_CATEGORY_ID = /^cat\[new-(\d+)\]/;

/**
 * Build the state for the targets page.
 *
 * The read-only view and the edit form are rendered by the same template:
 * `editingAll` decides which of them is on screen. They are different URLs -
 * the form is the view plus ?edit=1 - so the server sets `editingAll`, and the
 * back button leaves the form for the view.
 *
 * In the form, "Add target" names the target in a dialog and clones a blank
 * block into the form. Nothing is sent to the server, so no unsaved edit
 * elsewhere on the page is lost, and the target exists only once the form is
 * saved. On the read-only view it is a link to the form with ?add=1, which
 * opens the same dialog as the form loads.
 *
 * That last part is what the edit guard is here for. The edits live only in
 * this page until it is saved, and every link on it - the assembly tabs, the
 * way back to the dashboard, the header and the footer - would take them away
 * without a word. So this page asks editGuard to intercept links, which a page
 * that already funnels leaving through one control does not need to.
 *
 * @param {Object} [options] - configuration
 * @param {boolean} [options.editingAll=false] - whether the page opens in edit mode,
 *   as it does at ?edit=1 and when a rejected save redisplays the form
 * @param {boolean} [options.addTargetOnLoad=false] - open the "Add target" dialog
 *   as the page loads, as it does at ?add=1
 * @param {string} [options.discardUrl=""] - where "Discard changes" reloads from
 * @returns {Object} Alpine component state
 */
export function targetsPage(options) {
  return Object.assign({}, editGuard({ guardLinks: true }), {
    editingAll: Boolean(options && options.editingAll),
    addTargetOnLoad: Boolean(options && options.addTargetOnLoad),
    discardUrl: (options && options.discardUrl) || "",
    addTargetOpen: false,
    // The suggestion rows that write into the form, and how many of them are
    // not accepted yet. Kept as plain properties, not a getter: Object.assign
    // would read a getter once and copy the answer.
    suggestionCount: 0,
    suggestionsPending: 0,
    allSuggestionsAccepted: false,
    newCategoryName: "",
    newCategoryCount: 0,

    init: function () {
      // Start above whatever the server rendered, so a redisplayed form after a
      // rejected save cannot have two blocks sharing one id.
      this.newCategoryCount = highestNewIndex(
        this.$refs.categories,
        NEW_CATEGORY_ID,
      );
      this.suggestionCount = document.querySelectorAll(
        "[data-suggestion-row][data-apply]",
      ).length;
      this.suggestionsPending = this.suggestionCount;
      this.initEditGuard();
      if (this.addTargetOnLoad) this.openAddTargetOnLoad();
    },

    /**
     * Open the "Add target" dialog the read-only view's link asked for.
     *
     * ?add=1 comes off the address bar first, so that reloading the form, or
     * coming back to it, does not open the dialog again.
     */
    openAddTargetOnLoad: function () {
      window.history.replaceState(
        window.history.state,
        "",
        urlRemoveParam(window.location.href, "add"),
      );
      this.openAddTarget();
    },

    /**
     * Throw the unsaved edits away and go back to the read-only page.
     *
     * The read-only page is its own URL, and it takes this page's place in the
     * history rather than going after it, so the back button from there does
     * not return to the form.
     *
     * A clean form has nothing to lose, so it just goes. A dirty one asks
     * first, through the same dialog every other way off this page goes
     * through - the button is on screen the whole time the form is open, which
     * makes it easy to reach by accident as well as on purpose.
     */
    discardEdits: function () {
      if (!this.editDirty) {
        window.location.replace(this.discardUrl);
        return;
      }
      this.openLeaveModal(this.discardUrl, true);
    },

    /**
     * Accept every suggestion row on the page at once. Each one fills its own
     * value row in; nothing is saved until the form is.
     */
    acceptAllSuggestions: function () {
      window.dispatchEvent(new CustomEvent("suggestions-accept-all"));
    },

    /**
     * Keep count as suggestion rows are accepted and undone, so the banner
     * offering to accept them all can say instead that they all have been -
     * whether by its own button or one row at a time.
     */
    suggestionAccepted: function () {
      this.suggestionsPending = Math.max(0, this.suggestionsPending - 1);
      this.updateAllSuggestionsAccepted();
    },

    suggestionUndone: function () {
      this.suggestionsPending = Math.min(
        this.suggestionCount,
        this.suggestionsPending + 1,
      );
      this.updateAllSuggestionsAccepted();
    },

    updateAllSuggestionsAccepted: function () {
      this.allSuggestionsAccepted =
        this.suggestionCount > 0 && this.suggestionsPending === 0;
    },

    openAddTarget: function () {
      this.newCategoryName = "";
      this.addTargetOpen = true;
      var self = this;
      // The dialog's body is mounted by x-if, so its field only exists once
      // the flag above has been acted on.
      this.$nextTick(function () {
        if (self.$refs.newTargetName) self.$refs.newTargetName.focus();
      });
    },

    cancelAddTarget: function () {
      this.addTargetOpen = false;
      this.newCategoryName = "";
      // Back to the control that opened it, so a keyboard user is where they were.
      if (this.$refs.addTargetButton) this.$refs.addTargetButton.focus();
    },

    confirmAddTarget: function () {
      var name = this.newCategoryName.trim();
      if (!name) return;

      var block = this.addCategory(name);
      this.addTargetOpen = false;
      this.newCategoryName = "";
      // The new target exists only in the page, so leaving now would lose it.
      this.markEditDirty();
      this.revealCategory(block);
    },

    /**
     * Clone a blank category block into the form under the given name.
     *
     * The block takes a "new-<n>" id, the shape save_all_parser reads as
     * "create this one", and arrives with the single blank value row its
     * template carries.
     *
     * @param {string} name - the category name to fill in
     * @returns {Element} the block that was appended
     */
    addCategory: function (name) {
      this.newCategoryCount += 1;
      var fragment = this.$refs.categoryTemplate.content.cloneNode(true);
      var block = fragment.firstElementChild;
      applyPlaceholder(block, "__CAT__", "new-" + this.newCategoryCount);
      applyPlaceholder(block, "__ROW__", FIRST_ROW_ID);

      var nameInput = block.querySelector("[data-category-name]");
      if (nameInput) {
        // Both, so the value survives and locators keyed on the attribute find it.
        nameInput.value = name;
        nameInput.setAttribute("value", name);
      }

      this.$refs.categories.appendChild(fragment);
      renumberSortOrder(this.$refs.categories);
      return block;
    },

    /**
     * Bring a newly added block into view, ready to be filled in.
     *
     * Waits a tick because the block is only shown once `editingAll` has been
     * acted on, and an element that is still display:none cannot be scrolled to.
     *
     * @param {Element} block - the category block to reveal
     */
    revealCategory: function (block) {
      this.$nextTick(function () {
        var input = block.querySelector('[data-field="value"]');
        // Focused without its own scroll, so the smooth one below is what runs.
        if (input) input.focus({ preventScroll: true });
        if (block.scrollIntoView) {
          block.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      });
    },
  });
}
