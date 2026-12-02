# Permissions Ideas

I'm thinking we change from roles where we check the role of the user, or have specific `can_manage_assembly()` calls, to having a list of fine-grained permissions. So for the project level, the permissions could be strings/enums like:

- read-respondents
- update-respondents
- update-respondents
- create-registration-page
- ...

Then the `can_manage_assembly()` used for creating a registration page becomes `has_project_permission(user, assembly_id, ProjectPermission.CREATE_REGISTRATION_PAGE)`

Then the "confirmation caller" project role has a list of project permissions associated with it. The `has_project_permission()` check looks up the role the user has for that project and checks if that role lists the permission being asked about.

And similarly for global roles and global permissions.

And at some point we want to add organisations - a group of users who could share permissions. You could assign an organisation to a project, giving access to everyone in that organisation.

Initially we'd have a set of roles, and the list of permissions, hardcoded in the code. Later, if we need the flexibility we could define roles and their permissions in the database, or even directly assign permissions to users or organisations in the database. That is out of scope for now (unless there is an obvious flask package that just does it for us) but building so that could be swapped in later would be nice.

## Requirements

General

- Some users are admins and can do anything \- this is SF staff
- Some users can only access assemblies they are given access to.
- Some users can create new assemblies, but not do other admin actions
- Do we want users who can do some actions outside assemblies (beyond create assembly) but not be a full admin?
- Access respondents across assemblies \- eg. database jobs.
- Are there other things?
  - Tom
    - Organisations? Org-level permissions e.g. “Anyone who is a PM in Involve can edit this assembly, or add new users to my org or to my projects.”
    - Is there a general Org admin function? Can edit any of my org’s projects? Or is the default an org admin? Or “full org admin” and “org admin who can manage assemblies but can’t manage org users”
    - Anyone can create, but the assembly does not have full functionality? Eg. the assembly only has CSV selection / Google Sheet function, but does not have the registration page.
    - Per-function access? Per project?
      - Example: allow the Involve organisation to use registration pages on all their projects. Or on one specific project.

Within Assembly

- Assembly manager can do anything within an existing assembly
- Confirmation caller can just do things related to confirmation calls \- view respondents, edit them.
- Could have a “viewer” \- who can see the current state of an assembly, but can’t change the state. Could split this into those who can view the details of respondents and those who can only see summary statistics.
- Translation support option (eg. translate a registration page into French)? Or is this just export to some other system?
- Public option? Make dashboard publicly available?

ECP

- Country based staff for ECPs can only see (and update) respondents in their country.
- Adding and updating translations. (Not just ECP)

GDPR compliance

- Principle: users should only have access to the data they need for their job.

## Permissions

The below lists aren't exhaustive, but give the level of granularity I'm considering. But I'm happy to get pushback on the below.

Global things that could be split among roles

- Create assembly
  - this could be split later. We might say that only some users can create assemblies where the data is managed in Google Sheets. And other features we add may have a similar gate.
- Invite User
- Edit/disable user
- Have all permissions on any assembly / manage permissions for self and others for assemblies
- Database jobs \- send mass emails to respondents from multiple assemblies
  - Could say the database is the set of assemblies you have access to
  - Spam control???
- Create organisation, add user to organisation, set role of user within organisation (once we have organisations)

Within-assembly things that could be split among roles

- Manage assembly
  - Archive (and unarchive)
  - Edit overall details \- title, dates …
  - Select modules
- Reporting
  - See overall state of assembly
  - See statistics about those who have registered, been selected, remaining …
  - View change/audit logs for individual bits or for the whole assembly
  - Make report publicly available
- Assembly Users
  - Add other users to assembly
  - Update role of assembly users
  - Remove other users from assembly
- Targets
  - Create/delete
  - Edit values
  - Edit percentage/numbers
  - Translate
  - Bulk import (from CSV/GSheet)
  - Bulk export
- Selection
  - Configure
  - Run test/practice selection
  - Run initial selection
  - Run replacements
  - View past assembly results
- Respondents
  - View
  - Send emails and text messages to individuals
  - Send emails and text messages to subgroups of those for that assembly
  - Edit
  - Delete/anonymise
  - Bulk Import (from CSV, GSheet …)
  - Bulk Export
  - The above could apply to all respondents, or to all from a particular country
- Registration page
  - Create
  - Edit
  - Translate
  - Make live, close registration
- Confirmation Calls
  - Configure call script and fields to fill in
  - Send emails and SMS to selected respondent
  - View (some) details of the respondent
  - Update (some) details of the respondent
  - The above could apply to all respondents, or to all from a particular country

Sys Admin only

- The one-off import of data from Nationbuilder \- do via a script run by a sys admin \- no way to do it via web UI

## Roles

### Global roles

Currently we have “Admin”, “Organiser” and “User”.

- Admin can do anything
- Organiser can create projects (and are made Project Manager of the project they create) but otherwise are the same as User
- User has to be added to every project they need access to, and are given a role for each project.

### Organisation Roles

Once we have organisations, we would have roles within the org.

- Organisation Admin/Owner
- (maybe) something where I can create assemblies but can’t manage other Org Users.
- Member

### Roles within a project

- Project Manager - can do anything within a project
- Confirmation Caller
- View only
- Country Coordinator (for ECP processes)
