Feature: Backoffice registration HTML editor
  As an assembly organiser
  I want the registration form HTML field to have syntax highlighting and auto-indent
  So that hand-writing registration HTML is easier and less error-prone

  Scenario: The registration form HTML field is enhanced into a code editor
    Given I am logged in as an admin user
    And there is an assembly called "Editor Assembly" with a registration page
    When I visit the registration form editor for "Editor Assembly"
    Then the HTML content field should be a mounted code editor

  Scenario: Editing the HTML in the code editor and saving persists the content
    Given I am logged in as an admin user
    And there is an assembly called "Roundtrip Assembly" with a registration page
    When I visit the registration form editor for "Roundtrip Assembly"
    And I type "ROUNDTRIP-MARKER-4931" into the HTML content code editor
    And I save the registration form
    Then the saved registration HTML should contain "ROUNDTRIP-MARKER-4931"

  Scenario: Editing the intro in the code editor and saving persists the content
    Given I am logged in as an admin user
    And there is an assembly called "Intro Assembly" with a registration page
    When I visit the registration intro editor for "Intro Assembly"
    And I type "INTRO-MARKER-7718" into the intro content code editor
    And I save the registration form
    Then the saved registration intro should contain "INTRO-MARKER-7718"

  Scenario: The form skeleton preview is shown in a read-only code editor
    Given I am logged in as an admin user
    And there is an assembly called "Skeleton Assembly" with a registration page
    When I visit the registration form editor for "Skeleton Assembly"
    And I open the form skeleton preview
    Then the form skeleton should be shown in a read-only code editor

  Scenario: The skeleton preview dims the registration editor behind it
    Given I am logged in as an admin user
    And there is an assembly called "Skeleton Dim Assembly" with a registration page
    When I visit the registration form editor for "Skeleton Dim Assembly"
    And I open the form skeleton preview
    Then the registration editor behind the dialog should be dimmed

  Scenario: The form skeleton can be toggled between plain and accessible HTML
    Given I am logged in as an admin user
    And there is an assembly called "Skeleton Toggle Assembly" with a registration page
    When I visit the registration form editor for "Skeleton Toggle Assembly"
    And I open the form skeleton preview
    Then the form skeleton should show GOV.UK styled markup
    When I switch the form skeleton to the plain view
    Then the form skeleton should show plain markup
    When I switch the form skeleton to the accessible view
    Then the form skeleton should show GOV.UK styled markup

  Scenario: The skeleton fills an empty form without asking
    Given I am logged in as an admin user
    And there is an assembly called "Skeleton Use Assembly" with a registration page whose form is empty
    When I visit the registration form editor for "Skeleton Use Assembly"
    And I open the form skeleton preview
    And I use the skeleton as the form
    Then the form skeleton dialog should be closed
    And the HTML content editor should contain "govuk-button"
    When I save the registration form
    Then the saved registration HTML should contain "govuk-button"

  Scenario: The skeleton asks before replacing a form that has HTML
    Given I am logged in as an admin user
    And there is an assembly called "Skeleton Replace Assembly" with a registration page
    When I visit the registration form editor for "Skeleton Replace Assembly"
    And I type "MINE-4411" into the HTML content code editor
    And I open the form skeleton preview
    And I use the skeleton as the form
    Then I should be asked before the form is replaced
    When I keep the form as it is
    Then the form skeleton should show GOV.UK styled markup
    And the HTML content editor should contain "MINE-4411"
    When I use the skeleton as the form
    And I confirm replacing the form
    Then the form skeleton dialog should be closed
    And the HTML content editor should contain "govuk-button"
    And the HTML content editor should not contain "MINE-4411"

  Scenario: The wizard footer is pinned to the bottom of the editor on every step
    Given I am logged in as an admin user
    And there is an assembly called "Pinned Footer Assembly" with a registration page
    When I visit the name and URLs step for "Pinned Footer Assembly"
    Then the wizard footer should be the editor's bottom edge
    When I visit the registration form editor for "Pinned Footer Assembly"
    Then the wizard footer should be the editor's bottom edge

  Scenario: Edit mode carries on from step to step
    Given I am logged in as an admin user
    And there is an assembly called "Carry On Assembly" with a registration page
    When I visit the registration form editor for "Carry On Assembly"
    Then the stepper should stay usable while editing
    And the step being edited should not show the unsaved changes marker
    When I go to the "Thank-you page" step
    Then I should be on the "thank-you" step in edit mode

  Scenario: Save and Next saves the step and opens the next one for editing
    Given I am logged in as an admin user
    And there is an assembly called "Save Next Assembly" with a registration page
    When I visit the registration form editor for "Save Next Assembly"
    And I type "SAVE-NEXT-6120" into the HTML content code editor
    And I save and go on to the next step
    Then I should be on the "thank-you" step in edit mode
    And the form HTML of "Save Next Assembly" should contain "SAVE-NEXT-6120"

  Scenario: Closing the editor without changes returns straight to the pages list
    Given I am logged in as an admin user
    And there is an assembly called "Clean Close Assembly" with a registration page
    When I visit the registration form editor for "Clean Close Assembly"
    And I close the registration editor
    Then I should see the registration page list

  Scenario: The preview step embeds a read-only preview of the registration form
    Given I am logged in as an admin user
    And there is an assembly called "Form Preview Assembly" with a saved registration form
    When I visit the registration preview step for "Form Preview Assembly"
    Then I should see the embedded registration form preview
    And submitting the embedded preview form does not leave the page

  Scenario: Unpublishing a published registration returns it to test mode
    Given I am logged in as an admin user
    And there is an assembly called "Unpublish Assembly" with a published registration form
    When I visit the registration preview step for "Unpublish Assembly"
    And I click the Unpublish button
    Then the registration should be shown as in test mode

  Scenario: Closing a published registration asks for confirmation
    Given I am logged in as an admin user
    And there is an assembly called "Close Guard Assembly" with a published registration form
    When I visit the registration preview step for "Close Guard Assembly"
    And I click the Close registration button
    Then I should see the close registration confirmation
    When I choose to keep the registration open
    Then the close registration confirmation should be closed
    When I click the Close registration button
    And I confirm closing the registration
    Then the registration should be shown as closed

  Scenario: Re-opening a closed registration publishes it again
    Given I am logged in as an admin user
    And there is an assembly called "Reopen Assembly" with a closed registration form
    When I visit the registration preview step for "Reopen Assembly"
    And I click the Re-open registration button
    Then the registration should be shown as published

  # Scroll preservation: forms/links append ?scroll=<y> on navigation
  # (x-preserve-scroll-on-submit / x-scroll-preserve-links) and the page restores
  # it on load. This exercises the restore leg deterministically. It replaces an
  # older "enter edit mode preserves scroll" scenario, whose premise the 680
  # redesign invalidated (the Edit control is now top-anchored under the sticky
  # header, so scrolling down then clicking it legitimately returns to the top).
  Scenario: A saved scroll position is restored on load
    Given I am logged in as an admin user
    And there is an assembly called "Scroll Restore Assembly" with a registration page
    When I open the read-only registration form view for "Scroll Restore Assembly" with a saved scroll of 400
    Then the page should be scrolled down

  Scenario: Leaving a step with unsaved changes asks for confirmation
    Given I am logged in as an admin user
    And there is an assembly called "Guard Assembly" with a registration page
    When I visit the registration form editor for "Guard Assembly"
    And I type "UNSAVED-MARKER-7719" into the HTML content code editor
    Then the step being edited should show the unsaved changes marker
    When I go to the "Thank-you page" step
    Then I should see the discard changes confirmation
    When I choose to keep editing
    Then the discard changes confirmation should be closed
    And the HTML content editor should contain "UNSAVED-MARKER-7719"
    When I go to the "Thank-you page" step
    And I choose to discard my changes
    Then I should be on the "thank-you" step in edit mode
    And the form HTML of "Guard Assembly" should not contain "UNSAVED-MARKER-7719"

  Scenario: Closing the editor with unsaved changes asks for confirmation
    Given I am logged in as an admin user
    And there is an assembly called "Close Guard Edits Assembly" with a registration page
    When I visit the registration form editor for "Close Guard Edits Assembly"
    And I type "UNSAVED-MARKER-8820" into the HTML content code editor
    And I close the registration editor
    Then I should see the discard changes confirmation
    When I choose to discard my changes
    Then I should see the registration page list
    And the form HTML of "Close Guard Edits Assembly" should not contain "UNSAVED-MARKER-8820"

  Scenario: The registration tab lists the assembly's pages and opens a page's editor
    Given I am logged in as an admin user
    And there is an assembly called "List View Assembly" with a registration page
    When I visit the registration tab for "List View Assembly"
    Then I should see the registration page list
    When I open the first registration page from the list
    Then I should be on the read-only name and URLs view

  Scenario: A second registration page has to be allowed before it can be created
    Given I am logged in as an admin user
    And there is an assembly called "One Page Assembly" with a registration page
    When I visit the registration tab for "One Page Assembly"
    Then I should not be offered another registration page
    When I allow more than one registration page
    And I create another registration page
    Then the assembly "One Page Assembly" should have 2 registration pages

  Scenario: Allowing more than one registration page changes the list without reloading it
    Given I am logged in as an admin user
    And there is an assembly called "In Place Switch Assembly" with a registration page
    When I visit the registration tab for "In Place Switch Assembly"
    And I turn on the switch to allow more than one registration page from the keyboard
    Then I should be offered another registration page
    And the registration tab should not have reloaded
    And the switch to allow more than one registration page should still have focus

  Scenario: A registration page's Edit button opens its editor
    Given I am logged in as an admin user
    And there is an assembly called "List Edit Button Assembly" with a registration page
    When I visit the registration tab for "List Edit Button Assembly"
    And I choose to edit the first registration page from the list
    Then I should be on the read-only name and URLs view

  Scenario: Renaming a page and changing its URL on the first step
    Given I am logged in as an admin user
    And there is an assembly called "Rename Step Assembly" with a registration page
    When I visit the name and URLs step for "Rename Step Assembly"
    And I click Edit on the name and URLs step
    And I rename the registration page to "Renamed page" with the URL "renamed-step-page"
    And I save the name and URLs and close the editor
    Then I should see the registration page list
    When I open the registration page "Renamed page" from the list
    Then I should be on the read-only name and URLs view
    And the registration editor title should be "Renamed page"
    And the editor address should use the slug "renamed-step-page"

  Scenario: Deleting a registration page from the list asks for confirmation first
    Given I am logged in as an admin user
    And there is an assembly called "Delete Page Assembly" with a registration page
    When I visit the registration tab for "Delete Page Assembly"
    And I choose to delete the first registration page
    Then I should see the delete registration page confirmation
    When I choose to keep the registration page
    Then the delete registration page confirmation should be closed
    And the assembly "Delete Page Assembly" should still have a registration page
    When I choose to delete the first registration page
    And I confirm deleting the registration page
    Then the assembly "Delete Page Assembly" should have no registration pages

  Scenario: A new registration page's form follows the questions until it is edited by hand
    Given I am logged in as an admin user
    And there is an assembly called "Generated Form Assembly" with a registration page that generates its form
    When I visit the registration form step for "Generated Form Assembly"
    Then generating the form from the questions should be on
    And the form HTML should not be shown
    When the question "Favourite colour" is added to "Generated Form Assembly"
    And I visit the registration preview step for "Generated Form Assembly"
    Then the embedded registration form preview should ask "Favourite colour"
    When I visit the registration form step for "Generated Form Assembly"
    And I turn generating the form from the questions off
    Then generating the form from the questions should be off
    When I visit the registration form editor for "Generated Form Assembly"
    And I type "MINE-5512" into the HTML content code editor
    And I save the registration form
    And I turn generating the form from the questions on
    Then I should be asked before my edits to the form are discarded
    When I keep the form HTML as it is
    Then generating the form from the questions should be off
    And the saved registration HTML should contain "MINE-5512"
    When I turn generating the form from the questions on
    And I discard my edits and regenerate the form
    Then generating the form from the questions should be on
    And the form of "Generated Form Assembly" should ask "Favourite colour" and not contain "MINE-5512"
