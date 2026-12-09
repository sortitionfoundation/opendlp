// ABOUTME: Alpine component for a project's actions menu - a row of All projects, or a card of Your projects
// ABOUTME: The menu is a WAI-ARIA menu button (menuButton); Archive and Unarchive open their confirmations over it

import { menuButton } from "./menu-button.js";

/**
 * Open one of the confirmations: the menu goes (the two surfaces would
 * otherwise overlap) and the dialog's x-ref="initialFocus" button, its action,
 * takes the focus, since archiving and unarchiving can both be undone.
 */
function openConfirmation(self, flag) {
  self.open = false;
  self[flag] = true;
  self.$nextTick(function () {
    if (self.$refs.initialFocus) self.$refs.initialFocus.focus();
  });
}

/**
 * Dismiss a confirmation and hand focus back to the kebab the user came from.
 */
function cancelConfirmation(self, flag) {
  // Find the kebab before the dialog goes: cancelling is called from inside
  // the dialog, and once x-if has removed that element Alpine can no longer
  // resolve $refs from it.
  var toggle = self.$refs.menuToggle;
  self[flag] = false;
  self.$nextTick(function () {
    if (toggle) toggle.focus();
  });
}

/**
 * Build the state for one project's actions menu.
 *
 * The menu behaves exactly as menuButton does. Its Archive item opens the
 * archive confirmation, archive_dialog() drawn with open_expr="archiveOpen"
 * and close_expr="cancelArchive()"; its Unarchive item, on a card, opens
 * unarchive_dialog() drawn with open_expr="unarchiveOpen" and
 * close_expr="cancelUnarchive()".
 *
 * @returns {Object} Alpine component state
 */
export function projectRow() {
  return Object.assign(menuButton(), {
    archiveOpen: false,
    unarchiveOpen: false,

    openArchive: function () {
      openConfirmation(this, "archiveOpen");
    },

    cancelArchive: function () {
      cancelConfirmation(this, "archiveOpen");
    },

    openUnarchive: function () {
      openConfirmation(this, "unarchiveOpen");
    },

    cancelUnarchive: function () {
      cancelConfirmation(this, "unarchiveOpen");
    },
  });
}
