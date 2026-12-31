"""ABOUTME: Fails a test in which a request or a task changed a project and left nothing in its activity log
ABOUTME: Holds the list of writes that are deliberately not logged, each with its reason"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from flask import has_request_context
from sqlalchemy import event
from sqlalchemy.engine import Engine

from opendlp.domain.activity_events import ActivityEvent
from opendlp.domain.activity_log import ActorKind
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork, SqlAlchemyUnitOfWork
from tests.fakes import FakeUnitOfWork

#: The tables that hold a project, and the FakeUnitOfWork repositories over them.
#: Left out: selection_run_records and respondent_email_send_records, which are
#: logs themselves (a selection's own entries come from run_activity).
PROJECT_TABLES = {
    "assemblies": "assemblies",
    "user_assembly_roles": "user_assembly_roles",
    "selection_settings": "",
    "assembly_gsheets": "assembly_gsheets",
    "assembly_csv": "",
    "assembly_export_gsheets": "assembly_export_gsheets",
    "target_categories": "target_categories",
    "invited_addresses": "invited_addresses",
    "address_check_settings": "",
    "respondents": "respondents",
    "respondent_field_definitions": "respondent_field_definitions",
    "registration_content_blocks": "registration_content_blocks",
    "respondent_field_mapping_entries": "respondent_field_mapping_entries",
    "registration_pages": "registration_pages",
    "registration_page_html_sources": "registration_page_html_sources",
    "registration_images": "registration_images",
    "registration_documents": "registration_documents",
    "email_templates": "email_templates",
}

#: Columns whose change says nothing a person did: an UPDATE of these alone is not logged.
QUIET_COLUMNS = {
    "*": {"updated_at"},
    # When the questions last changed, for the "form is behind" warning.
    "assemblies": {"questions_updated_at"},
    # The import has an entry of its own.
    "assembly_csv": {"last_import_filename", "last_import_timestamp"},
    # What the sheet is called, read back by each run of the automatic export.
    "assembly_export_gsheets": {"spreadsheet_title", "worksheet_url"},
}

#: Tables whose rows are first made, with their defaults, by someone looking at a page.
MADE_ON_FIRST_USE = {"selection_settings", "assembly_csv"}

_WRITE = re.compile(r"\s*(INSERT INTO|UPDATE|DELETE FROM)\s+\"?(\w+)")
_ASSIGNMENTS = re.compile(r"\sSET\s+(.*?)(?:\s+(?:FROM|WHERE)\s|$)", re.DOTALL)


def table_written(statement: str) -> str:
    """The project table this SQL changes in a way the log should tell of, or "" if there is none."""
    match = _WRITE.match(statement)
    if match is None:
        return ""
    verb, table = match.groups()
    if table not in PROJECT_TABLES or (verb == "INSERT INTO" and table in MADE_ON_FIRST_USE):
        return ""
    if verb == "UPDATE":
        assignments = _ASSIGNMENTS.search(statement)
        columns = set(re.findall(r"(?:^|,\s*)\"?(\w+)\"?\s*=", assignments.group(1) if assignments else ""))
        if columns <= QUIET_COLUMNS["*"] | QUIET_COLUMNS.get(table, set()):
            return ""
    return str(table)


class ActivityGuard:
    """Watches the UnitOfWork of every request and task, and remembers the changes nobody logged."""

    def __init__(self) -> None:
        self.unlogged: list[str] = []
        self._rewritten: set[str] = set()
        self._open: list[tuple[AbstractUnitOfWork, set[str]]] = []

    def failure_message(self) -> str:
        return "\n".join([
            "A project was changed with nothing in its activity log:",
            *(f"  {change}" for change in self.unlogged),
            "If the app made the change, record an ActivityEvent.",
            "If the test made it while setting up data, use SqlAlchemyUnitOfWork(session_factory), not bootstrap().",
            'See "If the check fails" in docs/activity-log.md.',
        ])

    def expect_unchanged(self, table: str) -> None:
        """For a test that saves what is already there: the SQL cannot tell that from a change."""
        self._rewritten.add(table)

    def opened(self, uow: AbstractUnitOfWork) -> None:
        self._open.append((uow, set()))

    def ran(self, statement: str) -> None:
        if self._open and (table := table_written(statement)):
            self._open[-1][1].add(table)

    def rolled_back(self) -> None:
        if self._open:
            self._open[-1][1].clear()

    def closed(self, *, kept: bool) -> None:
        uow, tables = self._open.pop()
        if kept:
            self.check(uow, tables)

    def check(self, uow: AbstractUnitOfWork, tables: set[str]) -> None:
        tables = tables - self._rewritten
        if not tables or any(isinstance(event, ActivityEvent) for event in uow.events):
            return
        # What the public does at a registration page is deliberately not logged.
        if uow.actor is not None and uow.actor.kind is ActorKind.PUBLIC:
            return
        self.unlogged.append(f"{', '.join(sorted(tables))} changed, with only {uow.events} recorded")


def _fingerprint(uow: FakeUnitOfWork) -> dict[str, dict[int, str]]:
    """What every project repository holds, to tell whether a request changed it."""
    return {
        name: {id(item): _reading(item, name) for item in getattr(uow.store, name)._items}
        for name in PROJECT_TABLES.values()
        if name
    }


def _reading(item: Any, name: str) -> str:
    quiet = QUIET_COLUMNS["*"] | QUIET_COLUMNS.get(name, set()) | {"_sa_instance_state"}
    # Made on first use, and changed only by services with real-database tests.
    quiet = quiet | {"csv", "selection_settings"}
    return repr({key: value for key, value in vars(item).items() if key not in quiet})


@contextmanager
def _watching_the_database(guard: ActivityGuard) -> Iterator[None]:
    build, enter = SqlAlchemyUnitOfWork.__init__, SqlAlchemyUnitOfWork.__enter__
    leave, rollback = SqlAlchemyUnitOfWork.__exit__, SqlAlchemyUnitOfWork.rollback

    def build_watched(self: Any, session_factory: Any, event_handlers: Any = None) -> None:
        build(self, session_factory, event_handlers=event_handlers)
        self.from_entrypoint = event_handlers is not None

    def enter_watched(self: Any) -> Any:
        entered = enter(self)
        if getattr(self, "from_entrypoint", False):
            guard.opened(self)
        return entered

    def leave_watched(self: Any, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        kept = False
        try:
            leave(self, exc_type, exc_val, exc_tb)
            kept = True
        finally:
            if getattr(self, "from_entrypoint", False):
                guard.closed(kept=kept)

    def rollback_watched(self: Any) -> None:
        rollback(self)
        if getattr(self, "from_entrypoint", False):
            guard.rolled_back()

    def ran(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        guard.ran(statement)

    event.listen(Engine, "before_cursor_execute", ran)
    try:
        with (
            patch.object(SqlAlchemyUnitOfWork, "__init__", build_watched),
            patch.object(SqlAlchemyUnitOfWork, "__enter__", enter_watched),
            patch.object(SqlAlchemyUnitOfWork, "__exit__", leave_watched),
            patch.object(SqlAlchemyUnitOfWork, "rollback", rollback_watched),
        ):
            yield
    finally:
        event.remove(Engine, "before_cursor_execute", ran)


@contextmanager
def _watching_fakes(guard: ActivityGuard) -> Iterator[None]:
    enter, leave = FakeUnitOfWork.__enter__, FakeUnitOfWork.__exit__
    before: dict[int, dict[str, dict[int, str]]] = {}

    def enter_watched(self: FakeUnitOfWork) -> Any:
        entered = enter(self)
        if has_request_context() and self.actor is not None:
            before[id(self)] = _fingerprint(self)
        return entered

    def leave_watched(self: FakeUnitOfWork, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        old = before.pop(id(self), None)
        if old is not None and exc_type is None:
            new = _fingerprint(self)
            guard.check(self, {name for name in new if new[name] != old[name]})
        leave(self, exc_type, exc_val, exc_tb)

    with (
        patch.object(FakeUnitOfWork, "__enter__", enter_watched),
        patch.object(FakeUnitOfWork, "__exit__", leave_watched),
    ):
        yield


@contextmanager
def watching_for_unlogged_changes() -> Iterator[ActivityGuard]:
    """Watch every UnitOfWork that an entrypoint makes while the block runs.

    On the database that is one built with its event handlers, as ``bootstrap``
    does and a test's own does not. On fakes it is one opened inside a request
    with an actor, which a test's own has not.
    """
    guard = ActivityGuard()
    with _watching_the_database(guard), _watching_fakes(guard):
        yield guard
