// ABOUTME: Says so when a file input's htmx upload fails outright, and lets the same file be chosen again
// ABOUTME: For inputs marked data-upload-status: clears the input and shows the status region's data-upload-error text

/**
 * A file input that uploads on `change` has no button to press again. When
 * the request fails outright - a server error, a timeout, a dropped
 * connection - htmx swaps nothing in, so the file would stay chosen and
 * choosing it again would not fire `change`. For an input marked
 *
 *   <input type="file" hx-post="..." hx-trigger="change"
 *          data-upload-status="project-targets-uploading">
 *
 * this clears the input's value, so the same file can be chosen again, and
 * writes the text of its status region's data-upload-error attribute into the
 * region's [data-upload-error-text] element:
 *
 *   <div id="project-targets-uploading" role="status"
 *        data-upload-error="The file could not be uploaded...">
 *     <p class="csv-upload-pending">Uploading targets…</p>
 *     <p class="csv-upload-error" data-upload-error-text></p>
 *   </div>
 *
 * The region is always on the page, so the text is announced when it appears.
 * The text comes from the template, because a string in a .js file is never
 * translated. The next upload from that input clears it again.
 *
 * A refusal the server explains (a 422) is swapped in by init/htmx-422-swap.js
 * and is not a failure here.
 */

var FAILURE_EVENTS = ["htmx:responseError", "htmx:sendError", "htmx:timeout"];

function uploadInput(event) {
  var elt = event.detail && event.detail.elt;
  if (!elt || !elt.getAttribute) return null;
  return elt.getAttribute("data-upload-status") ? elt : null;
}

function messageSlot(input) {
  var region = document.getElementById(
    input.getAttribute("data-upload-status"),
  );
  if (!region) return null;
  var slot = region.querySelector("[data-upload-error-text]");
  return slot ? { region: region, slot: slot } : null;
}

/** The upload failed with nothing to swap in: free the input and say so. */
export function uploadFailed(input) {
  input.value = "";
  var target = messageSlot(input);
  if (target) {
    target.slot.textContent =
      target.region.getAttribute("data-upload-error") || "";
  }
}

/** A new upload is starting: the last failure no longer applies. */
export function uploadStarting(input) {
  var target = messageSlot(input);
  if (target) target.slot.textContent = "";
}

export function initUploadRetry() {
  FAILURE_EVENTS.forEach(function (name) {
    document.addEventListener(name, function (event) {
      var input = uploadInput(event);
      if (input) uploadFailed(input);
    });
  });
  document.addEventListener("htmx:beforeRequest", function (event) {
    var input = uploadInput(event);
    if (input) uploadStarting(input);
  });
}
