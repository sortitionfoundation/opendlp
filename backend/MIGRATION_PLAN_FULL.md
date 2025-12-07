# Flask to Litestar Migration Plan: Full Native Approach

**Author:** Claude Code
**Date:** 2025-12-06
**Branch:** litestar
**Scope:** Fully embrace Litestar's native patterns and features for a modern ASGI application

## Executive Summary

This plan outlines a **full migration** from Flask to Litestar, embracing Litestar's native patterns including dependency injection, DTOs, guards, advanced HTMX integration, and async-first architecture while maintaining the existing Domain-Driven Design principles, Jinja2 templates, and HTMX interactivity.

**Goal:** Build a fully native Litestar application that leverages modern ASGI capabilities.

**Estimated Complexity:** High (requires architectural enhancements and learning curve)

---

## What Changes

### 1. Core Framework & Architecture
- **FROM:** Flask (WSGI, synchronous)
- **TO:** Litestar (ASGI, async-first)

### 2. Async/Await Patterns
- **FROM:** Synchronous route handlers
- **TO:** Async route handlers throughout
- **FROM:** Blocking database calls
- **TO:** Async SQLAlchemy (AsyncEngine, AsyncSession)

### 3. Dependency Injection
- **FROM:** Flask's request context and manual bootstrap
- **TO:** Litestar's native dependency injection system
- **FROM:** Manual UoW creation in handlers
- **TO:** Injected UoW via dependencies

### 4. Background Tasks
- **FROM:** Celery (separate worker process)
- **TO:** Litestar BackgroundTasks for simple tasks + Taskiq for complex workflows
- **Alternative:** Keep Celery for complex distributed tasks

### 5. Form Handling
- **FROM:** WTForms + Flask-WTF
- **TO:** Pydantic models + Litestar DTOs + WTForms (hybrid approach)

### 6. Authentication
- **FROM:** Flask-Login
- **TO:** Litestar SessionAuth with full middleware integration

---

## Dependencies

### Remove
```toml
# Remove from pyproject.toml:
flask>=3.1.1
flask-babel>=4.0.0
flask-login>=0.6.3
flask-session>=0.8.0
flask-talisman>=1.1.0
flask-wtf>=1.2.2
whitenoise>=6.9.0
celery>=5.5.3  # Optional: Replace with Taskiq
```

### Add
```toml
# Add to pyproject.toml:
litestar[standard,jinja,redis,sqlalchemy]>=2.18.0
uvicorn[standard]>=0.34.0
python-multipart>=0.0.20
pydantic>=2.10.0
pydantic-settings>=2.7.0
asyncpg>=0.30.0  # Async PostgreSQL driver
greenlet>=3.1.1  # For SQLAlchemy async
taskiq-litestar>=0.3.0  # Async task queue
taskiq-redis>=1.0.0
babel>=2.16.0
jinja2-fragments>=0.2.0  # Enhanced HTMX template fragments

# Keep but upgrade:
sqlalchemy[asyncio]>=2.0.43  # Add asyncio extra
redis[hiredis]>=6.4.0
```

---

## What Stays the Same

### Core Architecture (Enhanced)
1. **Domain models** - Remain plain Python (no framework coupling)
2. **DDD principles** - Aggregates, value objects, domain events
3. **Repository pattern** - Enhanced with async
4. **Service layer** - Enhanced with async
5. **Jinja2 templates** - Continue using GOV.UK Design System
6. **HTMX interactivity** - Enhanced with Litestar's HTMXTemplate and fragments
7. **PostgreSQL database** - Same schema, async driver

---

## Migration Architecture

### New Application Structure

```
src/opendlp/
├── domain/              # Unchanged (plain Python)
│   ├── users.py
│   ├── assembly.py
│   └── ...
├── adapters/            # Enhanced for async
│   ├── database.py      # Async SQLAlchemy mapping
│   └── repositories.py  # Async repository implementations
├── service_layer/       # Enhanced for async
│   ├── handlers.py      # Async service handlers
│   ├── unit_of_work.py  # Async UoW
│   └── tasks.py         # Background tasks (Taskiq)
├── entrypoints/
│   ├── litestar/        # New Litestar-specific code
│   │   ├── app.py       # Application factory
│   │   ├── config.py    # Litestar configuration
│   │   ├── controllers/ # Route controllers
│   │   │   ├── main.py
│   │   │   ├── auth.py
│   │   │   ├── admin.py
│   │   │   ├── profile.py
│   │   │   └── gsheets.py
│   │   ├── dependencies.py  # Dependency providers
│   │   ├── guards.py        # Authorization guards
│   │   ├── middleware.py    # Custom middleware
│   │   ├── exceptions.py    # Exception handlers
│   │   ├── dto.py           # Data Transfer Objects
│   │   └── auth.py          # Authentication config
│   ├── cli/             # Unchanged (Click commands)
│   └── tasks/           # New Taskiq tasks
└── config.py            # Pydantic Settings
```

