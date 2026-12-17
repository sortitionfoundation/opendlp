// ABOUTME: Unit tests for the failed-upload handling of file inputs that upload on change
// ABOUTME: Covers clearing the input, showing the template's text, clearing it on the next request, and ignoring other elements

import { beforeAll, beforeEach, describe, expect, it } from "vitest";

import { initUploadRetry } from "./upload-retry.js";

const ERROR_TEXT =
  "The file could not be uploaded. Choose it again to try again.";

function page() {
  document.body.innerHTML = `
    <form>
      <input type="file" id="targets-file" name="file"
             data-upload-status="targets-uploading">
      <div id="targets-uploading" role="status"
           data-upload-error="${ERROR_TEXT}">
        <p class="csv-upload-pending">Uploading targets…</p>
        <p class="csv-upload-error" data-upload-error-text></p>
      </div>
      <input type="text" id="other" value="kept">
    </form>`;
}

/** An input whose value reads back as a chosen file until it is cleared. */
function chooseFile(input) {
  let value = "C:\\fakepath\\targets.csv";
  Object.defineProperty(input, "value", {
    configurable: true,
    get: () => value,
    set: (next) => {
      value = next;
    },
  });
}

function fire(name, elt) {
  elt.dispatchEvent(
    new CustomEvent(name, { bubbles: true, detail: { elt: elt } }),
  );
}

function message() {
  return document.querySelector("[data-upload-error-text]").textContent;
}

describe("initUploadRetry", () => {
  // One shared document per test file, so register the listeners exactly once.
  beforeAll(() => {
    initUploadRetry();
  });

  let input;
  beforeEach(() => {
    page();
    input = document.getElementById("targets-file");
    chooseFile(input);
  });

  it.each(["htmx:responseError", "htmx:sendError", "htmx:timeout"])(
    "clears the chosen file and shows the error after %s",
    (name) => {
      fire("htmx:beforeRequest", input);
      fire(name, input);

      expect(input.value).toBe("");
      expect(message()).toBe(ERROR_TEXT);
    },
  );

  it("clears the error when the next upload starts", () => {
    fire("htmx:responseError", input);
    chooseFile(input);

    fire("htmx:beforeRequest", input);

    expect(message()).toBe("");
    expect(input.value).toBe("C:\\fakepath\\targets.csv");
  });

  it("leaves elements without a status region alone", () => {
    const other = document.getElementById("other");

    fire("htmx:responseError", other);

    expect(other.value).toBe("kept");
    expect(message()).toBe("");
  });

  it("does nothing when the named status region is missing", () => {
    document.getElementById("targets-uploading").remove();

    fire("htmx:sendError", input);

    expect(input.value).toBe("");
  });
});
