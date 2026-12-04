Feature: All projects
  As an admin
  I want Your projects to show only the projects I am a member of, and a table of every project
  So that my home page stays short as projects pile up, and I can still find and look after any project.

  Scenario: An admin's home page lists only their own projects
    Given I am logged in as an admin user
    And there is an assembly called "Admin Own Panel" created by admin
    And there is an assembly called "Organiser Only Panel" created by the organiser
    When I visit the backoffice dashboard
    Then I should see "Admin Own Panel"
    And I should not see "Organiser Only Panel"
    And I should see the "All projects" button

  Scenario: An admin finds a project in All projects and adds themselves to it
    Given I am logged in as an admin user
    And there is an assembly called "Lisbon Climate Panel" created by the organiser
    When I open All projects from the dashboard
    Then the All projects table lists "Lisbon Climate Panel" without the member tag
    When I choose "Add me as Project Manager" in the row menu of "Lisbon Climate Panel"
    Then I should see "You are now a Project Manager of Lisbon Climate Panel"
    And the All projects table lists "Lisbon Climate Panel" with the member tag

  Scenario: An admin archives a project from All projects
    Given I am logged in as an admin user
    And there is an assembly called "Porto Housing Jury" created by admin
    When I open All projects from the dashboard
    And I choose "Archive project" in the row menu of "Porto Housing Jury"
    And I confirm archiving the project
    Then I should see "Project archived"
    And the All projects table does not list "Porto Housing Jury"
    When I filter All projects to archived projects
    Then the All projects table lists "Porto Housing Jury" with the member tag

  Scenario: An organiser cannot open All projects
    Given I am logged in as an organiser
    When I visit the backoffice dashboard
    Then I should not see "All projects"