---

## Phase-by-Phase Migration

### Phase 1: Async SQLAlchemy (Week 1-2)

#### 1.1 Convert to AsyncEngine and AsyncSession

**File:** `src/opendlp/adapters/database.py`

**OLD:**
```python
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine)
```

**NEW:**
```python
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

engine = create_async_engine(
    DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://"),
    echo=False,
    pool_size=10,
    max_overflow=20,
)
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)
```

**Key Changes:**
- `create_engine` → `create_async_engine`
- `sessionmaker` → `async_sessionmaker`
- Database URL must use async driver: `postgresql+asyncpg://`
- All repository methods become `async`

---

#### 1.2 Async Repository Pattern

**OLD:**
```python
class UserRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, user_id: UUID) -> User | None:
        return self.session.query(User).filter(orm.users.c.id == user_id).first()

    def add(self, user: User) -> None:
        self.session.add(user)
```

**NEW:**
```python
class AsyncUserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(self, user_id: UUID) -> User | None:
        result = await self.session.execute(
            select(User).filter(orm.users.c.id == user_id)
        )
        return result.scalar_one_or_none()

    async def add(self, user: User) -> None:
        self.session.add(user)
        # No await needed - add is synchronous, commit is async
```

**Key Changes:**
- All query methods are `async`
- Use `session.execute()` instead of `session.query()`
- Use `await` for all database operations
- Use `select()` from SQLAlchemy 2.0 style

---

#### 1.3 Async Unit of Work

**OLD:**
```python
class UnitOfWork:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    def __enter__(self):
        self.session = self.session_factory()
        self.users = UserRepository(self.session)
        return self

    def commit(self):
        self.session.commit()

    def __exit__(self, *args):
        self.session.close()
```

**NEW:**
```python
class AsyncUnitOfWork:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def __aenter__(self):
        self.session = self.session_factory()
        self.users = AsyncUserRepository(self.session)
        return self

    async def commit(self):
        await self.session.commit()

    async def rollback(self):
        await self.session.rollback()

    async def __aexit__(self, *args):
        await self.session.close()
```

**Usage:**
```python
# OLD:
with uow:
    user = uow.users.get(user_id)
    uow.commit()

# NEW:
async with uow:
    user = await uow.users.get(user_id)
    await uow.commit()
```

---

### Phase 2: Litestar Application Factory (Week 2-3)

#### 2.1 Pydantic Settings Configuration

**File:** `src/opendlp/config.py`

**OLD:**
```python
class FlaskConfig:
    DEBUG = True
    SECRET_KEY = os.getenv("SECRET_KEY")
    DATABASE_URL = get_db_uri()
```

**NEW:**
```python
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # App settings
    debug: bool = False
    secret_key: str
    environment: str = "development"

    # Database
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "opendlp"
    db_user: str = "opendlp"
    db_password: str

    # Redis
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0

    # Application
    invite_expiry_hours: int = 168
    task_timeout_hours: int = 24

    # i18n
    default_locale: str = "en"
    supported_locales: list[str] = ["en", "fr", "es"]

    @property
    def database_url(self) -> str:
        return f"postgresql+asyncpg://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}"

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

settings = Settings()
```

**Benefits:**
- Type-safe configuration
- Automatic .env loading
- Validation at startup
- Better IDE support

---

#### 2.2 Application Factory with Full Configuration

**File:** `src/opendlp/entrypoints/litestar/app.py`

