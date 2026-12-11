# Configuration Guide

Configuration is managed through `src/opendlp/config.py` which loads settings from environment variables.

## Configuration Classes

### FlaskConfig (Development)

Base development configuration with sensible defaults.

**Characteristics:**

- Uses PostgreSQL by default
- Debug mode can be enabled
- Session stored in Redis
- Verbose logging

### FlaskTestConfig (Testing)

Configuration for running tests.

**Characteristics:**

- Uses SQLite in-memory database (fast, no PostgreSQL needed)
- Automatically used when `FLASK_ENV=testing`
- Session stored in Redis (or mock for unit tests)
- Minimal logging

### FlaskProductionConfig (Production)

Production configuration with stricter validation.

**Characteristics:**

- Requires `SECRET_KEY` environment variable
- Requires database configuration
- Debug mode disabled
- Production-grade logging
- Session stored in Redis

## Getting Configuration

Use `get_config()` to get the appropriate configuration based on `FLASK_ENV`:

```python
from opendlp.config import get_config

config = get_config()  # Returns appropriate config based on FLASK_ENV
```

## Required Environment Variables

These environment variables **must** be set in production:

### SECRET_KEY

Flask secret key for session signing and CSRF protection.

```bash
SECRET_KEY=your-long-random-secret-key-here
```

**Security:** Use a cryptographically random string, at least 32 characters. Never commit to version control.

### Database Configuration

**Option 1: DATABASE_URL (recommended)**

```bash
DATABASE_URL=postgresql://user:password@host:port/database  # pragma: allowlist secret
```

**Option 2: Individual variables**

```bash
DB_HOST=localhost
DB_PORT=5432
DB_NAME=opendlp
DB_USER=opendlp
DB_PASSWORD=your-db-password
```

### Redis Configuration

```bash
REDIS_HOST=localhost
REDIS_PORT=6379
```

Redis is used for session storage and Celery task queue.

### Two-Factor Authentication

**Required for 2FA functionality:**

```bash
# Encryption key for storing TOTP secrets (32-byte base64-encoded key)
# Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
TOTP_ENCRYPTION_KEY=your-base64-encoded-key-here
```

**Security:** This key encrypts TOTP secrets at rest in the database. Must be set before users can enable 2FA. Use a cryptographically secure random key and never commit to version control. If lost, all users with 2FA enabled will need to reset their 2FA setup.

## Optional Environment Variables

### Application Settings

```bash
# Environment: development, testing, production
FLASK_ENV=development

# Enable/disable debug mode
DEBUG=true

# Public base URL of this site, for absolute links built without a web request
APPLICATION_URL=https://opendlp.example.com
```

`APPLICATION_URL` is read by `config.get_application_url()`, which works outside
Flask, so background (Celery) tasks can use it. Include the scheme and any subpath
(eg `https://example.org/opendlp`); a trailing slash is ignored. It currently
feeds the `view_url` column of respondent exports (see
[respondent_export.md](respondent_export.md)), which is blank when this is unset.
Links built inside a web request use `url_for(..., _external=True)` instead, and
take the host from the request.

### OAuth Configuration

```bash
# Google OAuth
OAUTH_GOOGLE_CLIENT_ID=your-google-client-id
OAUTH_GOOGLE_CLIENT_SECRET=your-google-client-secret

# Microsoft OAuth
OAUTH_MICROSOFT_CLIENT_ID=your-microsoft-application-client-id
OAUTH_MICROSOFT_CLIENT_SECRET=your-microsoft-client-secret

# Optional: expiry date of the Microsoft client secret (YYYY-MM-DD).
# The /health endpoint warns when it is within 30 days of expiring.
OAUTH_MICROSOFT_CLIENT_SECRET_EXPIRY=2026-06-15

# Optional: the Microsoft application (client) ID to publish for publisher
# domain verification. When set, /.well-known/microsoft-identity-association.json
# serves it so Microsoft can confirm we control this domain. When unset, that
# URL returns 404. Normally the same value as OAUTH_MICROSOFT_CLIENT_ID.
OAUTH_MICROSOFT_APPLICATION_ID=your-microsoft-application-client-id
```

See `docs/google_service_account.md` for Google Sheets integration setup, and
`docs/microsoft_oauth_setup.md` for the Microsoft Entra app registration.

### Task Configuration

```bash
# Background task timeout in hours (default: 24)
TASK_TIMEOUT_HOURS=24
# A run record still PENDING after 60 minutes is marked FAILED. This is the
# constant PENDING_TASK_TIMEOUT_MINUTES in config.py, not an environment
# variable; see docs/background_tasks.md.

# Invite expiration in hours (default: 168 = 7 days)
INVITE_EXPIRY_HOURS=168
```

### Registration Page Configuration

