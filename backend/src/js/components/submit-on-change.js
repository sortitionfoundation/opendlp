// ABOUTME: Alpine component for a form that saves itself as soon as one of its controls changes
// ABOUTME: For a lone switch whose form has no other fields, so it needs no Save button

/**
 * Build the submitOnChange component state.
 *
 * Put x-data="submitOnChange" and @change="submit()" on a <form>. Changing any
 * control inside it submits the form, exactly as its submit button would. Keep
 * a submit button inside <noscript> so the form still works without JavaScript.
 *
 * Only for a form whose single control takes effect at once, like a switch:
 * a form with several fields must not submit halfway through being filled in.
 *
 * @returns {Object} Alpine component state
 */
export function submitOnChange() {
  return {
    submit: function () {
      this.$root.requestSubmit();
    },
  };
}