```python
"""ABOUTME: Litestar application factory with full native configuration
ABOUTME: Creates ASGI app with dependency injection, authentication, and middleware"""

from litestar import Litestar
from litestar.config.cors import CORSConfig
from litestar.config.csrf import CSRFConfig
from litestar.contrib.jinja import JinjaTemplateEngine
from litestar.plugins.htmx import HTMXPlugin
from litestar.static_files import create_static_files_router
from litestar.template.config import TemplateConfig
from litestar.middleware.logging import LoggingMiddlewareConfig
from litestar.middleware.rate_limit import RateLimitConfig
from litestar.stores.redis import RedisStore

from opendlp.config import settings
from opendlp.entrypoints.litestar.auth import create_session_auth
from opendlp.entrypoints.litestar.dependencies import provide_db, provide_uow
from opendlp.entrypoints.litestar.exceptions import exception_handlers
from opendlp.entrypoints.litestar.middleware import create_middleware
from opendlp.entrypoints.litestar.controllers import register_controllers

def create_app() -> Litestar:
    """Create and configure Litestar application."""

    # Redis store for sessions and rate limiting
    redis_store = RedisStore.from_url(settings.redis_url)

    # Template configuration with i18n
    template_config = TemplateConfig(
        directory=Path(__file__).parent.parent.parent / "templates",
        engine=JinjaTemplateEngine,
        engine_callback=setup_jinja_environment,
    )

    # Static files
    static_router = create_static_files_router(
        path="/static",
        directories=[Path(__file__).parent.parent.parent / "static"],
    )

    # CSRF protection
    csrf_config = CSRFConfig(
        secret=settings.secret_key,
        cookie_name="csrftoken",
    )

    # Session auth
    session_auth = create_session_auth(redis_store)

    # CORS (if needed)
    cors_config = CORSConfig(
        allow_origins=["*"] if settings.debug else ["https://yourdomain.com"],
        allow_credentials=True,
    )

    # Rate limiting
    rate_limit_config = RateLimitConfig(
        rate_limit=("minute", 60),
        store=redis_store,
    )

    # Logging
    logging_config = LoggingMiddlewareConfig()

    # Build app
    app = Litestar(
        route_handlers=[
            *register_controllers(),
            static_router,
        ],
        dependencies={
            "db": provide_db,
            "uow": provide_uow,
        },
        plugins=[
            HTMXPlugin(),
        ],
        template_config=template_config,
        middleware=create_middleware(session_auth),
        exception_handlers=exception_handlers,
        csrf_config=csrf_config,
        cors_config=cors_config,
        logging_config=logging_config,
        debug=settings.debug,
        on_startup=[startup_tasks],
        on_shutdown=[shutdown_tasks],
    )

    return app

async def startup_tasks(app: Litestar) -> None:
    """Tasks to run on application startup."""
    app.logger.info("OpenDLP starting up")
    # Initialize database connection pool
    # Load translations
    # Start background task workers if needed

async def shutdown_tasks(app: Litestar) -> None:
    """Tasks to run on application shutdown."""
    app.logger.info("OpenDLP shutting down")
    # Close database connections
    # Clean up resources
```

---

### Phase 3: Dependency Injection (Week 3-4)

#### 3.1 Database Session Provider

**File:** `src/opendlp/entrypoints/litestar/dependencies.py`

```python
"""ABOUTME: Dependency injection providers for database, UoW, and services
ABOUTME: Provides async database sessions and repositories to route handlers"""

from collections.abc import AsyncGenerator
from typing import Annotated

from litestar.params import Dependency
from sqlalchemy.ext.asyncio import AsyncSession

from opendlp.adapters.database import AsyncSessionLocal
from opendlp.service_layer.unit_of_work import AsyncUnitOfWork

async def provide_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Provide async database session.

    Automatically commits on success, rolls back on exception.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

async def provide_uow() -> AsyncGenerator[AsyncUnitOfWork, None]:
    """Provide Unit of Work for service layer operations."""
    uow = AsyncUnitOfWork(AsyncSessionLocal)
    async with uow:
        yield uow

# Type aliases for dependency injection
AsyncDB = Annotated[AsyncSession, Dependency(provide_db)]
AsyncUOW = Annotated[AsyncUnitOfWork, Dependency(provide_uow)]
```

**Usage in controllers:**
```python
from opendlp.entrypoints.litestar.dependencies import AsyncDB, AsyncUOW

@get("/users/{user_id:uuid}")
async def get_user(self, user_id: UUID, uow: AsyncUOW) -> User:
    user = await uow.users.get(user_id)
    if not user:
        raise NotFoundException("User not found")
    return user
```

**Benefits:**
- Automatic session management
- Type-safe dependencies
- No manual `async with uow:` in handlers
- Automatic rollback on exceptions

---

#### 3.2 User Authentication Dependency

```python
from litestar.connection import ASGIConnection
from litestar.exceptions import NotAuthorizedException

async def get_current_user(request: Request) -> User:
    """Get currently authenticated user or raise exception."""
    if not request.user:
        raise NotAuthorizedException("Authentication required")
    return request.user

async def get_optional_user(request: Request) -> User | None:
    """Get currently authenticated user or None."""
    return request.user

# Type aliases
CurrentUser = Annotated[User, Dependency(get_current_user)]
OptionalUser = Annotated[User | None, Dependency(get_optional_user)]
```

**Usage:**
```python
@get("/profile")
async def view_profile(self, user: CurrentUser) -> Template:
    # user is guaranteed to be authenticated
    return Template("profile.html", context={"user": user})
```

---

### Phase 4: Guards for Authorization (Week 4)

#### 4.1 Role-Based Guards

**File:** `src/opendlp/entrypoints/litestar/guards.py`

