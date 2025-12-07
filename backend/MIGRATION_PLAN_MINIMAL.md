# Flask to Litestar Migration Plan: Minimal Approach

**Author:** Claude Code
**Date:** 2025-12-06
**Branch:** litestar
**Scope:** Replace Flask with Litestar while maintaining current architecture patterns

## Executive Summary

This plan outlines a **minimal migration** from Flask to Litestar, using Litestar primarily as a drop-in replacement for Flask's WSGI/ASGI layer while preserving the existing Domain-Driven Design architecture, SQLAlchemy imperative mapping, Celery background tasks, and template rendering approach.

**Goal:** Swap Flask for Litestar with minimal disruption to the existing codebase structure.

**Estimated Complexity:** Medium (requires careful authentication/session migration)

---

## What Changes

### 1. Core Framework
- **FROM:** Flask (WSGI)
- **TO:** Litestar (ASGI with Uvicorn)

### 2. Dependencies to Remove
```toml
# Remove from pyproject.toml dependencies:
- flask>=3.1.1
- flask-babel>=4.0.0
- flask-login>=0.6.3
- flask-session>=0.8.0
- flask-talisman>=1.1.0
- flask-wtf>=1.2.2
- whitenoise>=6.9.0  # Litestar serves static files natively
```

### 3. Dependencies to Add
```toml
# Add to pyproject.toml dependencies:
litestar[standard,jinja,redis]>=2.18.0  # Already present, expand extras
uvicorn[standard]>=0.34.0              # ASGI server
python-multipart>=0.0.20               # Form data parsing
```

### 4. Dependencies to Keep
```toml
# These remain unchanged:
- sqlalchemy[postgresql-psycopg2binary]>=2.0.43
- redis>=6.4.0
- celery>=5.5.3
- werkzeug>=3.1.3  # Keep for password hashing only
- wtforms>=3.2.1   # Keep for form validation
- babel>=2.16.0    # Add for i18n (replace flask-babel)
- jinja2>=3.1.0    # Explicit dependency (was via Flask)
```

---

## What Stays the Same

### Architecture Unchanged
1. **Domain models** (`src/opendlp/domain/`) - No changes
2. **Adapters** (`src/opendlp/adapters/`) - No changes to SQLAlchemy mapping
3. **Service layer** (`src/opendlp/service_layer/`) - No changes
4. **Repository pattern** - No changes
5. **Unit of Work pattern** - No changes
6. **Bootstrap dependency injection** - No changes

### Features Unchanged
1. **Jinja2 templates** - Continue using existing templates
2. **GOV.UK Design System** - No frontend changes
3. **HTMX integration** - Enhanced with Litestar's HTMXRequest/HTMXTemplate
4. **SQLAlchemy ORM** - Same imperative mapping approach
5. **Redis sessions** - Server-side session storage continues
6. **Celery tasks** - Background job processing unchanged
7. **PostgreSQL database** - No database changes
8. **Structlog logging** - Continue using structlog

---

## Migration Steps

### Phase 1: Application Factory (Week 1)

#### 1.1 Create Litestar App Factory
**File:** `src/opendlp/entrypoints/litestar_app.py`

```python
"""ABOUTME: Litestar application factory with configuration and route handlers
ABOUTME: Creates and configures Litestar app instance with all necessary plugins and middleware"""

from litestar import Litestar
from litestar.contrib.jinja import JinjaTemplateEngine
from litestar.plugins.htmx import HTMXPlugin
from litestar.static_files import create_static_files_router
from litestar.template.config import TemplateConfig

from opendlp import config
from opendlp.entrypoints.litestar_config import (
    configure_authentication,
    configure_middleware,
    register_exception_handlers,
)

def create_app(config_name: str = "") -> Litestar:
    """Litestar application factory."""

    flask_config = config.get_config(config_name)

    # Template configuration
    template_config = TemplateConfig(
        directory=config.get_templates_path(),
        engine=JinjaTemplateEngine,
    )

    # Static files router
    static_router = create_static_files_router(
        path="/static",
        directories=[config.get_static_path()],
    )

    # Authentication
    auth_config = configure_authentication(flask_config)

    # Build app
    app = Litestar(
        route_handlers=[
            # Register all controllers here (see Phase 2)
        ],
        plugins=[HTMXPlugin()],
        template_config=template_config,
        middleware=configure_middleware(flask_config, auth_config),
        exception_handlers=register_exception_handlers(),
        debug=flask_config.DEBUG,
    )

    return app
```

