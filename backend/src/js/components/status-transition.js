// ABOUTME: Alpine component for the Selection status block on the respondent pages: a Change status menu
// ABOUTME: Picking a status opens its reason form; Cancel closes it and gives the focus back to the menu button

/**
 * Build the state for the Selection status block
 * (components/respondent_status_form.html), as the respondent details design
 * draws it (Figma 6378-8948).
 *
 * The block holds a "Change status" menu button (dropdown_button, with its own
 * menuButton scope) and one reason form per status in the menu. A menu item
 * calls pick() with its status: the form for that status shows, the section
 * opens if it was folded, and the form's reason field takes the focus. The
 * form's Cancel calls cancel(), which hides it and focuses the menu button.
 *
 * pick() runs from inside the nested menuButton scope, so the elements are
 * found by id rather than through $refs: the section is
 * #selection-status-details, a status's reason field
 * #transition-comment-<STATUS>, and the menu button #change-status-toggle.
 *
 * @returns {Object} Alpine component state
 */
export function statusTransition() {
  return {
    target: "",

    /**
     * Show the reason form for a status picked from the menu.
     *
     * @param {string} value - the status picked, e.g. "CONFIRMED"
     */
    pick: function (value) {
      this.target = value;
      var details = document.getElementById("selection-status-details");
      if (details) details.open = true;
      this.$nextTick(function () {
        var field = document.getElementById("transition-comment-" + value);
        if (field) field.focus();
      });
    },

    isTarget: function (value) {
      return this.target === value;
    },

    /** The form's Cancel: no form shown, the focus back on the menu button. */
    cancel: function () {
      this.target = "";
      this.$nextTick(function () {
        var toggle = document.getElementById("change-status-toggle");
        if (toggle) toggle.focus();
      });
    },
  };
}