```python
"""ABOUTME: Authorization guards for role-based access control
ABOUTME: Implements admin, global organiser, and assembly-specific permissions"""

from litestar.connection import ASGIConnection
from litestar.exceptions import PermissionDeniedException
from litestar.handlers import BaseRouteHandler

from opendlp.domain.users import GlobalRole

async def require_admin(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    """Require admin global role."""
    user = connection.user
    if not user or user.global_role != GlobalRole.ADMIN:
        raise PermissionDeniedException("Admin access required")

async def require_global_organiser(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    """Require global organiser or admin role."""
    user = connection.user
    if not user or user.global_role not in (GlobalRole.ADMIN, GlobalRole.GLOBAL_ORGANISER):
        raise PermissionDeniedException("Organiser access required")

class AssemblyGuard:
    """Guard for assembly-specific permissions."""

    def __init__(self, requires_organiser: bool = False):
        self.requires_organiser = requires_organiser

    async def __call__(
        self,
        connection: ASGIConnection,
        _: BaseRouteHandler,
    ) -> None:
        """Check assembly-level permissions."""
        user = connection.user
        if not user:
            raise PermissionDeniedException("Authentication required")

        # Extract assembly_id from path parameters
        assembly_id = connection.path_params.get("assembly_id")
        if not assembly_id:
            return  # No assembly context

        # Get UoW from dependency injection
        # Check user's role for this assembly
        async with AsyncUnitOfWork(AsyncSessionLocal) as uow:
            role = await uow.user_assembly_roles.get_role(user.id, assembly_id)
            if not role:
                raise PermissionDeniedException("No access to this assembly")

            if self.requires_organiser and role.role != AssemblyRole.ORGANISER:
                raise PermissionDeniedException("Organiser access required")
```

**Usage:**
```python
from opendlp.entrypoints.litestar.guards import require_admin, AssemblyGuard

class AdminController(Controller):
    path = "/admin"
    guards = [require_admin]  # All routes require admin

    @get("/users")
    async def list_users(self, uow: AsyncUOW) -> Template:
        users = await uow.users.list()
        return Template("admin/users.html", context={"users": users})

@get("/assembly/{assembly_id:uuid}/edit", guards=[AssemblyGuard(requires_organiser=True)])
async def edit_assembly(self, assembly_id: UUID, uow: AsyncUOW) -> Template:
    # Only organisers of this assembly can access
    ...
```

**Benefits:**
- Declarative authorization
- Composable guards
- Reusable across controllers
- Automatic permission checking

---

### Phase 5: DTOs and Validation (Week 5)

#### 5.1 Pydantic Models for API Input/Output

**File:** `src/opendlp/entrypoints/litestar/dto.py`

```python
"""ABOUTME: Data Transfer Objects using Pydantic for validation
ABOUTME: Handles API request/response serialization and validation"""

from pydantic import BaseModel, EmailStr, Field, field_validator
from uuid import UUID

class UserRegistrationDTO(BaseModel):
    """User registration input."""
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    password_confirm: str
    invite_code: str = Field(min_length=8, max_length=8)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)

    @field_validator("password_confirm")
    @classmethod
    def passwords_match(cls, v: str, info) -> str:
        if "password" in info.data and v != info.data["password"]:
            raise ValueError("Passwords do not match")
        return v

class UserLoginDTO(BaseModel):
    """User login input."""
    email: EmailStr
    password: str
    remember: bool = False

class AssemblyCreateDTO(BaseModel):
    """Assembly creation input."""
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(max_length=5000)
    target_sample_size: int = Field(gt=0, le=10000)
    # ... other fields

class UserResponseDTO(BaseModel):
    """User response output."""
    id: UUID
    email: str
    first_name: str
    last_name: str
    global_role: str
    is_active: bool

    class Config:
        from_attributes = True  # Allow ORM model conversion
```

**Usage:**
```python
from litestar import post
from litestar.params import Body

@post("/auth/register")
async def register(
    self,
    data: Annotated[UserRegistrationDTO, Body()],
    uow: AsyncUOW,
) -> Redirect:
    # data is already validated by Pydantic
    # Create user via service layer
    await services.register_user(
        uow=uow,
        email=data.email,
        password=data.password,
        invite_code=data.invite_code,
        first_name=data.first_name,
        last_name=data.last_name,
    )
    await uow.commit()
    return Redirect(path="/auth/login")
```

**Benefits:**
- Automatic validation
- Type safety
- API documentation (OpenAPI)
- Clear request/response contracts

---

#### 5.2 Hybrid Form Handling (WTForms + Pydantic)

For HTML forms, use WTForms for rendering and Pydantic for validation:

```python
from litestar import get, post
from litestar.datastructures import FormMultiDict
from wtforms import Form, StringField, PasswordField, validators

class LoginForm(Form):
    """WTForms form for rendering."""
    email = StringField("Email", [validators.DataRequired(), validators.Email()])
    password = PasswordField("Password", [validators.DataRequired()])

@get("/auth/login")
async def get_login_form(self) -> Template:
    form = LoginForm()
    return Template("auth/login.html", context={"form": form})

@post("/auth/login")
async def post_login(
    self,
    request: Request,
    data: Annotated[UserLoginDTO, Body()],
) -> Redirect:
    # Pydantic validates
    # Authenticate user
    user = await authenticate_user(data.email, data.password)
    if not user:
        # Re-render form with errors
        form = LoginForm(FormMultiDict(await request.form()))
        form.errors["email"] = ["Invalid credentials"]
        return Template("auth/login.html", context={"form": form})

    # Set session
    request.session["user_id"] = str(user.id)
    return Redirect(path="/")
```