**Changes:**
- Replace Flask() with Litestar()
- Configure Jinja2 via TemplateConfig instead of Flask's template_folder
- Use Litestar's static file router instead of WhiteNoise
- Configure HTMX plugin
- Set up authentication (see Phase 3)

---

#### 1.2 Update Configuration
**File:** `src/opendlp/config.py`

**Changes:**
- Remove Flask-specific config (WTF_CSRF_ENABLED, SESSION_TYPE, etc.)
- Add Litestar-specific config as needed
- Keep database, Redis, Celery configs unchanged

**Compatibility Note:** Keep existing config classes structure but remove Flask-specific attributes. Litestar doesn't use app.config the same way.

---

### Phase 2: Route Handlers (Week 2-3)

#### 2.1 Convert Blueprints to Controllers

**Pattern:**
```python
# OLD (Flask Blueprint):
from flask import Blueprint, render_template, request
from flask_login import login_required, current_user

main_bp = Blueprint('main', __name__)

@main_bp.route('/')
@login_required
def index():
    return render_template('index.html')

# NEW (Litestar Controller):
from litestar import Controller, get
from litestar.response import Template
from litestar.contrib.htmx import HTMXRequest

from opendlp.entrypoints.litestar_deps import require_auth

class MainController(Controller):
    path = "/"

    @get("/")
    async def index(self, request: HTMXRequest) -> Template:
        # request.user is populated by SessionAuth middleware
        return Template(template_name="index.html")
```

**Files to Convert:**
1. `blueprints/main.py` → `controllers/main.py`
2. `blueprints/auth.py` → `controllers/auth.py`
3. `blueprints/admin.py` → `controllers/admin.py`
4. `blueprints/profile.py` → `controllers/profile.py`
5. `blueprints/gsheets.py` → `controllers/gsheets.py`

**Key Differences:**
- Blueprints become Controllers (class-based)
- `@route()` becomes `@get()`, `@post()`, etc.
- `render_template()` becomes `Template()` response
- `request` is explicitly passed as parameter
- Flask's `current_user` becomes `request.user` (via SessionAuth)
- Route decorators chain differently (dependencies, guards)

---

#### 2.2 UUID Path Parameters

**OLD:**
```python
@main_bp.route('/assembly/<uuid:assembly_id>')
def view_assembly(assembly_id: uuid.UUID):
    ...
```

**NEW:**
```python
from uuid import UUID

@get("/assembly/{assembly_id:uuid}")
async def view_assembly(self, assembly_id: UUID) -> Template:
    ...
```

**Changes:**
- `<uuid:var>` becomes `{var:uuid}`
- Path parameters injected directly into handler function

---

#### 2.3 Form Handling

**OLD (Flask-WTF):**
```python
from flask_wtf import FlaskForm

@main_bp.route('/submit', methods=['GET', 'POST'])
def submit_form():
    form = MyForm()
    if form.validate_on_submit():
        # process form
        ...
    return render_template('form.html', form=form)
```

**NEW (WTForms + Litestar):**
```python
from litestar import get, post
from litestar.params import Body
from litestar.datastructures import FormMultiDict

@get("/submit")
async def get_form(self) -> Template:
    form = MyForm()
    return Template("form.html", context={"form": form})

@post("/submit")
async def post_form(self, data: FormMultiDict = Body()) -> Template:
    form = MyForm(data)
    if form.validate():
        # process form
        ...
    return Template("form.html", context={"form": form})
```

