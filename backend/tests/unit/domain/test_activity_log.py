"""ABOUTME: Unit tests for the activity log's domain objects
ABOUTME: Covers actors, entries, redaction and how changed values are stored"""

import json
import uuid
from datetime import UTC, date, datetime

import pytest

from opendlp.domain.activity_log import (
    MAX_LOGGED_TEXT,
    ActivityLogEntry,
    Actor,
    ActorKind,
    actor_kind_labels,
    as_json_value,
    changed_values,
    length_change,
    value_change,
)
from opendlp.domain.value_objects import AssemblyRole


class TestActor:
    def test_a_user_carries_their_id(self):
        user_id = uuid.uuid4()
        assert Actor.user(user_id) == Actor(ActorKind.USER, user_id)

    def test_the_others_carry_none(self):
        assert Actor.public().user_id is None
        assert Actor.system().user_id is None

    def test_every_kind_but_a_user_has_a_label(self):
        assert set(actor_kind_labels) == set(ActorKind) - {ActorKind.USER}


class TestActivityLogEntry:
    def test_defaults(self):
        before = datetime.now(UTC)
        entry = ActivityLogEntry(uuid.uuid4(), "project.archived", Actor.system())
        assert before <= entry.occurred_at <= datetime.now(UTC)
        assert (entry.actor_kind, entry.actor_user_id) == ("system", None)
        assert entry.details == {}
        assert not entry.is_redacted

    def test_is_personal_data_unless_told_otherwise(self):
        assert ActivityLogEntry(uuid.uuid4(), "anything", Actor.system()).personal_data is True

    def test_redacting_blanks_the_text_and_says_so(self):
        entry = ActivityLogEntry(uuid.uuid4(), "comment.added", Actor.user(uuid.uuid4()), comment_text="Jo rang")
        entry.redact()
        assert entry.comment_text == ""
        assert entry.is_redacted


class TestStoredValues:
    def test_as_json_value_can_be_dumped(self):
        value = {
            "id": uuid.uuid4(),
            "role": AssemblyRole.READ_ONLY,
            "when": date(2026, 12, 22),
            "at": datetime(2026, 12, 22, tzinfo=UTC),
            "names": ("a", "b"),
            "nested": {AssemblyRole.READ_ONLY: [uuid.uuid4()]},
            "nothing": None,
            "count": 3,
        }
        stored = as_json_value(value)
        assert json.loads(json.dumps(stored)) == stored
        assert stored["role"] == "read-only"
        assert stored["when"] == "2026-12-22"
        assert stored["names"] == ["a", "b"]

    def test_a_short_value_is_stored_old_and_new(self):
        assert value_change("Old title", "New title") == ["Old title", "New title"]
        assert value_change(20, None) == [20, None]

    @pytest.mark.parametrize(
        ("old", "new"), [("x" * (MAX_LOGGED_TEXT + 1), "short"), ("", "x" * (MAX_LOGGED_TEXT + 1))]
    )
    def test_text_over_the_limit_on_either_side_is_stored_as_lengths(self, old, new):
        assert value_change(old, new) == {"old_length": len(old), "new_length": len(new)}

    def test_text_at_the_limit_is_stored(self):
        text = "x" * MAX_LOGGED_TEXT
        assert value_change("", text) == ["", text]

    def test_content_is_always_stored_as_lengths(self):
        assert length_change("ab", "abc") == {"old_length": 2, "new_length": 3}

    def test_changed_values_leaves_out_what_stayed_the_same(self):
        assert changed_values({"title": "A", "size": 3}, {"title": "B", "size": 3}) == {"title": ["A", "B"]}
