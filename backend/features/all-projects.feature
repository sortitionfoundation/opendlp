Feature: All projects
  As an admin
  I want Your projects to show only the projects I am a member of, and a table of every project
  So that my home page stays short as projects pile up, and I can still find and look after any project.

  Every project is in the Projects tab of Site Admin, which the account menu leads to;
  the home page has no button of its own for it.

  Scenario: An admin's home page lists only their own projects
    Given I am logged in as an admin user
    And there is an assembly called "Admin Own Panel" created by admin
    And there is an assembly called "Organiser Only Panel" created by the organiser
    When I visit the backoffice dashboard
    Then I should see "Admin Own Panel"
    And I should not see "Organiser Only Panel"
    And I should not see "All projects"

  Scenario: An admin finds a project in All projects and adds themselves to it
    Given I am logged in as an admin user
    And there is an assembly called "Lisbon Climate Panel" created by the organiser
    When I open All projects from the account menu
    Then the All projects table lists "Lisbon Climate Panel" without the member tag
    When I choose "Add me as Project Manager" in the row menu of "Lisbon Climate Panel"
    Then I should see "You are now a Project Manager of Lisbon Climate Panel"
    And the All projects table lists "Lisbon Climate Panel" with the member tag

  Scenario: An admin archives a project from All projects
    Given I am logged in as an admin user
    And there is an assembly called "Porto Housing Jury" created by admin
    When I open All projects from the account menu
    And I choose "Archive project" in the row menu of "Porto Housing Jury"
    And I confirm archiving the project
    Then I should see "Project archived"
    And the All projects table does not list "Porto Housing Jury"
    When I filter All projects to archived projects
    Then the All projects table lists "Porto Housing Jury" with the member tag

  Scenario: An admin filters All projects to one team member's projects
    Given I am logged in as an admin user
    And there is an assembly called "Braga Transport Panel" created by the organiser
    And there is an assembly called "Faro Energy Jury" created by admin
    When I open All projects from the account menu
    And I filter All projects to the team member "organiser@opendlp.example"
    Then the All projects table lists "Braga Transport Panel" without the member tag
    And the All projects table does not list "Faro Energy Jury"
    And the team member filter shows "organiser@opendlp.example"
    And the page address does not contain "organiser@opendlp.example"
    When I clear the team member filter
    Then the All projects table lists "Faro Energy Jury" with the member tag
    And the All projects table lists "Braga Transport Panel" without the member tag

  Scenario: An admin finds a project by its registration page address
    Given I am logged in as an admin user
    And there is an assembly called "Coimbra Water Panel" created by the organiser
    And "Coimbra Water Panel" has a registration page at "rios-limpos-2027"
    And there is an assembly called "Evora Food Jury" created by admin
    When I open All projects from the account menu
    And I search All projects for the address of the registration page "rios-limpos-2027"
    Then the All projects table lists "Coimbra Water Panel" without the member tag
    And the All projects table does not list "Evora Food Jury"

  Scenario: An admin sorts All projects by title from the column header
    Given I am logged in as an admin user
    And there is an assembly called "Zagreb Mobility Panel" created by admin
    And there is an assembly called "Aveiro Coast Jury" created by admin
    When I open All projects from the account menu
    And I sort All projects by the "Title" column
    Then the "Title" column header says the table is sorted ascending
    And "Aveiro Coast Jury" comes before "Zagreb Mobility Panel" in the All projects table

  Scenario: An organiser cannot open All projects
    Given I am logged in as an organiser
    When I visit the backoffice dashboard
    Then I should not see "All projects"