**Changes:**
- Split GET/POST into separate handlers
- Manual CSRF handling (Litestar has CSRFConfig)
- WTForms continues to work, but without Flask-WTF integration

**Note:** Consider adding Litestar's built-in CSRF middleware:
```python
from litestar.middleware.csrf import CSRFConfig
# Add to middleware list in app factory
```

---

### Phase 3: Authentication & Sessions (Week 3-4)

#### 3.1 Replace Flask-Login with Litestar SessionAuth

**OLD:**
```python
# extensions.py
from flask_login import LoginManager

login_manager = LoginManager()

@login_manager.user_loader
def load_user(user_id):
    # Load user from database
    ...
```

**NEW:**
```python
# litestar_auth.py
from litestar.security.session_auth import SessionAuth
from litestar.middleware.session.server_side import ServerSideSessionConfig
from litestar.stores.redis import RedisStore

from opendlp import bootstrap
from opendlp.domain.users import User

async def retrieve_user_from_session(session: dict) -> User | None:
    """Load user from session data."""
    user_id = session.get("user_id")
    if not user_id:
        return None

    uow = bootstrap.bootstrap()
    with uow:
        user = uow.users.get(user_id)
        # Return detached copy (same pattern as Flask-Login)
        if user:
            uow.session.expunge(user)
        return user

# Configure session backend
redis_store = RedisStore.from_url("redis://localhost:6379/0")

session_config = ServerSideSessionConfig(
    store=redis_store,
    secret="your-secret-key",  # pragma: allowlist secret  # From config
)

# Configure authentication
session_auth = SessionAuth(
    retrieve_user_handler=retrieve_user_from_session,
    session_backend_config=session_config,
    exclude=[
        "/auth/login",
        "/auth/register",
        "/static/*",
        "/_health",
    ],
)
```

**Changes:**
- Replace Flask-Login's `login_user()` with manual session setting
- Replace `logout_user()` with session clearing
- Replace `@login_required` with Litestar's auth system (automatic via SessionAuth middleware)
- `current_user` becomes `request.user`

---

#### 3.2 Login/Logout Handlers

**OLD:**
```python
from flask_login import login_user, logout_user

@auth_bp.route('/login', methods=['POST'])
def login():
    # validate credentials
    login_user(user, remember=True)
    return redirect(url_for('main.index'))

@auth_bp.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('main.index'))
```

**NEW:**
```python
from litestar import post, get
from litestar.response import Redirect

@post("/login")
async def login(self, request: Request, data: FormMultiDict = Body()) -> Redirect:
    # validate credentials
    # Manually set session
    request.session["user_id"] = str(user.id)
    return Redirect(path="/")

@get("/logout")
async def logout(self, request: Request) -> Redirect:
    request.clear_session()
    return Redirect(path="/")
```

**Changes:**
- Manual session management instead of Flask-Login helpers
- Session is automatically persisted by SessionAuth middleware

---

### Phase 4: Middleware & Request Hooks (Week 4)

#### 4.1 Structlog Context Binding

**OLD:**
```python
@app.before_request
def add_context_for_structlog():
    structlog.contextvars.bind_contextvars(
        view=request.path,
        request_id=str(uuid.uuid4()),
        peer=request.access_route[0],
    )
```

**NEW:**
```python
# litestar_middleware.py
from litestar.middleware import DefineMiddleware
from litestar.types import ASGIApp, Receive, Scope, Send

class StructlogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            structlog.contextvars.clear_contextvars()
            structlog.contextvars.bind_contextvars(
                view=scope["path"],
                request_id=str(uuid.uuid4()),
                peer=scope["client"][0] if scope.get("client") else None,
            )
        await self.app(scope, receive, send)

# Add to app factory
middleware=[
    DefineMiddleware(StructlogMiddleware),
]
```

---

#### 4.2 Cache Headers for Authenticated Users

**OLD:**
```python
@app.after_request
def add_cache_headers_for_authenticated_users(response):
    if current_user.is_authenticated:
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response
```