```bash
# Maximum size in bytes for a registration page's form HTML
# (default: 204800 = 200 KB, clamped to [1 KB, 10 MB])
REGISTRATION_FORM_HTML_MAX_BYTES=204800

# Maximum size in bytes for a registration page's intro HTML
# (default: 204800 = 200 KB, clamped to [1 KB, 10 MB])
REGISTRATION_INTRO_HTML_MAX_BYTES=204800

# Maximum size in bytes for a registration page's thank-you HTML
# (default: 51200 = 50 KB, clamped to [1 KB, 10 MB])
REGISTRATION_THANK_YOU_HTML_MAX_BYTES=51200

# Maximum size in MB for an uploaded registration image
# (default: 10, clamped to [1, 25])
MAX_IMAGE_UPLOAD_MB=10

# Longest edge in pixels an uploaded image is resized to
# (default: 2048, clamped to [256, 4096])
REGISTRATION_IMAGE_MAX_EDGE_PX=2048

# Maximum number of images stored per assembly (shared by all of its
# registration pages; default: 10, clamped to [1, 50]). The legacy name
# MAX_IMAGES_PER_REGISTRATION_PAGE is still honoured for one release.
MAX_IMAGES_PER_ASSEMBLY=10

# Maximum size in MB for an uploaded registration PDF document
# (default: 5, clamped to [1, 25])
MAX_PDF_UPLOAD_MB=5

# Maximum number of PDF documents stored per assembly (shared by all of its
# registration pages; default: 5, clamped to [1, 20]). The legacy name
# MAX_DOCUMENTS_PER_REGISTRATION_PAGE is still honoured for one release.
MAX_DOCUMENTS_PER_ASSEMBLY=5
```

Bot protection for the public registration form is tuneable at runtime via
the variables below (no deployment needed to tighten or loosen limits). See
[docs/bot-protection.md](bot-protection.md) for the full feature description.
These are the limits for a published page; a page in test mode allows ten
times each of them, counted separately.

```bash
# Max registration submissions per source IP per window (default: 30)
REGISTRATION_RATE_LIMIT_PER_IP=30

# IP rate-limit window in minutes (default: 60)
REGISTRATION_RATE_LIMIT_IP_WINDOW_MINUTES=60

# Max registration submissions per email address per window (default: 5)
REGISTRATION_RATE_LIMIT_PER_EMAIL=5

# Email rate-limit window in minutes (default: 1440 = 24 hours)
REGISTRATION_RATE_LIMIT_EMAIL_WINDOW_MINUTES=1440

# Minimum seconds between form render and submit; faster submissions are
# treated as bots and silently redirected (default: 3)
REGISTRATION_MIN_FILL_SECONDS=3
```

The form-timing check is additionally gated on the
`REGISTRATION_TIMING_CHECK_ENABLED` config flag (default: on, disabled in
the test config). This is a config-class setting rather than an environment
variable; see [docs/bot-protection.md](bot-protection.md).

### Account Signup Rate Limiting

The `/auth/register` account signup form has its own per-IP limit, separate
from the registration-page bot protection above - it matters mainly with
`FF_OPEN_SIGNUP` on, when no invite code gates account creation. Only
successful account creations count towards the limit, so failed form
submissions cannot lock a shared IP out of registering.

```bash
# Max account creations per source IP per window (default: 10)
SIGNUP_RATE_LIMIT_PER_IP=10

# Signup rate-limit window in minutes (default: 60)
SIGNUP_RATE_LIMIT_WINDOW_MINUTES=60
```

### Account Signup Bot Check (Cloudflare Turnstile)