**Alternative:** Use Pydantic exclusively and generate HTML forms manually in templates.

---

### Phase 6: Enhanced HTMX Integration (Week 5-6)

#### 6.1 HTMX Template Fragments

**Install:** `jinja2-fragments` for rendering partial templates

```python
from litestar.contrib.htmx import HTMXRequest, HTMXTemplate
from jinja2_fragments.litestar import render_block

@get("/search/users")
async def search_users(
    self,
    request: HTMXRequest,
    query: str,
    uow: AsyncUOW,
) -> Template | HTMXTemplate:
    users = await uow.users.search(query)

    # If HTMX request, return only the results fragment
    if request.htmx:
        return HTMXTemplate(
            template_name="users/search.html",
            context={"users": users},
            block_name="results",  # Render only the "results" block
        )

    # Full page render
    return Template("users/search.html", context={"users": users})
```

**Template:** `templates/users/search.html`
```html
{% extends "base.html" %}

{% block content %}
<div id="user-search">
  <input type="text"
         name="query"
         hx-get="/search/users"
         hx-trigger="keyup changed delay:300ms"
         hx-target="#results">

  {% block results %}
  <div id="results">
    {% for user in users %}
      <div class="user-card">{{ user.email }}</div>
    {% endfor %}
  </div>
  {% endblock %}
</div>
{% endblock %}
```

**Benefits:**
- Single template for full page and fragments
- No duplicate HTML
- Better maintainability

---

#### 6.2 HTMX Response Headers

```python
from litestar.contrib.htmx import (
    HTMXTemplate,
    ClientRedirect,
    HXLocation,
    TriggerEvent,
    PushUrl,
)

@post("/assembly/{assembly_id:uuid}/delete")
async def delete_assembly(
    self,
    assembly_id: UUID,
    uow: AsyncUOW,
) -> ClientRedirect:
    await uow.assemblies.delete(assembly_id)
    await uow.commit()

    # Redirect client without page reload
    return ClientRedirect(path="/assemblies")

@post("/task/{task_id:uuid}/start")
async def start_task(
    self,
    task_id: UUID,
    uow: AsyncUOW,
) -> HTMXTemplate:
    # Start background task
    task = await start_background_task(task_id)

    # Return template with trigger event
    return HTMXTemplate(
        template_name="tasks/status.html",
        context={"task": task},
        trigger_event=TriggerEvent(name="taskStarted", params={"taskId": str(task_id)}),
    )
```

**Benefits:**
- Type-safe HTMX responses
- Better IDE support
- Cleaner code than manual header manipulation

---

### Phase 7: Background Tasks with Taskiq (Week 6-7)

#### 7.1 Replace Celery with Taskiq

**Why Taskiq:**
- Native async support (Celery is sync-only)
- Better type hints
- Simpler API
- Litestar integration

**File:** `src/opendlp/entrypoints/tasks/broker.py`

```python
"""ABOUTME: Taskiq broker configuration for async background tasks
ABOUTME: Replaces Celery with native async task queue"""

from taskiq import TaskiqScheduler
from taskiq_redis import RedisAsyncResultBackend, RedisScheduleSource, ListQueueBroker

from opendlp.config import settings

# Redis broker
broker = ListQueueBroker(url=settings.redis_url)

# Result backend
result_backend = RedisAsyncResultBackend(settings.redis_url)
broker = broker.with_result_backend(result_backend)

# Scheduler for periodic tasks
scheduler = TaskiqScheduler(
    broker=broker,
    sources=[RedisScheduleSource(settings.redis_url)],
)
```

**File:** `src/opendlp/entrypoints/tasks/selection.py`

```python
"""ABOUTME: Background tasks for stratified selection and Google Sheets operations
ABOUTME: Async task definitions using Taskiq"""

from taskiq import TaskiqDepends

from opendlp.entrypoints.tasks.broker import broker
from opendlp.service_layer.unit_of_work import AsyncUnitOfWork
from opendlp.adapters.database import AsyncSessionLocal

@broker.task
async def run_stratified_selection(
    assembly_id: str,
    uow: AsyncUnitOfWork = TaskiqDepends(),
) -> dict:
    """Run stratified selection for an assembly."""
    async with uow:
        assembly = await uow.assemblies.get(UUID(assembly_id))
        registrants = await uow.registrants.list_by_assembly(UUID(assembly_id))

        # Run selection algorithm
        selected = stratified_selection(registrants, assembly.strata)

        # Save results
        await uow.selections.save(assembly_id, selected)
        await uow.commit()

    return {"selected_count": len(selected)}

@broker.task(schedule=[{"cron": "0 0 * * *"}])  # Daily at midnight
async def cleanup_expired_invites() -> int:
    """Periodic task to clean up expired invites."""
    async with AsyncUnitOfWork(AsyncSessionLocal) as uow:
        count = await uow.invites.delete_expired()
        await uow.commit()
    return count
```