**NEW:**
```python
# Use Litestar's after_request hook or response middleware
from litestar import Response
from litestar.types import AfterRequestHookHandler

async def add_cache_headers(response: Response, request: Request) -> Response:
    if request.user:  # User is authenticated
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# Add to app factory
app = Litestar(
    after_request=add_cache_headers,
    ...
)
```

---

#### 4.3 Proxy Fix (Reverse Proxy Headers)

**OLD:**
```python
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
```

**NEW:**
```python
# Litestar handles this via configuration
# Set trusted_hosts if needed, but ASGI servers like Uvicorn handle X-Forwarded-* headers
# Configure at Uvicorn level or use Litestar's allowed_hosts
app = Litestar(
    allowed_hosts=["yourdomain.com"],  # Optional
    ...
)
```

**Note:** Uvicorn with `--proxy-headers` flag handles X-Forwarded-* headers automatically.

---

### Phase 5: Internationalization (Week 5)

#### 5.1 Replace Flask-Babel with Babel

**OLD:**
```python
from flask_babel import Babel, gettext, lazy_gettext

babel = Babel(app)

@babel.localeselector
def get_locale():
    return request.accept_languages.best_match(['en', 'fr', 'es'])
```

**NEW:**
```python
# litestar_i18n.py
from babel import Locale
from babel.support import Translations
import gettext as gettext_module

# Load translations
translations = Translations.load('translations', ['en', 'fr', 'es'])

def get_locale_from_request(request: Request) -> str:
    """Determine locale from request headers or session."""
    # Check session first
    if "locale" in request.session:
        return request.session["locale"]

    # Fall back to Accept-Language header
    accept = request.headers.get("Accept-Language", "en")
    # Parse and match against available locales
    return parse_accept_language(accept)

# Dependency injection for translations
async def provide_gettext(request: Request) -> callable:
    locale = get_locale_from_request(request)
    trans = Translations.load('translations', [locale])
    return trans.gettext

# Use in handlers
@get("/")
async def index(self, _: callable = Dependency(provide_gettext)) -> Template:
    message = _("Hello, world!")
    return Template("index.html", context={"message": message})
```

**Changes:**
- Manual Babel setup instead of Flask-Babel
- Dependency injection for gettext function
- Templates need access to gettext via context

**Alternative:** Create a custom template engine that automatically adds gettext to context.

---

#### 5.2 Template Internationalization

**Approach 1: Add gettext to template context**
```python
# Custom template config
template_config = TemplateConfig(
    directory=config.get_templates_path(),
    engine=JinjaTemplateEngine,
    engine_instance=create_jinja_env_with_i18n(),
)

def create_jinja_env_with_i18n():
    env = JinjaTemplateEngine.get_template_engine(...)
    env.globals['_'] = get_current_gettext
    env.globals['_l'] = lazy_gettext
    return env
```

**Approach 2: Use jinja2-babel extension**
```python
from jinja2 import Environment
from jinja2.ext import babel as babel_ext

env = Environment(extensions=[babel_ext])
```

---

### Phase 6: Error Handlers (Week 5)

#### 6.1 Custom Exception Handlers

**OLD:**
```python
@app.errorhandler(404)
def not_found(error):
    return render_template("errors/404.html"), 404

@app.errorhandler(403)
def forbidden(error):
    return render_template("errors/403.html"), 403

@app.errorhandler(500)
def internal_error(error):
    return render_template("errors/500.html"), 500
```

**NEW:**
```python
# litestar_exceptions.py
from litestar.exceptions import NotFoundException, PermissionDeniedException
from litestar.response import Template
from litestar.types import ExceptionHandlerDict

def not_found_handler(request: Request, exc: NotFoundException) -> Template:
    return Template("errors/404.html", status_code=404)

def forbidden_handler(request: Request, exc: PermissionDeniedException) -> Template:
    return Template("errors/403.html", status_code=403)

def internal_error_handler(request: Request, exc: Exception) -> Template:
    request.logger.error(f"Server Error: {exc}")
    return Template("errors/500.html", status_code=500)

exception_handlers: ExceptionHandlerDict = {
    NotFoundException: not_found_handler,
    PermissionDeniedException: forbidden_handler,
    500: internal_error_handler,
}

# Add to app factory
app = Litestar(
    exception_handlers=exception_handlers,
    ...
)
```