The signup form can additionally require a Cloudflare Turnstile check (issue
#890). Off unless `TURNSTILE_SITE_KEY` is set - see
[docs/bot-protection.md](bot-protection.md#the-account-signup-form-cloudflare-turnstile)
for how it is wired and the privacy constraints (non-pre-clearance mode only).

```bash
# Public widget sitekey; empty (default) disables the widget and the check
TURNSTILE_SITE_KEY=

# Widget secret for server-side siteverify; keep out of git
TURNSTILE_SECRET=

# Comma-separated frontend hostnames accepted from siteverify for THIS
# deployment. Production must never list localhost or 127.0.0.1.
TURNSTILE_HOSTNAMES=
```

### Monitoring

Enable end-to-end selection monitoring (issue #582) by pointing both
of these at a dedicated monitor assembly + system user. Both IDs must
be set together; leaving either unset disables monitoring entirely.

```bash
# UUID of the monitor assembly that receives a heartbeat selection
MONITOR_ASSEMBLY_ID=

# UUID of the system user that "runs" the monitor selection
MONITOR_USER_ID=

# Optional: how old (in minutes) the latest successful run can be before
# /health and /health/monitor_selection report STALE. Default: 120
# MONITOR_HEALTH_MAX_AGE_MINUTES=120
```

See [docs/monitoring.md](monitoring.md) for the full feature
description, provisioning steps, and operator runbook.

### Help Site URLs

External help site URLs linked from base templates (header "Help" link, and the footer
"User Data Agreement" and "Cookies" links), and from the sign-up page, which links to
the two documents it asks people to agree to:

```bash
# Help site landing page (replaces the in-app support page)
HELP_SITE_HOME=https://docs.democraticlottery.org/help/

# Data agreement page (replaces the in-app user data agreement page)
HELP_SITE_DATA_AGREEMENT=https://docs.democraticlottery.org/data-and-legal/data-agreement/

# Terms and Conditions page. The sign-up page links to it beside the data
# agreement, and its one tickbox agrees to both. Unset by default: see below.
# HELP_SITE_TERMS=https://docs.democraticlottery.org/data-and-legal/terms/

# Cookies page, linked from the footer of every page including the public
# registration form. Must accurately list the cookies we set - see
# docs/personal-data.md, which is the canonical source of that list.
HELP_SITE_COOKIES=https://docs.democraticlottery.org/data-and-legal/cookies/

# Knowledge hub, the target of the top-bar help icon. Not live yet - the URL is
# a placeholder until the hub is published.
KNOWLEDGE_HUB_URL=https://docs.democraticlottery.org/
```

### Versions of the Terms and Conditions and the Data Agreement

Sign-up asks for the Terms and Conditions only once there is a page for them:
`HELP_SITE_TERMS` is set and `TERMS_VERSION` is not `0` (`config.terms_in_force()`).
Until then the sign-up page asks for the data agreement alone, as before: no
terms link, the tickbox reads "I agree to the data agreement", no agreement to
the terms is recorded, and the Site Admin user page has no terms row (unless the
user agreed to terms earlier). Set `TERMS_VERSION=0` to switch the terms off
again while keeping the address configured.

Once the terms are in force, signing up agrees to the Terms and Conditions and
the data agreement with one tickbox. Each new user is recorded with the time they agreed and the version of
each document in force then, so that once a document changes it is clear who
agreed to which text. See
[What sign-up records](personal-data.md#what-sign-up-records).

```bash
# The version of the Terms and Conditions that sign-up records (default: 1)
# TERMS_VERSION=1

# The version of the data agreement that sign-up records (default: 1)
# DATA_AGREEMENT_VERSION=1
```

A version is a short label of at most 50 characters; a blank value counts as
unset. Raise a document's version when its published text changes, for example
to `2`, at the time the new text goes up: people who sign up from then on are
recorded with the new version, and everyone before keeps the version they agreed
to. Version 1 is the text in force when sign-up began recording versions.
Raising a version does not ask anyone who already has an account to agree again.

### Session and cookie lifetimes

`SESSION_COOKIE_*` and `REMEMBER_COOKIE_*` control the only two cookies OpenDLP sets.
Before changing their lifetimes, or adding a cookie, read
[docs/personal-data.md](personal-data.md) — the "no cookie banner" conclusion rests on
what those cookies are for and how long they last.

### Site Banner Configuration

Display a banner at the top of all pages to distinguish demo/staging environments from production:

```bash
# Banner text (if empty, no banner is shown)
SITE_BANNER_TEXT=Demo site - do not use production data

# Banner background colour (CSS colour value, default: yellow)
SITE_BANNER_COLOUR=yellow
```

The banner is hidden by default. When `SITE_BANNER_TEXT` is set, a full-width banner appears below the header on all pages.

### Email Configuration

OpenDLP supports two email adapters:

#### Console Adapter (Development)

Logs emails to console instead of sending them:

```bash
EMAIL_ADAPTER=console
```

#### SMTP Adapter (Production)

Sends emails via SMTP server:

```bash
EMAIL_ADAPTER=smtp

# SMTP server settings
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USE_TLS=true

# SMTP authentication
SMTP_USERNAME=your-smtp-username
SMTP_PASSWORD=your-smtp-password

# Sender information
SMTP_FROM_EMAIL=noreply@example.com
SMTP_FROM_NAME=OpenDLP
```

**Production with Postfix Relay:**

For production deployments using the Postfix container as an SMTP relay, see detailed configuration in [docs/postfix_configuration.md](postfix_configuration.md).

### Translation Settings

```bash
# Comma-separated language codes
SUPPORTED_LANGUAGES=en,es,fr,de

# Default language
BABEL_DEFAULT_LOCALE=en

# Default timezone
BABEL_DEFAULT_TIMEZONE=UTC
```

See [docs/translations.md](translations.md) for translation management workflow.

### Feature Flags

Toggle features per-environment using environment variables with the `FF_` prefix:

```bash
# Enable a feature
FF_MY_FEATURE=true

# Disable a feature (or simply don't set the variable)
FF_MY_FEATURE=false
```

**Naming convention:** Variable names are normalised by stripping the `FF_` prefix and lowercasing. So `FF_MY_FEATURE` becomes `my_feature` in code.

**Supported values:** `true`/`false`, `yes`/`no`, `on`/`off`, `1`/`0` (case-insensitive). Unset variables default to `false`.

**In Python code:**

```python
from opendlp.feature_flags import has_feature

if has_feature("my_feature"):
    # feature-specific logic
    ...
```

**In Jinja templates:**

```jinja
{% if feature('my_feature') %}
  <p>This is only shown when the feature is enabled.</p>
{% endif %}
```

**Known flags:**

| Flag                   | Default                             | Purpose                                                                                                                                                                                                                                                                                                                             |
| ---------------------- | ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `FF_REGISTRATION_PAGE` | `false`                             | Enables the public registration page routes (`/register/<slug>`, `/register/<slug>/thank-you`, `/r/<short_slug>`, `/registration-closed`). When unset or `false`, those routes return 404.                                                                                                                                          |
| `FF_SHOWCASE`          | `false` in production, on elsewhere | Publishes the component showcase at `/backoffice/showcase`, which takes no login. Only consulted when `FLASK_ENV=production`: set it on a staging server so designers and reviewers can see the design system against a real build, and leave it off on a live install. See `showcase_enabled()` in `src/opendlp/feature_flags.py`. |
| `FF_OPEN_SIGNUP`       | `false`                             | Lets people register at `/auth/register` without an invite code: a no-invite signup gets the `organiser` global role so they can create assemblies straight away, and the form asks the optional signup survey questions (an invite link can append `?skipq=1` to hide them). When unset or `false`, registration is invite-only and unchanged. |

## Environment Files

### Development: `.env`

Create a `.env` file in the project root:

```bash
# .env
FLASK_ENV=development
DEBUG=true
SECRET_KEY=dev-secret-key-change-in-production  # pragma: allowlist secret

DB_HOST=localhost
DB_PORT=54321
DB_NAME=opendlp
DB_USER=opendlp
DB_PASSWORD=abc123

REDIS_HOST=localhost
REDIS_PORT=6379

EMAIL_ADAPTER=console
```

### Production: `.env.prod`

Create a `.env.prod` file for production (never commit this file):

```bash
# .env.prod
FLASK_ENV=production
DEBUG=false
SECRET_KEY=your-cryptographically-secure-secret-key

DATABASE_URL=postgresql://opendlp:secure-password@postgres:5432/opendlp  # pragma: allowlist secret

REDIS_HOST=redis
REDIS_PORT=6379

EMAIL_ADAPTER=smtp
SMTP_HOST=postfix
SMTP_PORT=25
SMTP_USE_TLS=false
SMTP_FROM_EMAIL=noreply@yourdomain.com
SMTP_FROM_NAME=OpenDLP

# Upstream SMTP relay (see docs/postfix_configuration.md)
RELAYHOST=smtp.sendgrid.net:587
RELAYHOST_USERNAME=apikey
RELAYHOST_PASSWORD=SG.your-api-key-here
ALLOWED_SENDER_DOMAINS=yourdomain.com

# Two-factor authentication (required if users will enable 2FA)
TOTP_ENCRYPTION_KEY=your-32-byte-base64-encoded-key-here
```

## Configuration Validation

The configuration classes validate required settings at startup:

- `FlaskProductionConfig` raises an error if `SECRET_KEY` is not set
- Database connection is validated on first use
- Redis connection is validated when session storage is accessed

## Accessing Configuration in Code

### In Flask Routes

```python
from flask import current_app

@app.route('/status')
def status():
    debug_mode = current_app.config['DEBUG']
    return {'debug': debug_mode}
```

### In Domain/Service Layer

Pass configuration values as function parameters rather than accessing `current_app` directly:

```python
# Good - explicit dependencies
def send_invite_email(email: str, invite_code: str, smtp_config: SMTPConfig):
    ...

# Avoid - implicit Flask dependency in service layer
def send_invite_email(email: str, invite_code: str):
    smtp_host = current_app.config['SMTP_HOST']  # Bad - couples to Flask
    ...
```

## Security Best Practices

1. **Never commit `.env` or `.env.prod` files** - Add them to `.gitignore`
2. **Use strong SECRET_KEY** - At least 32 random characters
3. **Rotate secrets regularly** - Update SECRET_KEY and database passwords periodically
4. **Use environment-specific secrets** - Different secrets for dev/staging/production
5. **Store production secrets securely** - Use secret management tools (AWS Secrets Manager, HashiCorp Vault, etc.)
