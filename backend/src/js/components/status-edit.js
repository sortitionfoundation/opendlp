// ABOUTME: Alpine component for the Status row on the project details page: a pencil that opens a status dropdown
// ABOUTME: The dropdown is a menu of the statuses; the tick asks for confirmation of a change, the X puts it back

import { menuButton } from "./menu-button.js";

/**
 * Build the state for the Status row (project_details/_status_control.html),
 * as the project details design draws it (Figma 7247-10446 at rest,
 * 7247-10658 editing).
 *
 * At rest the row shows the status badge and a pencil. The pencil opens the
 * row: a field holding the status as a badge, with a chevron, and a tick and
 * an X beside it. The field is a menu button (menuButton, whose state and
 * keyboard handling this component carries) whose items are the statuses.
 * The tick takes a changed status to its confirmation dialog, since archiving
 * closes the project's published pages; with the status unchanged it closes
 * the row. The X, Escape or cancelling the dialog put the stored status back.
 *
 * The template gives the root data-status="<stored status>", the pencil
 * x-ref="edit", the field x-ref="menuToggle", the menu x-ref="menu", and the
 * dialog's chosen button x-ref="initialFocus". The dialog is drawn with
 * open_expr="isOpen" and close_expr="cancel()".
 *
 * @returns {Object} Alpine component state
 */
export function statusEdit() {
  var menu = menuButton();
  return Object.assign(menu, {
    editing: false,
    saved: "",
    choice: "",
    isOpen: false,

    init: function () {
      this.saved = this.$el.dataset.status || "";
      this.choice = this.saved;
    },

    startEditing: function () {
      var self = this;
      self.choice = self.saved;
      self.editing = true;
      self.$nextTick(function () {
        if (self.$refs.menuToggle) self.$refs.menuToggle.focus();
      });
    },

    /**
     * Pick a status from the menu: the field shows it, and the focus goes back
     * to the field so the tick is one Tab away.
     *
     * @param {string} value - the status picked
     */
    choose: function (value) {
      this.choice = value;
      this.open = false;
      if (this.$refs.menuToggle) this.$refs.menuToggle.focus();
    },

    isChosen: function (value) {
      return this.choice === value;
    },

    /** The tick: a changed status goes to its confirmation, an unchanged one closes the row. */
    save: function () {
      var self = this;
      self.open = false;
      if (self.choice === self.saved) {
        self.cancel();
        return;
      }
      self.isOpen = true;
      self.$nextTick(function () {
        if (self.$refs.initialFocus) self.$refs.initialFocus.focus();
      });
    },

    /** The X, Escape, or the dialog's safe action: the stored status again, the focus on the pencil. */
    cancel: function () {
      var self = this;
      // Found before the dialog goes: see confirmDialog's cancel().
      var pencil = self.$refs.edit;
      self.isOpen = false;
      self.open = false;
      self.choice = self.saved;
      self.editing = false;
      self.$nextTick(function () {
        if (pencil) pencil.focus();
      });
    },

    /** Escape with the menu shut: the dialog handles its own, otherwise the row closes. */
    onEscape: function () {
      if (this.isOpen || !this.editing) return;
      this.cancel();
    },
  });
}