**Usage in controllers:**
```python
@post("/assembly/{assembly_id:uuid}/select")
async def start_selection(
    self,
    assembly_id: UUID,
    background_tasks: BackgroundTasks,
) -> HTMXTemplate:
    # Queue background task
    task = await run_stratified_selection.kiq(str(assembly_id))

    return HTMXTemplate(
        template_name="assembly/selection_started.html",
        context={"task_id": task.task_id},
    )

@get("/task/{task_id}/status")
async def task_status(self, task_id: str) -> dict:
    result = await run_stratified_selection.get_result(task_id)
    return {
        "status": result.status,
        "result": result.return_value if result.is_ready else None,
    }
```

**Benefits:**
- Native async
- Better type hints
- Simpler than Celery
- Built-in scheduling

**Migration Note:** For complex distributed task workflows, you may want to keep Celery. Taskiq is best for simpler async tasks.

---

### Phase 8: Internationalization (Week 7)

#### 8.1 Babel Integration with Dependency Injection

**File:** `src/opendlp/entrypoints/litestar/i18n.py`

```python
"""ABOUTME: Internationalization support using Babel and dependency injection
ABOUTME: Provides gettext functions to templates and route handlers"""

from typing import Annotated
from babel import Locale
from babel.support import Translations
from litestar.params import Dependency

from opendlp.config import settings

# Load all translations at startup
translations_cache: dict[str, Translations] = {}

def load_translations() -> None:
    """Load all translations into memory."""
    for locale in settings.supported_locales:
        trans = Translations.load("translations", [locale])
        translations_cache[locale] = trans

async def get_locale_from_request(request: Request) -> str:
    """Determine user's locale from session or headers."""
    # Check session first
    if "locale" in request.session:
        return request.session["locale"]

    # Parse Accept-Language header
    accept = request.headers.get("Accept-Language", "")
    if accept:
        locale = Locale.parse(accept.split(",")[0].split(";")[0].strip())
        if locale.language in settings.supported_locales:
            return locale.language

    return settings.default_locale

async def provide_gettext(request: Request) -> callable:
    """Provide gettext function for current request locale."""
    locale = await get_locale_from_request(request)
    trans = translations_cache.get(locale, translations_cache[settings.default_locale])
    return trans.gettext

# Dependency type alias
GetText = Annotated[callable, Dependency(provide_gettext)]
```

**Usage in controllers:**
```python
@get("/")
async def index(self, _: GetText) -> Template:
    message = _("Welcome to OpenDLP")
    return Template("index.html", context={"message": message})
```

**Usage in templates:**
```python
# Add gettext to template globals
def setup_jinja_environment(engine: JinjaTemplateEngine) -> None:
    env = engine.engine
    env.globals["_"] = lambda msg: msg  # Placeholder, overridden per-request
    env.globals["_l"] = lambda msg: msg  # Lazy gettext
```

**Alternative:** Use middleware to inject gettext into request state:

```python
class I18nMiddleware:
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            request = Request(scope)
            locale = await get_locale_from_request(request)
            trans = translations_cache[locale]
            scope["state"]["gettext"] = trans.gettext
        await self.app(scope, receive, send)

# Access in templates via request.state.gettext
```

---

### Phase 9: Controllers (Week 8-10)

#### 9.1 Main Controller Example

**File:** `src/opendlp/entrypoints/litestar/controllers/main.py`

