"""ABOUTME: Unit tests for working out what changed between two readings of a project's targets
ABOUTME: Covers targets and values added, removed, renamed and renumbered"""

import uuid

from opendlp.domain.target_changes import read_targets, target_changes
from opendlp.domain.targets import TargetCategory, TargetValue


def _gender():
    category = TargetCategory(assembly_id=uuid.uuid4(), name="Gender")
    category.add_value(TargetValue(value="Woman", min=1, max=2))
    category.add_value(TargetValue(value="Man", min=1, max=2))
    return category


def test_nothing_changed():
    gender = _gender()
    assert target_changes(read_targets([gender]), read_targets([gender])) == {}


def test_targets_added_and_removed():
    gender = _gender()
    assert target_changes(read_targets([]), read_targets([gender])) == {"added": ["Gender"]}
    assert target_changes(read_targets([gender]), read_targets([])) == {"removed": ["Gender"]}


def test_targets_put_in_another_order():
    gender = _gender()
    age = TargetCategory(assembly_id=gender.assembly_id, name="Age", sort_order=gender.sort_order + 10)
    before = read_targets([gender, age])
    gender.sort_order = age.sort_order + 10
    assert target_changes(before, read_targets([gender, age])) == {"reordered": True}


def test_a_later_edit_does_not_reach_an_earlier_reading():
    gender = _gender()
    before = read_targets([gender])
    gender.name = "Sex"
    woman, man = gender.values
    woman.min, woman.max = 3, 4
    gender.remove_value(man.value_id)
    gender.add_value(TargetValue(value="Other", min=0, max=1))

    assert target_changes(before, read_targets([gender])) == {
        "changed": {
            "Sex": {
                "name": ["Gender", "Sex"],
                "values": {
                    "added": ["Other"],
                    "removed": ["Man"],
                    "changed": {"Woman": {"min": [1, 3], "max": [2, 4]}},
                },
            }
        }
    }
