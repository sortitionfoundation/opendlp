"""ABOUTME: Unit tests for the activity events: rules that hold for every one of them
ABOUTME: Runs over each class in opendlp.domain.activity_events, so a new one is covered as it is added"""

import dataclasses
import json
from collections import Counter

import pytest

from tests.fakes.activity import EVENT_CLASSES, sample_event


@pytest.mark.parametrize("event_class", EVENT_CLASSES, ids=lambda c: c.__name__)
class TestEveryActivityEvent:
    def test_an_event_about_one_respondent_is_personal_data(self, event_class):
        names = {field.name for field in dataclasses.fields(event_class)}
        if "respondent_id" in names:
            assert event_class.personal_data is True
            assert event_class.subject_field == "respondent_id"

    def test_the_subject_is_one_of_its_fields_and_not_repeated_in_the_details(self, event_class):
        event = sample_event(event_class)
        if event_class.subject_field:
            assert event.subject_id == getattr(event, event_class.subject_field)
        assert event_class.subject_field not in event.activity_details()
        assert "assembly_id" not in event.activity_details()

    def test_its_details_can_be_stored(self, event_class):
        json.dumps(sample_event(event_class).activity_details())


def test_no_two_events_share_an_activity_type():
    counts = Counter(event_class.activity_type for event_class in EVENT_CLASSES)
    assert [name for name, count in counts.items() if count > 1] == []
