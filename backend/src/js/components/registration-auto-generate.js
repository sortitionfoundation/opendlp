// ABOUTME: The registration page's switch for generating the form from the questions, and its confirmation
// ABOUTME: One of the slices composed into registrationPageController

/**
 * Build the auto-generate slice of the registration page controller.
 *
 * The switch sits in its own form and saves as soon as it changes. Turning it
 * on rebuilds the form from the questions, so when the form has been edited by
 * hand the change is held back and a confirmation opens instead: "keep" puts
 * the switch back to off, "discard" turns it on and submits.
 *
 * The open flag lives on the page controller rather than a nested component
 * so the editor's Esc handler (closePageGuarded) can see the dialog is open
 * and leave closing it to the dialog.
 *
 * Expects `$refs.autoGenerateForm`, `$refs.autoGenerateSwitch` and
 * `$refs.keepFormHtmlBtn` in the page.
 *
 * @param {Object} options - configuration
 * @param {boolean} [options.formHasEdits=false] - whether the form HTML differs from the generated form
 * @returns {Object} a flat slice of Alpine component state
 */
export function registrationAutoGenerate(options) {
  return {
    formHasEdits: Boolean(options.formHasEdits),
    autoGenerateConfirmOpen: false,

    autoGenerateChanged: function (event) {
      var turningOn = event.target.checked;
      if (turningOn && this.formHasEdits) {
        event.target.checked = false;
        this.openAutoGenerateConfirm();
        return;
      }
      this.$refs.autoGenerateForm.requestSubmit();
    },

    openAutoGenerateConfirm: function () {
      var self = this;
      self.autoGenerateConfirmOpen = true;
      self.$nextTick(function () {
        if (self.$refs.keepFormHtmlBtn) self.$refs.keepFormHtmlBtn.focus();
      });
    },

    keepFormHtml: function () {
      this.autoGenerateConfirmOpen = false;
      this.$refs.autoGenerateSwitch.focus();
    },

    discardEditsAndRegenerate: function () {
      this.autoGenerateConfirmOpen = false;
      this.$refs.autoGenerateSwitch.checked = true;
      this.$refs.autoGenerateForm.requestSubmit();
    },
  };
}
