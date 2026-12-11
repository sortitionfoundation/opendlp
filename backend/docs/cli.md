# Command Line Interface (CLI)

OpenDLP provides a comprehensive CLI for system administration tasks including user management, invite management, project listing and cloning, database operations, and Celery task monitoring.

## Installation and Access

The CLI is available as the `opendlp` command after installing the package:

```bash
# Using uv (recommended)
uv run opendlp [COMMAND]

# Or if installed globally
opendlp [COMMAND]
```

## Getting Help

Use `--help` at any level to see available commands and options:

```bash
opendlp --help                    # Show all command groups
opendlp users --help              # Show user commands
opendlp users add --help          # Show detailed options for a specific command
```

## Command Groups

### Users

Manage user accounts in the system.

```bash
# Add a new user
opendlp users add --email user@example.com --password securepass123

# List all users
opendlp users list

# Deactivate a user (locks them out - see docs/account-lockout.md)
opendlp users deactivate user@example.com --admin-email admin@example.com --confirm

# Reset a user's password
opendlp users reset-password user@example.com --password newpass456
```

**Available commands:**
- `add` - Create a new user with email and password
- `list` - Display all users with their roles and status
- `deactivate` - Lock a user out: ends their sessions, makes their password
  unusable and clears their 2FA. `--admin-email` is required and must be the
  address of an existing admin - it is the permission check as well as the
  record of who did it. There is no `activate` counterpart; re-enabling an
  account is done from Site Admin → Users, because it also emails the user.
  See [Account Lockout](account-lockout.md).
- `reset-password` - Change a user's password

Use `opendlp users [COMMAND] --help` for detailed options.

### Invites

Manage invite codes for user registration.

```bash
# Generate invite codes
opendlp invites generate --role user --inviter-email admin@example.com --count 5

# List all invite codes
opendlp invites list

# Revoke an invite code
opendlp invites revoke ABC123XYZ --admin-email admin@example.com --confirm

# Clean up expired invites
opendlp invites cleanup --confirm
```

**Available commands:**
- `generate` - Create new invite codes with specified role
- `list` - Show all invite codes with status and expiration
- `revoke` - Invalidate an invite code (admin only)
- `cleanup` - Remove expired invites from database

Use `opendlp invites [COMMAND] --help` for detailed options.

### Database

Manage database schema and test data.

```bash
# Seed database with test data
opendlp database seed --confirm

# Reset database (DANGEROUS - deletes all data)
export ALLOW_RESET_DB=DANGEROUS
opendlp database reset
```

**Available commands:**
- `seed` - Populate database with sample users, invites, and assemblies for development
- `reset` - Drop all tables and recreate schema (requires `ALLOW_RESET_DB=DANGEROUS` environment variable)

**Warning:** The `reset` command permanently deletes all data. It requires explicit confirmation and the `ALLOW_RESET_DB` environment variable set to `DANGEROUS`.

Use `opendlp database [COMMAND] --help` for detailed options.

### Projects

List and clone projects. The interface says "project"; the code underneath still says "assembly".

```bash
# List active projects, newest first: id, status, data source, title - tab separated
opendlp projects list

# Only the projects a user holds a role on, archived ones included
opendlp projects list --member user@example.com --include-archived

# Clone a project; the copy is live if the original is a template, otherwise of the original's type
opendlp projects clone PROJECT_ID --user-email admin@example.com

# Make a demo or training project out of a live project or a template
opendlp projects clone PROJECT_ID --user-email admin@example.com --type demo

# Clone a demo or training project with its respondents and team members, choosing the title
opendlp projects clone PROJECT_ID --user-email admin@example.com --title "Training day" \
    --respondents --team

# Save a live project as a template
opendlp projects clone PROJECT_ID --user-email admin@example.com --type template

# Mark a demo project made before there were project types
opendlp projects set-type PROJECT_ID dummy --user-email admin@example.com --confirm-no-real-personal-data
```

**Available commands:**
- `list` - One project per line, so it pipes into `grep`, `cut` and `sort`: id, status, type
  (`live`, `template` or `dummy`), data source and title. The data source is
  `gsheet` or `csv` (held in OpenDLP, which is also what a project nobody has chosen for
  reads as); a project with a Google Sheet attached cannot be cloned.
- `clone` - Copy a project whose data is held in OpenDLP. `--user-email` must name an active
  admin, who becomes the copy's manager.
