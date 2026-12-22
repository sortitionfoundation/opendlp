"""ABOUTME: Helpers for testing activity events: every event class, a sample of each, and what a UnitOfWork recorded
ABOUTME: The tests that must hold for every kind of activity are written over these"""

import dataclasses
import types
import typing
import uuid
from collections.abc import Mapping
from enum import Enum
from typing import Any

from opendlp.domain import activity_events
from opendlp.domain.activity_events import ActivityEvent
from opendlp.domain.activity_log import ActivityLogEntry, Actor
from opendlp.domain.events import Event

EVENT_CLASSES: list[type[ActivityEvent]] = [
    value
    for value in vars(activity_events).values()
    if isinstance(value, type) and issubclass(value, ActivityEvent) and value is not ActivityEvent
]


def sample_event(event_class: type[ActivityEvent]) -> ActivityEvent:
    """An event of this class, with something plausible in each field."""
    hints = typing.get_type_hints(event_class)
    return event_class(**{field.name: _sample(hints[field.name]) for field in dataclasses.fields(event_class)})


def _sample(hint: Any) -> Any:
    origin = typing.get_origin(hint)
    if origin in (types.UnionType, typing.Union):
        return _sample(typing.get_args(hint)[0])
    if origin is tuple:
        return (_sample(typing.get_args(hint)[0]),)
    if origin is Mapping:
        return {}
    if isinstance(hint, type) and issubclass(hint, Enum):
        return next(iter(hint))
    return {uuid.UUID: uuid.uuid4(), str: "something", int: 2, bool: True}[hint]


def entry_for(event: ActivityEvent, actor: Actor) -> ActivityLogEntry:
    """The log entry the event handler would write for this event."""
    return ActivityLogEntry(
        assembly_id=event.assembly_id,
        activity_type=event.activity_type,
        actor=actor,
        subject_id=event.subject_id,
        details=event.activity_details(),
        personal_data=event.personal_data,
    )


def was_recorded(uow: Any, event_class: type[Event], assembly_id: uuid.UUID) -> bool:
    """Whether an event of this class, or of one that extends it, was recorded for the assembly."""
    return any(event.assembly_id == assembly_id for event in recorded(uow, event_class))


def recorded(uow: Any, event_class: type[Event] = ActivityEvent) -> list[Any]:
    """The events of this class, or of one that extends it, recorded on the UnitOfWork since it was opened."""
    return [event for event in uow.events if isinstance(event, event_class)]