---

### Phase 7: Context Processors & Template Utilities (Week 6)

#### 7.1 Template Context

**OLD:**
```python
@app.context_processor
def static_versioning_context_processor():
    return {
        'css_hash': get_css_hash(),
        'version': get_opendlp_version(),
    }
```

**NEW:**
```python
# Add to template config or custom Jinja environment
def create_template_config():
    template_config = TemplateConfig(
        directory=config.get_templates_path(),
        engine=JinjaTemplateEngine,
    )

    # Access Jinja environment and add globals
    engine = template_config.engine_instance
    engine.globals['css_hash'] = get_css_hash()
    engine.globals['version'] = get_opendlp_version()

    return template_config
```

**Alternative:** Pass context in every Template() response (more explicit but verbose).

---

### Phase 8: CLI Commands (Week 6)

#### 8.1 Keep Click-based CLI

**No changes required!** The existing Click-based CLI commands work independently of Flask/Litestar.

**Files unchanged:**
- `src/opendlp/entrypoints/cli/database.py`
- `src/opendlp/entrypoints/cli/users.py`

**Note:** CLI uses the bootstrap pattern for database access, which is framework-agnostic.

---

### Phase 9: Testing Updates (Week 7)

#### 9.1 Update Test Fixtures

**OLD:**
```python
@pytest.fixture
def app():
    app = create_app('testing')
    with app.app_context():
        yield app

@pytest.fixture
def client(app):
    return app.test_client()
```

**NEW:**
```python
from litestar.testing import TestClient

@pytest.fixture
def app():
    return create_app('testing')

@pytest.fixture
def client(app):
    return TestClient(app)
```

