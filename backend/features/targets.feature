Feature: Target percentages, notes and ordering
  As an assembly organiser
  I want to set targets as percentages, record why I changed them, and order the categories
  So that the quotas match my source data and anyone reading them can see where they came from.

  Scenario: Percentages drive min and max
    Given there is an assembly with targets called "Percentage Demo"
    And I am signed in as an admin user
    When I open the targets page for "Percentage Demo"
    Then I should see the percentage total "100.0%"
    And the "Male" target should show min "10" and max "11"
    And the "Male" target should be marked as auto calculated
    And I should see "Panel size: 20"

  Scenario: A hand-set target is marked, with its reason visible, and can be linked back
    Given there is an assembly with targets called "Relink Demo"
    And I am signed in as an admin user
    And the "Male" target was set by hand with the note "boosted by 2 for the callback rate"
    When I open the targets page for "Relink Demo"
    Then the "Male" target should be marked as manually modified
    And I should see "boosted by 2 for the callback rate"
    And the "Male" target should show min "12" and max "13"
    When I choose to edit all targets
    And I link the "Male" target back to its percentage
    And I save all targets
    Then the "Male" target should be marked as auto calculated
    And the "Male" target should show min "10" and max "11"

  Scenario: Min and max follow the percentage as it is typed, until they are set by hand
    Given there is an assembly with targets called "Live Percentage Demo"
    And I am signed in as an admin user
    When I open the targets page for "Live Percentage Demo"
    And I choose to edit all targets
    Then the "Male" edit row should be marked as auto calculated
    When I set the "Male" percentage to "30"
    Then the "Male" edit row should show min "6" and max "7"
    When I set the "Male" min to "5" and max to "7"
    Then the "Male" edit row should be marked as manually modified
    When I set the "Male" percentage to "40"
    Then the "Male" edit row should show min "5" and max "7"
    When I link the "Male" target back to its percentage
    Then the "Male" edit row should show min "8" and max "9"
    And the "Male" edit row should be marked as auto calculated
    When I save all targets
    Then the "Male" target should be marked as auto calculated
    And the "Male" target should show min "8" and max "9"

  Scenario: The targets heading and its buttons stay in view as the page scrolls
    Given there is an assembly with two target categories called "Sticky Heading Demo"
    And I am signed in as an admin user
    When I open the targets page for "Sticky Heading Demo" in a short window
    And I scroll to the bottom of the page
    Then the "Edit targets" button should be in view
    And the "Add target" button should be in view

  Scenario: Editing every target at once
    Given there is an assembly with targets called "Edit All Demo"
    And I am signed in as an admin user
    When I open the targets page for "Edit All Demo"
    And I choose to edit all targets
    Then I should see the bulk edit form
    When I save all targets
    Then I should see "Targets saved"

  Scenario: The back button leaves the edit form for the read-only view
    Given there is an assembly with targets called "Back Button Demo"
    And I am signed in as an admin user
    When I open the targets page for "Back Button Demo"
    And I choose to edit all targets
    Then I should be in the targets edit form
    When I go back in the browser
    Then I should still be on the targets page
    And I should not see the bulk edit form

  Scenario: Reloading the edit form keeps it open
    Given there is an assembly with targets called "Reload Edit Demo"
    And I am signed in as an admin user
    When I open the targets page for "Reload Edit Demo"
    And I choose to edit all targets
    And I reload the page
    Then I should see the bulk edit form

  Scenario: Opening the edit form keeps the scroll position
    Given there is an assembly with two target categories called "Edit Scroll Demo"
    And I am signed in as an admin user
    When I open the targets page for "Edit Scroll Demo" in a short window
    And I scroll to the bottom of the page
    And I choose to edit all targets
    Then I should see the bulk edit form
    And the page should not be scrolled to the top

  Scenario: A rejected save comes back as the form, with the error on its field
    Given there is an assembly with targets called "Bad Numbers Demo"
    And I am signed in as an admin user
    When I open the targets page for "Bad Numbers Demo"
    And I choose to edit all targets
    And I set the "Male" min to "9" and max to "2"
    And I save all targets
    Then I should see the bulk edit form
    And the "Male" edit row should show min "9" and max "2"
    And the "Male" edit row should show the error "Max must be greater than or equal to min"

  Scenario: Saving the targets runs the detailed check
    Given there is an assembly with targets called "Check On Save Demo"
    And I am signed in as an admin user
    When I open the targets page for "Check On Save Demo"
    Then I should not see the "Check targets in detail" button
    When I choose to edit all targets
    And I save all targets
    Then I should see "Targets saved"
    And I should see "There are no respondents in the pool yet"

  Scenario: The view page offers no way to change a target on the spot
    Given there is an assembly with targets called "Read Only Demo"
    And I am signed in as an admin user
    When I open the targets page for "Read Only Demo"
    Then I should see the "Edit targets" button
    And I should see the "Add target" button
    And I should not see the "Delete value" button
    And I should not see the "Add value" button

  Scenario: Adding a value while editing every target at once
    Given there is an assembly with targets called "Add Value Demo"
    And I am signed in as an admin user
    When I open the targets page for "Add Value Demo"
    And I choose to edit all targets
    And I add a target value called "Non-binary" with percentage "10"
    And I save all targets
    Then I should see "Targets saved"
    And the "Non-binary" target should show min "2" and max "3"

  Scenario: A value's comment shows every line while it is written, and one line after
    Given there is an assembly with targets called "Comment Box Demo"
    And I am signed in as an admin user
    When I open the targets page for "Comment Box Demo"
    And I choose to edit all targets
    And I write a three line comment on the "Male" target value
    Then the "Male" comment box should show every line
    When I move on from the "Male" comment box
    Then the "Male" comment box should be one line high
    When I save all targets
    Then I should see "Targets saved"
    And the "Male" comment should read as three lines

  Scenario: Deleting a value while editing every target at once
    Given there is an assembly with targets called "Delete Value Demo"
    And I am signed in as an admin user
    When I open the targets page for "Delete Value Demo"
    And I choose to edit all targets
    And I delete the "Female" target value
    And I save all targets
    Then I should see "Targets saved"
    And there should be no "Female" target value

  Scenario: A deletion can be taken back before saving
    Given there is an assembly with targets called "Undo Delete Demo"
    And I am signed in as an admin user
    When I open the targets page for "Undo Delete Demo"
    And I choose to edit all targets
    And I delete the "Female" target value
    And I take back the deletion of the "Female" target value
    And I save all targets
    Then I should see "Targets saved"
    And the "Female" target should show min "10" and max "11"

  Scenario: Deleting a whole target category
    Given there is an assembly with two target categories called "Delete Category Demo"
    And I am signed in as an admin user
    When I open the targets page for "Delete Category Demo"
    And I choose to edit all targets
    And I delete the "Age" category
    And I save all targets
    Then I should see "Targets saved"
    And there should be no "Age" category

  Scenario: The totals row keeps up as the percentages are typed
    Given there is an assembly with targets called "Totals Demo"
    And I am signed in as an admin user
    When I open the targets page for "Totals Demo"
    And I choose to edit all targets
    Then the bulk edit total should show "100%"
    When I set the "Male" percentage to "30"
    Then the bulk edit total should show "80%"

  Scenario: Adding a target while editing every target at once
    Given there is an assembly with targets called "Add Target Demo"
    And I am signed in as an admin user
    When I open the targets page for "Add Target Demo"
    And I choose to edit all targets
    And I add a target called "Age"
    And I add a target value called "16-29" with percentage "100"
    And I save all targets
    Then I should see "Targets saved"
    And the "Age" category should appear after the "Gender" category
    And the "16-29" target should show min "20" and max "20"

  Scenario: Adding a target from the read-only page
    Given there is an assembly with targets called "Add From View Demo"
    And I am signed in as an admin user
    When I open the targets page for "Add From View Demo"
    And I add a target called "Age"
    Then the "Age" category should be on screen with one blank value
    And I should see the "Save" button
    And I should be in the targets edit form

  Scenario: Leaving the page with unsaved target edits asks first
    Given there is an assembly with targets called "Leave Guard Demo"
    And I am signed in as an admin user
    When I open the targets page for "Leave Guard Demo"
    And I choose to edit all targets
    And I set the "Male" percentage to "30"
    And I try to leave for the assembly details
    Then I should see "Discard changes?"
    When I choose to keep editing
    Then I should be in the targets edit form
    And the "Male" edit row should show min "6" and max "7"

  Scenario: Discarding unsaved target edits leaves the page
    Given there is an assembly with targets called "Discard Demo"
    And I am signed in as an admin user
    When I open the targets page for "Discard Demo"
    And I choose to edit all targets
    And I set the "Male" percentage to "30"
    And I try to leave for the assembly details
    And I choose to discard the changes
    Then I should be on the assembly details page

  Scenario: Discarding from the save bar really throws the edits away
    Given there is an assembly with targets called "Save Bar Discard Demo"
    And I am signed in as an admin user
    When I open the targets page for "Save Bar Discard Demo"
    And I choose to edit all targets
    And I set the "Male" percentage to "30"
    And I discard the edits from the save bar
    And I choose to discard the changes
    Then I should still be on the targets page
    When I choose to edit all targets
    Then the "Male" edit row should show min "10" and max "11"

  Scenario: A page with no edits lets you leave without asking
    Given there is an assembly with targets called "No Guard Demo"
    And I am signed in as an admin user
    When I open the targets page for "No Guard Demo"
    And I choose to edit all targets
    And I try to leave for the assembly details
    Then I should be on the assembly details page

  Scenario: A target added by mistake can be taken straight back out
    Given there is an assembly with targets called "Undo Add Target Demo"
    And I am signed in as an admin user
    When I open the targets page for "Undo Add Target Demo"
    And I choose to edit all targets
    And I add a target called "Age"
    And I delete the "Age" category
    And I save all targets
    Then I should see "Targets saved"
    And there should be no "Age" category

  Scenario: The respondent values with no target are summarised, and go once added
    Given there is an assembly with targets called "Missing Values Demo"
    And the respondent data holds nine ages, one of them targeted
    And I am signed in as an admin user
    When I open the targets page for "Missing Values Demo"
    Then I should see "and 3 others"
    When I choose to edit all targets
    Then I should see "and 3 others"
    When I add the values found in the respondent data
    Then I should not see "and 3 others"

  Scenario: Reordering the target categories
    Given there is an assembly with two target categories called "Reorder Demo"
    And I am signed in as an admin user
    When I open the targets page for "Reorder Demo"
    Then the "Gender" category should appear before the "Age" category
    When I choose to edit all targets
    And I move the "Gender" category down
    And I save all targets
    Then the "Age" category should appear before the "Gender" category

  Scenario: Accepting a suggestion in the editor fills its row in, ready to save
    Given there is an assembly whose targets cannot all be met called "Accept Suggestion Demo"
    And I am signed in as an admin user
    When I adjust the targets for "Accept Suggestion Demo" after a failed test selection
    Then I should see the bulk edit form
    And I should see the "Save and re-run test selection" button
    When I accept the suggestion "Suggested minimum: 5 (currently 6)"
    Then the "Young" edit row should show min "5" and max "7"
    And the "Young" edit row comment should be "From the census; Accepted algorithm suggestion — minimum 6 → 5"
    And the focus should be on "Undo" for "Suggested minimum: 5 (currently 6)"
    When I save all targets
    Then I should see "Targets saved"
    And the "Young" target should show min "5" and max "7"

  Scenario: Undo puts back what accepting a suggestion changed
    Given there is an assembly whose targets cannot all be met called "Undo Suggestion Demo"
    And I am signed in as an admin user
    When I adjust the targets for "Undo Suggestion Demo" after a failed test selection
    And I accept the suggestion "Suggested minimum: 5 (currently 6)"
    And I undo the accepted suggestion
    Then the "Young" edit row should show min "6" and max "7"
    And the "Young" edit row comment should be "From the census"
    And the focus should be on "Accept" for "Suggested minimum: 5 (currently 6)"

  Scenario: Accepting every suggestion in the editor makes the targets feasible
    Given there is an assembly whose targets cannot all be met called "Accept All Demo"
    And I am signed in as an admin user
    When I adjust the targets for "Accept All Demo" after a failed test selection
    And I accept all the suggestions
    Then the "Young" edit row should show min "5" and max "7"
    And the "Old" edit row should show min "3" and max "5"
    And I should see "All suggestions accepted. Save to keep the changes."
    And I should not see the "Accept all suggestions" button
    When I save all targets
    Then I should see "Targets saved"
    And I should see "All checks passed"

  Scenario: Undoing one of the accepted suggestions offers to accept all again
    Given there is an assembly whose targets cannot all be met called "Accept All Undo Demo"
    And I am signed in as an admin user
    When I adjust the targets for "Accept All Undo Demo" after a failed test selection
    And I accept all the suggestions
    And I undo the suggestion "Suggested minimum: 5 (currently 6)"
    Then I should not see "All suggestions accepted. Save to keep the changes."
    And I should see the "Accept all suggestions" button

  Scenario: Exporting the targets as a CSV in the format a targets upload reads
    Given there is an assembly with targets called "Export Demo"
    And I am signed in as an admin user
    When I open the targets page for "Export Demo"
    And I open the targets export
    Then keyboard focus should be inside the targets export
    And a targets CSV download starts when I run the export
    And the downloaded targets CSV has a row for each of "Male" and "Female" under "Gender"
    And the targets export should be closed
    And keyboard focus should be on the targets Export button

  Scenario: Cancelling the targets export puts focus back on its button
    Given there is an assembly with targets called "Export Cancel Demo"
    And I am signed in as an admin user
    When I open the targets page for "Export Cancel Demo"
    And I open the targets export
    And I cancel the targets export
    Then keyboard focus should be on the targets Export button

  Scenario: A column's note can be read without a mouse
    Given there is an assembly with targets called "Info Note Demo"
    And the respondent data holds nine ages, one of them targeted
    And I am signed in as an admin user
    When I open the targets page for "Info Note Demo"
    And I tab to "More about Respondents" and press Enter
    Then the note "Counts people in the pool" should be showing
    When I press Escape
    Then the note "Counts people in the pool" should not be showing
    And the focus should be back on "More about Respondents"

  Scenario: The targets page fits on a phone
    Given there is an assembly with targets called "Phone Demo"
    And I am signed in as an admin user
    When I open the targets page for "Phone Demo" on a phone
    Then the "Edit targets" button should be wholly in view
    And the targets heading should scroll with the page
    And the "Max" column can be scrolled into view

  Scenario: The targets edit form fits on a phone
    Given there is an assembly with targets called "Phone Edit Demo"
    And I am signed in as an admin user
    When I open the targets page for "Phone Edit Demo" on a phone
    And I choose to edit all targets
    Then the "Add target" button should be wholly in view
    And the "Save" button should be wholly in view
    And the "Max" column can be scrolled into view
