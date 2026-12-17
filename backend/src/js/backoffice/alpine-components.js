// ABOUTME: Entry point registering the Alpine components, magics and directives for the backoffice
// ABOUTME: Registration and wiring only - the behaviour lives under components/ and init/

import { ageBracketSetup } from "../components/age-bracket-setup.js";
import { autocomplete } from "../components/autocomplete.js";
import { autoDismissAlert } from "../components/auto-dismiss-alert.js";
import { autoGrowTextarea } from "../components/auto-grow-textarea.js";
import { bulkTargetsCategory } from "../components/bulk-targets-category.js";
import { bulkTargetsValueRow } from "../components/bulk-targets-value-row.js";
import { charCount } from "../components/char-count.js";
import { clearableInput } from "../components/clearable-input.js";
import { confirmDialog } from "../components/confirm-dialog.js";
import { dialogLeaveGuard } from "../components/dialog-leave-guard.js";
import { infoToggletip } from "../components/info-toggletip.js";
import { inlineEdit } from "../components/inline-edit.js";
import { modal } from "../components/modal.js";
import { projectRow } from "../components/project-row.js";
import { registrationMethod } from "../components/registration-method.js";
import { registrationPageRow } from "../components/registration-page-row.js";
import { replacementSuggestions } from "../components/replacement-suggestions.js";
import { richEditorLinkHost } from "../components/rich-editor-link-host.js";
import { menuButton } from "../components/menu-button.js";
import {
  buttonLoadingDemo,
  progressModalDemo,
} from "../components/showcase-demos.js";
import { showcaseNav } from "../components/showcase-nav.js";
import { statusEdit } from "../components/status-edit.js";
import { statusTransition } from "../components/status-transition.js";
import { sortableRows } from "../components/sortable-rows.js";
import { stickyBelowHeader } from "../components/sticky-below-header.js";
import { suggestionRow } from "../components/suggestion-row.js";
import { tabsKeyboard } from "../components/tabs-keyboard.js";
import { targetsPage } from "../components/targets-page.js";
import { urlSelect } from "../components/url-select.js";
import { submitOnChange } from "../components/submit-on-change.js";
import { registerFocusMagic } from "../init/focus-magic.js";
import { initFocusRestore } from "../init/focus-restore.js";
import { registerFormConfirm } from "../init/form-confirm.js";
import { initUploadRetry } from "../init/upload-retry.js";

initFocusRestore();
initUploadRetry();

document.addEventListener("alpine:init", function () {
  registerFocusMagic();
  registerFormConfirm();

  Alpine.data("ageBracketSetup", ageBracketSetup);
  Alpine.data("autocomplete", autocomplete);
  Alpine.data("autoDismissAlert", autoDismissAlert);
  Alpine.data("autoGrowTextarea", autoGrowTextarea);
  Alpine.data("bulkTargetsCategory", bulkTargetsCategory);
  Alpine.data("bulkTargetsValueRow", bulkTargetsValueRow);
  Alpine.data("buttonLoadingDemo", buttonLoadingDemo);
  Alpine.data("confirmDialog", confirmDialog);
  Alpine.data("dialogLeaveGuard", dialogLeaveGuard);
  Alpine.data("infoToggletip", infoToggletip);
  Alpine.data("inlineEdit", inlineEdit);
  Alpine.data("modal", modal);
  Alpine.data("progressModalDemo", progressModalDemo);
  Alpine.data("projectRow", projectRow);
  Alpine.data("charCount", charCount);
  Alpine.data("clearableInput", clearableInput);
  Alpine.data("registrationMethod", registrationMethod);
  Alpine.data("registrationPageRow", registrationPageRow);
  Alpine.data("submitOnChange", submitOnChange);
  Alpine.data("replacementSuggestions", replacementSuggestions);
  Alpine.data("richEditorLinkHost", richEditorLinkHost);
  Alpine.data("menuButton", menuButton);
  Alpine.data("showcaseNav", showcaseNav);
  Alpine.data("sortableRows", sortableRows);
  Alpine.data("statusEdit", statusEdit);
  Alpine.data("statusTransition", statusTransition);
  Alpine.data("stickyBelowHeader", stickyBelowHeader);
  Alpine.data("suggestionRow", suggestionRow);
  Alpine.data("tabsKeyboard", tabsKeyboard);
  Alpine.data("targetsPage", targetsPage);
  Alpine.data("urlSelect", urlSelect);
});