```python
"""ABOUTME: Main application controllers for dashboard, assemblies, and registrants
ABOUTME: Handles primary user-facing routes with full async and dependency injection"""

from typing import Annotated
from uuid import UUID

from litestar import Controller, get, post
from litestar.contrib.htmx import HTMXRequest, HTMXTemplate
from litestar.response import Template, Redirect
from litestar.params import Body

from opendlp.entrypoints.litestar.dependencies import AsyncUOW, CurrentUser, GetText
from opendlp.entrypoints.litestar.dto import AssemblyCreateDTO
from opendlp.domain.users import User

class MainController(Controller):
    """Main application routes."""

    path = "/"

    @get("/")
    async def index(
        self,
        request: HTMXRequest,
        user: CurrentUser,
        uow: AsyncUOW,
        _: GetText,
    ) -> Template:
        """Dashboard view."""
        assemblies = await uow.assemblies.list_for_user(user.id)

        return Template(
            template_name="main/index.html",
            context={
                "user": user,
                "assemblies": assemblies,
                "welcome_message": _("Welcome to OpenDLP"),
            },
        )

    @get("/assemblies")
    async def list_assemblies(
        self,
        user: CurrentUser,
        uow: AsyncUOW,
    ) -> Template:
        """List all assemblies user has access to."""
        assemblies = await uow.assemblies.list_for_user(user.id)
        return Template(
            "assemblies/list.html",
            context={"assemblies": assemblies},
        )

    @get("/assemblies/create")
    async def get_create_assembly(self, _: GetText) -> Template:
        """Show assembly creation form."""
        return Template(
            "assemblies/create.html",
            context={"title": _("Create New Assembly")},
        )

    @post("/assemblies/create")
    async def post_create_assembly(
        self,
        user: CurrentUser,
        data: Annotated[AssemblyCreateDTO, Body()],
        uow: AsyncUOW,
    ) -> Redirect:
        """Create new assembly."""
        # Create via service layer
        assembly = await services.create_assembly(
            uow=uow,
            creator=user,
            name=data.name,
            description=data.description,
            target_sample_size=data.target_sample_size,
        )
        await uow.commit()

        return Redirect(path=f"/assemblies/{assembly.id}")

    @get("/assemblies/{assembly_id:uuid}")
    async def view_assembly(
        self,
        assembly_id: UUID,
        user: CurrentUser,
        uow: AsyncUOW,
    ) -> Template:
        """View assembly details."""
        assembly = await uow.assemblies.get(assembly_id)
        if not assembly:
            raise NotFoundException("Assembly not found")

        # Check permissions
        role = await uow.user_assembly_roles.get_role(user.id, assembly_id)
        if not role:
            raise PermissionDeniedException("No access to this assembly")

        registrants = await uow.registrants.list_by_assembly(assembly_id)

        return Template(
            "assemblies/view.html",
            context={
                "assembly": assembly,
                "registrants": registrants,
                "user_role": role,
            },
        )

    @get("/search/users", sync_to_thread=False)
    async def search_users(
        self,
        request: HTMXRequest,
        query: str,
        uow: AsyncUOW,
    ) -> Template | HTMXTemplate:
        """Search users (HTMX endpoint)."""
        users = await uow.users.search(query)

        if request.htmx:
            return HTMXTemplate(
                template_name="users/search.html",
                context={"users": users},
                block_name="results",
            )

        return Template("users/search.html", context={"users": users})
```

**Key Patterns:**
- Type-safe dependency injection
- Async throughout
- HTMX support built-in
- Guards can be added at controller or route level
- Clean separation of concerns

---

#### 9.2 Auth Controller Example

**File:** `src/opendlp/entrypoints/litestar/controllers/auth.py`

```python
"""ABOUTME: Authentication controllers for login, logout, and registration
ABOUTME: Handles user authentication flows with session management"""

from typing import Annotated

from litestar import Controller, get, post
from litestar.response import Template, Redirect
from litestar.params import Body
from litestar.exceptions import PermissionDeniedException

from opendlp.entrypoints.litestar.dependencies import AsyncUOW, OptionalUser
from opendlp.entrypoints.litestar.dto import UserLoginDTO, UserRegistrationDTO
from opendlp.service_layer import services

class AuthController(Controller):
    """Authentication routes."""

    path = "/auth"
    exclude_from_auth = True  # Allow unauthenticated access

    @get("/login")
    async def get_login(self, request: Request) -> Template | Redirect:
        """Show login form."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        return Template("auth/login.html")

    @post("/login")
    async def post_login(
        self,
        request: Request,
        data: Annotated[UserLoginDTO, Body()],
        uow: AsyncUOW,
    ) -> Redirect | Template:
        """Process login."""
        user = await services.authenticate_user(
            uow=uow,
            email=data.email,
            password=data.password,
        )

        if not user:
            return Template(
                "auth/login.html",
                context={"error": "Invalid email or password"},
            )

        # Set session
        request.session["user_id"] = str(user.id)

        return Redirect(path="/")

    @get("/logout")
    async def logout(self, request: Request) -> Redirect:
        """Logout user."""
        request.clear_session()
        return Redirect(path="/")

    @get("/register")
    async def get_register(self) -> Template:
        """Show registration form."""
        return Template("auth/register.html")

    @post("/register")
    async def post_register(
        self,
        data: Annotated[UserRegistrationDTO, Body()],
        uow: AsyncUOW,
    ) -> Redirect | Template:
        """Process registration."""
        try:
            await services.register_user(
                uow=uow,
                email=data.email,
                password=data.password,
                invite_code=data.invite_code,
                first_name=data.first_name,
                last_name=data.last_name,
            )
            await uow.commit()

            return Redirect(path="/auth/login")

        except ValueError as e:
            return Template(
                "auth/register.html",
                context={"error": str(e)},
            )
```

---

### Phase 10: Testing (Week 11-12)

#### 10.1 Async Test Fixtures

```python
import pytest
from litestar.testing import AsyncTestClient

from opendlp.entrypoints.litestar.app import create_app

@pytest.fixture
async def app():
    """Create test app."""
    return create_app()

@pytest.fixture
async def client(app):
    """Create async test client."""
    async with AsyncTestClient(app=app) as client:
        yield client

@pytest.fixture
async def async_uow():
    """Create test Unit of Work."""
    uow = AsyncUnitOfWork(AsyncSessionLocal)
    async with uow:
        yield uow
        await uow.rollback()
```

#### 10.2 Test Example

