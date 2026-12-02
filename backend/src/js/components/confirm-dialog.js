// ABOUTME: Alpine component for an action that is confirmed in an alert dialog before it is taken
// ABOUTME: Opening moves focus to the dialog's chosen button; cancelling gives focus back to the opener

/**
 * Build the state for one confirmed action: the button that asks, and the
 * controlled_alert_dialog() it opens.
 *
 * The dialog is drawn with open_expr="isOpen" and close_expr="cancel()". The
 * button that should take the focus when the dialog opens carries
 * x-ref="initialFocus": the action itself where it can be undone, as archiving
 * a project can, or the safe action where it cannot. The opener carries
 * x-ref="opener" and gets the focus back when the dialog is cancelled. The
 * action itself submits a form, so choosing it needs nothing here.
 *
 * Usage:
 *   <div x-data="confirmDialog">
 *     <button type="button" x-ref="opener" @click="open()">Archive project</button>
 *     {% call controlled_alert_dialog(..., open_expr="isOpen", close_expr="cancel()") %}
 *       <form method="post" ...>
 *         <button type="button" @click="cancel()">Keep it active</button>
 *         <button type="submit" x-ref="initialFocus">Archive project</button>
 *       </form>
 *     {% endcall %}
 *   </div>
 *
 * @returns {Object} Alpine component state
 */
export function confirmDialog() {
  return {
    isOpen: false,

    open: function () {
      var self = this;
      self.isOpen = true;
      self.$nextTick(function () {
        if (self.$refs.initialFocus) self.$refs.initialFocus.focus();
      });
    },

    cancel: function () {
      var self = this;
      // Find the opener before the dialog goes. cancel() is called from inside
      // the dialog (Escape, the backdrop, the safe action), and Alpine resolves
      // $refs from the element a call came from: once x-if has removed that
      // element from the page, it can no longer reach the opener.
      var opener = self.$refs.opener;
      self.isOpen = false;
      self.$nextTick(function () {
        if (opener) opener.focus();
      });
    },
  };
}