- `set-type` - Change a project's type, with the rules of the Project details page (see
  [Project types](roles-and-permissions.md#project-types)). Only here may a live project become a
  demo or training project, with `--confirm-no-real-personal-data`: the way to mark the demo
  projects that were made before there were types, which all became live.

**What `clone` copies.** Always: the selection settings, and the choices of where the data,
targets and respondents come from. Into a demo or training copy also the question, first date
and number to select (see the copy's type below).
By default also the targets (`--no-targets` to leave them out), the registration questions
(`--no-questions`) and the registration pages with their images, documents, email templates
and whether each sends an auto-reply (`--no-registration`). Only when asked: the respondents
(`--respondents`) and the team members (`--team`).

Never copied: selection history, emails sent to respondents, the Google Sheet export settings,
respondent comments, and deleted respondents.

**How the copy differs from the original:**
- The title defaults to "<original title> (copy)", or "(copy 2)" and so on up to "(copy 9)".
  A title that matches another active project fails; pick one with `--title`.
- Registration pages start in Test, with new URLs. Links to images and documents in the page
  HTML and email templates point at the copy's own.
- Derived fields (age ranges, mappings) are copied only with both the targets and the questions.
  Without the targets, their values are also removed from copied respondents.
- Respondents go back into the pool - Selected, Confirmed and Withdrawn alike - unless
  `--preserve-respondent-status` is given. Test submissions stay test submissions.

**The copy's type.** `--type live|template|demo` says what the copy is. Without it, a template
clones into a live project (a template is a starting point for one), and a live project or a
demo or training project into its own type. A demo or training project is never saved as a
template. `--as-template`, from before `--type`, still works and means `--type template`. The
type decides more than the label:

| The copy is      | Respondents                       | Reply-to (project and email templates) | Question, first date, number to select |
| ---------------- | --------------------------------- | --------------------------------------- | -------------------------------------- |
| Live             | never                             | copied                                  | left blank, to fill in                 |
| Template         | never                             | copied                                  | left blank                             |
| Demo or training | with `--respondents`, from a demo | blanked                                 | copied, so the demo is ready to use    |

A demo's reply-to is blanked so that its emails never invite replies to the real organiser.

**Respondents and personal data.** Respondents are cloned only out of a demo or training project
(type `dummy`), whose respondents are made up, only into another one, and then after a
confirmation that names how many will be copied. `--yes` skips the confirmation, for scripts. `--for-training-or-demo`, which used
to state that the respondents held no real personal data, is still accepted and changes nothing:
the project's type says it now. See [Personal Data](personal-data.md).

`--no-questions` needs `--no-registration` too, and `--respondents` needs the questions, since
both are built on them.

Use `opendlp projects [COMMAND] --help` for detailed options.

### Celery

Monitor and manage background task workers.

```bash
# List currently running tasks (always exits 0)
opendlp celery list-tasks

# Check if tasks are running (exits 1 if tasks found)
opendlp celery check-tasks

# Wait for tasks to complete with timeout
opendlp celery wait-tasks --timeout 300
```

**Available commands:**
- `list-tasks` - Show active tasks without blocking (always exits 0, useful for monitoring)
- `check-tasks` - Check for running tasks and fail if any found (useful for deployment gates)
- `wait-tasks` - Wait for all tasks to complete with optional timeout (default: 300s)

**Exit codes:**

For `list-tasks`:
- `0` - Always (regardless of whether tasks are running)
- `2` - Error (connection failure)

For `check-tasks`:
- `0` - No tasks running (safe to proceed)
- `1` - Tasks are running (deployment blocked)
- `2` - Error (no workers or connection failure)

For `wait-tasks`:
- `0` - All tasks completed within timeout
- `1` - Timeout reached with tasks still running
- `2` - Error (no workers or connection failure)

**Deployment script example:**

```bash
#!/bin/bash
# Quick check - fail immediately if tasks running
if ! opendlp celery check-tasks; then
    echo "Tasks are running, waiting up to 5 minutes..."
    if ! opendlp celery wait-tasks --timeout 300; then
        echo "Deployment aborted: tasks still running after timeout"
        exit 1
    fi
fi
# Proceed with deployment...
```

Use `opendlp celery [COMMAND] --help` for detailed options.

## Common Usage Patterns

### Initial Setup

```bash
# Seed the database with test data
opendlp database seed --confirm

# List created users
opendlp users list

# Generate additional invite codes
opendlp invites generate --role user --inviter-email admin@opendlp.example --count 10
```

### User Management

```bash
# Create admin user
opendlp users add --email admin@company.com --password temp123 --role admin

# Reset forgotten password
opendlp users reset-password user@company.com

# Deactivate compromised account
opendlp users deactivate spam@badactor.com --admin-email admin@example.com --confirm
```

### Deployment Checks

```bash
# Check and wait for background tasks before deploying
opendlp celery check-tasks || opendlp celery wait-tasks --timeout 600 || exit 1

# Or simply wait with timeout
opendlp celery wait-tasks --timeout 600 || exit 1

# Reset development database
export ALLOW_RESET_DB=DANGEROUS
opendlp database reset
opendlp database seed --confirm
```

## Configuration

The CLI uses the same configuration as the web application, loading settings from:

1. Environment variables
2. `.env` file (if present)
3. Default values

Key environment variables:
- `DATABASE_URL` or `DB_HOST`/`DB_PASSWORD` - Database connection
- `REDIS_HOST` - Redis connection (for Celery commands)
- `ALLOW_RESET_DB=DANGEROUS` - Enable database reset command

See [configuration.md](configuration.md) for complete configuration reference.

## Running in Production

In production environments, you may need to specify the virtual environment:

```bash
# Using uv
uv run opendlp [COMMAND]

# Or activate the virtual environment first
source .venv/bin/activate
opendlp [COMMAND]
```

For Docker deployments, you can run CLI commands inside containers:

```bash
# Execute in running container
docker compose -f compose.production.yaml exec app uv run opendlp [COMMAND]

# Or run one-off command
docker compose -f compose.production.yaml run --rm app uv run opendlp [COMMAND]
```

## Further Reading

- [Background Tasks](background_tasks.md) - Celery worker architecture and monitoring
- [Configuration Guide](configuration.md) - Environment variables and settings
- [Testing Strategy](testing.md) - Running tests including CLI integration tests