```python
@pytest.mark.asyncio
async def test_user_registration(client: AsyncTestClient):
    """Test user registration flow."""
    response = await client.post(
        "/auth/register",
        json={
            "email": "test@example.com",
            "password": "password123",  # pragma: allowlist secret
            "password_confirm": "password123",  # pragma: allowlist secret
            "invite_code": "ABC12345",
            "first_name": "Test",
            "last_name": "User",
        },
    )

    assert response.status_code == 307  # Redirect
    assert response.headers["Location"] == "/auth/login"
```

---

## Migration Timeline

### Week 1-2: Async SQLAlchemy
- Convert to AsyncEngine and AsyncSession
- Update repositories to async
- Update Unit of Work to async
- Test database operations

### Week 2-3: Litestar App Factory
- Create Pydantic settings
- Build app factory
- Configure plugins and middleware
- Set up static files and templates

### Week 3-4: Dependency Injection
- Create dependency providers
- Set up session injection
- Configure UoW injection
- Test dependency injection

### Week 4: Authorization Guards
- Implement role-based guards
- Create assembly permission guards
- Test guard behavior

### Week 5: DTOs and Validation
- Create Pydantic DTOs for all endpoints
- Update form handling
- Add validation

### Week 5-6: HTMX Integration
- Install jinja2-fragments
- Update HTMX endpoints
- Test template fragments

### Week 6-7: Background Tasks
- Set up Taskiq
- Migrate Celery tasks
- Test background jobs

### Week 7: Internationalization
- Set up Babel
- Create gettext providers
- Update templates

### Week 8-10: Controllers
- Migrate main routes
- Migrate auth routes
- Migrate admin routes
- Migrate profile routes
- Migrate gsheets routes

### Week 11-12: Testing
- Update unit tests
- Update integration tests
- Update BDD tests
- Manual testing

### Week 13: Deployment
- Update Docker configuration
- Test production deployment
- Monitor and fix issues

**Total: 13 weeks (3+ months)**

---

## Risk Assessment

### High Risk
1. **Async Migration**: Converting entire codebase to async
   - **Mitigation:** Start with database layer, test thoroughly
   - **Mitigation:** Use pytest-asyncio for testing

2. **Dependency Injection Learning Curve**: Team familiarity
   - **Mitigation:** Good documentation and examples
   - **Mitigation:** Start simple, add complexity gradually

3. **Taskiq vs Celery**: New background task system
   - **Mitigation:** Consider keeping Celery for complex workflows
   - **Mitigation:** Taskiq for simple async tasks only

### Medium Risk
1. **Testing Updates**: All tests need async updates
   - **Mitigation:** Update tests incrementally
   - **Mitigation:** Use async test utilities

2. **i18n Complexity**: Custom Babel integration
   - **Mitigation:** Create reusable patterns
   - **Mitigation:** Comprehensive template testing

3. **Form Handling**: Hybrid WTForms/Pydantic approach
   - **Mitigation:** Choose one strategy and stick to it
   - **Mitigation:** Document patterns clearly

---

## Benefits of Full Approach

1. **Modern Architecture**: Fully async, type-safe, ASGI
2. **Better Performance**: Async database, concurrent requests
3. **Type Safety**: Pydantic validation, better IDE support
4. **Cleaner Code**: Dependency injection, guards
5. **Better HTMX**: Native support, template fragments
6. **Maintainability**: Clear patterns, separation of concerns
7. **Scalability**: Async throughout, better resource usage

---

## Drawbacks of Full Approach

1. **Higher Complexity**: More concepts to learn
2. **Longer Timeline**: More code to migrate
3. **Breaking Changes**: Significant architectural changes
4. **Team Training**: Learning curve for async/DI patterns
5. **Testing Overhead**: All tests need updating

---

## Recommendation

For Doctor Chewie's consideration:

- **If you need production quickly:** Use minimal approach
- **If you want long-term modernization:** Use full approach
- **Hybrid option:** Start with minimal, migrate to full incrementally

The full approach is more future-proof but requires significant investment. The minimal approach gets you to Litestar faster but leaves optimization opportunities on the table.

---

## Next Steps

1. Review both plans with team
2. Choose approach based on timeline and goals
3. Set up development branch
4. Begin Phase 1 of chosen plan
5. Regular checkpoints and retrospectives

---

## References

- [Litestar Documentation](https://docs.litestar.dev/latest/)
- [Litestar HTMX Integration](https://docs.litestar.dev/latest/usage/htmx.html)
- [Litestar Session Auth](https://docs.litestar.dev/latest/reference/security/session_auth.html)
- [Litestar Dependency Injection](https://docs.litestar.dev/latest/usage/dependency-injection.html)
- [SQLAlchemy Async](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)
- [Taskiq Documentation](https://taskiq-python.github.io/)
- [Taskiq-Litestar Integration](https://github.com/taskiq-python/taskiq-litestar)
- [Pydantic Documentation](https://docs.pydantic.dev/)
- [jinja2-fragments](https://github.com/sponsfreixes/jinja2-fragments)