**Changes:**
- Replace Flask's `test_client()` with Litestar's `TestClient`
- No need for `app_context()` (ASGI apps don't have context managers)
- Update all test assertions for Litestar's response format

---

#### 9.2 Update BDD Tests

**OLD:**
```python
# Flask test server
def start_test_server():
    app.run(port=5002, debug=False, use_reloader=False)
```

**NEW:**
```python
# Uvicorn test server
import uvicorn

def start_test_server():
    uvicorn.run(app, host="127.0.0.1", port=5002, log_level="error")
```

**Note:** BDD tests using Playwright should work with minimal changes (just update server startup).

---

### Phase 10: Deployment (Week 8)

#### 10.1 Update Docker Configuration

**OLD:**
```dockerfile
CMD ["gunicorn", "-b", "0.0.0.0:5005", "opendlp.entrypoints.flask_app:create_app()"]
```

**NEW:**
```dockerfile
CMD ["uvicorn", "opendlp.entrypoints.litestar_app:create_app", "--host", "0.0.0.0", "--port", "5005", "--factory"]
```

**Changes:**
- Replace Gunicorn (WSGI) with Uvicorn (ASGI)
- Update command syntax for Litestar app factory

---

#### 10.2 Update Justfile

**OLD:**
```justfile
run:
    uv run flask run --debug
```

**NEW:**
```justfile
run:
    just build-css
    uv run litestar --app opendlp.entrypoints.litestar_app:create_app run --debug

# Alternative with uvicorn directly
run-dev:
    just build-css
    uv run uvicorn opendlp.entrypoints.litestar_app:create_app --factory --reload --port 5000
```

---

## Risk Assessment

### High Risk
1. **Authentication/Session Migration**: Flask-Login to SessionAuth requires careful testing
   - **Mitigation:** Comprehensive unit tests for auth flows
   - **Mitigation:** BDD tests cover login/logout/access control

2. **Form Handling**: Flask-WTF to plain WTForms
   - **Mitigation:** Keep WTForms validators, add Litestar CSRF
   - **Mitigation:** Test all form submissions

3. **Internationalization**: Flask-Babel to Babel
   - **Mitigation:** Test all language switching
   - **Mitigation:** Verify all translated strings render correctly

### Medium Risk
1. **Template Context**: Context processors to global template variables
   - **Mitigation:** Audit all templates for context dependencies

2. **HTMX Integration**: Different request/response patterns
   - **Mitigation:** Litestar has better HTMX support than Flask
   - **Mitigation:** Test all HTMX endpoints

3. **Error Handling**: Different exception patterns
   - **Mitigation:** Comprehensive error handler testing

### Low Risk
1. **Static Files**: WhiteNoise to Litestar native
   - Litestar's static file serving is straightforward

2. **Logging**: Structlog integration
   - ASGI middleware is similar to WSGI before_request

3. **Database/ORM**: SQLAlchemy unchanged
   - No database migration required

---

## Testing Strategy

### 1. Unit Tests
- **Unchanged:** Domain and service layer tests work as-is
- **Update:** Any tests that import Flask directly

### 2. Integration Tests
- **Update:** Route handler tests (Flask test client → Litestar TestClient)
- **Update:** Authentication tests (new auth patterns)
- **Verify:** Database operations still work

### 3. E2E/BDD Tests
- **Update:** Test server startup (Flask → Uvicorn)
- **Verify:** All user workflows function correctly
- **Verify:** HTMX interactions work

### 4. Manual Testing Checklist
- [ ] Login/logout flows
- [ ] All forms (registration, profile update, etc.)
- [ ] Assembly creation and management
- [ ] Google Sheets integration
- [ ] User/invite management (admin)
- [ ] Language switching
- [ ] HTMX polling (task progress)
- [ ] Error pages (404, 403, 500)

---

## Rollback Plan

1. **Git branch:** All work on `litestar` branch
2. **Revert strategy:** `git checkout main` if critical issues
3. **Database:** No schema changes, so rollback is safe
4. **Dependencies:** Keep Flask in dev-dependencies during migration

---

## Benefits of Minimal Approach

1. **Lower Risk:** Smaller changes, easier to debug
2. **Incremental:** Can migrate one module at a time
3. **Testable:** Each phase can be tested independently
4. **Architecture Preserved:** DDD patterns remain intact
5. **Team Familiarity:** Patterns stay similar to Flask

---

## Drawbacks of Minimal Approach

1. **Not Idiomatic Litestar:** Doesn't leverage all Litestar features
2. **Manual Session Management:** Not using Litestar's full auth system
3. **Template Helpers:** More boilerplate for i18n in templates
4. **Form Handling:** Loses Flask-WTF integration benefits

---

## Timeline Estimate

- **Week 1:** App factory and basic routing
- **Week 2-3:** Convert all blueprints to controllers
- **Week 3-4:** Authentication and sessions
- **Week 4:** Middleware and hooks
- **Week 5:** Internationalization and error handlers
- **Week 6:** Context processors and CLI verification
- **Week 7:** Update tests
- **Week 8:** Deployment and final testing

**Total:** 8 weeks (part-time effort)

---

## Next Steps

1. Review this plan with Doctor Chewie
2. Set up development environment on `litestar` branch
3. Start with Phase 1 (app factory)
4. Write parallel tests for Flask and Litestar during migration
5. Document any deviations from this plan

---

## References

- [Litestar Documentation](https://docs.litestar.dev/latest/)
- [Litestar HTMX Integration](https://docs.litestar.dev/latest/usage/htmx.html)
- [Litestar Session Authentication](https://docs.litestar.dev/latest/reference/security/session_auth.html)
- [Litestar Dependency Injection](https://docs.litestar.dev/latest/usage/dependency-injection.html)
- [Litestar Templating](https://docs.litestar.dev/latest/usage/templating.html)
- [Migration from FastAPI/Starlette](https://docs.litestar.dev/latest/migration/fastapi.html)
