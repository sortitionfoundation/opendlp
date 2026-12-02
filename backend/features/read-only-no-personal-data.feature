Feature: Read Only (no personal data)
  As someone trusted with a project who has no need for names and contact details
  I want to see the project and how many respondents it has
  So that I can follow its progress without seeing anyone's record.

  Scenario: Someone without personal data sees counts but no respondent
    Given there is a project called "Observed Project" with targets and respondents
    And I am signed in as Read Only (no personal data) on "Observed Project"
    When I open the project details for "Observed Project"
    Then I see the "Targets" tab
    And I do not see the "Respondents" tab
    When I open the targets for "Observed Project"
    Then I see how many respondents hold the "Female" target
    When I open the dashboard for "Observed Project" as charts
    Then I see a pie chart
    When I open the dashboard for "Observed Project" as a table
    Then I see the results table
    And I am not offered the dashboard export
    When I go to the respondents list for "Observed Project" by its address
    Then I am refused
