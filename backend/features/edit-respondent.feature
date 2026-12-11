Feature: Edit a respondent
  As an assembly organiser
  I want to correct a respondent's details
  So that the selection uses the right answers.

  Scenario: A yes/no answer from the registration form is shown when editing
    Given there is an assembly with a respondent who answered yes to "Attending"
    And I am signed in as an admin user
    When I open the edit page for that respondent
    Then "Yes" is selected for "Attending"
    When I enter the change note "Checked by phone"
    And I save the changes
    Then I see "Respondent updated"

  Scenario: A failed save says why, and links to the field
    Given there is an assembly with a respondent who has not answered "Attending"
    And I am signed in as an admin user
    When I open the edit page for that respondent
    And I enter the change note "Checked by phone"
    And I save the changes
    Then I see that there is a problem with "Attending"
    When I follow the link to the problem with "Attending"
    Then the first option for "Attending" has keyboard focus

  Scenario: A confirmation caller is offered editing, but not deleting or exporting
    Given there is an assembly with a respondent who answered yes to "Attending"
    And I am signed in as a confirmation caller on that assembly
    When I open the page for that respondent
    Then I am offered "Edit"
    And I am not offered "Delete personal data"
    When I open the respondents list of that assembly
    Then I am not offered "Export"

  Scenario: An archived project still lets a respondent's details be corrected or deleted
    Given there is an assembly with a respondent who answered yes to "Attending"
    And I am signed in as a project manager on that assembly
    And that assembly is archived
    When I open the page for that respondent
    Then I am offered "Delete personal data"
    And I am offered "Edit"
    When I correct that respondent with the change note "They asked us to correct it"
    Then I am told "Respondent updated"
    When I open the selection tab of that assembly
    Then I am not offered "Selection settings"
