// ABOUTME: Alpine component for one row of the All projects table: its actions menu and the archive confirmation
// ABOUTME: The menu is a WAI-ARIA menu button (menuButton); Archive opens the shared archive dialog over it

import { menuButton } from "./menu-button.js";

/**
 * Build the state for one All projects row.
 *
 * The menu behaves exactly as menuButton does. Its Archive item only opens the
 * archive confirmation: opening it dismisses the menu (the two surfaces would
 * otherwise overlap) and focuses the dialog's x-ref="initialFocus" button, the
 * archive action, since archiving can be undone. Cancelling hands focus back to
 * the kebab the user came from.
 *
 * The dialog is archive_dialog() drawn with open_expr="archiveOpen" and
 * close_expr="cancelArchive()".
 *
 * @returns {Object} Alpine component state
 */
export function projectRow() {
  return Object.assign(menuButton(), {
    archiveOpen: false,

    openArchive: function () {
      var self = this;
      self.open = false;
      self.archiveOpen = true;
      self.$nextTick(function () {
        if (self.$refs.initialFocus) self.$refs.initialFocus.focus();
      });
    },

    cancelArchive: function () {
      var self = this;
      // Find the kebab before the dialog goes: cancelArchive() is called from
      // inside the dialog, and once x-if has removed that element Alpine can no
      // longer resolve $refs from it.
      var toggle = self.$refs.menuToggle;
      self.archiveOpen = false;
      self.$nextTick(function () {
        if (toggle) toggle.focus();
      });
    },
  });
}
