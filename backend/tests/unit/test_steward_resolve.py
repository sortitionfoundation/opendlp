"""ABOUTME: Unit tests for resolving a steward CloneSpec against source targets
ABOUTME: Copy, drop with re-normalising, renames, new categories, re-sizing for the seat count, and each refusal"""

import uuid

import pytest

from opendlp.domain.targets import TargetCategory, TargetValue, min_max_for_percentage
from opendlp.service_layer.steward.clone_spec import SpecError, parse_clone_spec
from opendlp.service_layer.steward.resolve import diff_text, resolve, to_edits

SOURCE = uuid.uuid4()
OTHER = uuid.uuid4()


def _category(assembly_id, name, values, comment="", source_url=""):
    return TargetCategory(
        assembly_id=assembly_id,
        name=name,
        comment=comment,
        source_url=source_url,
        values=[
            TargetValue(value=v, min=lo, max=hi, percentage_target=pct, comment=f"{v} note")
            for v, pct, lo, hi in values
        ],
    )


# Sized for a 30-seat assembly.
SOURCES = {
    SOURCE: [
        _category(SOURCE, "Age", [("18-34", 30, 9, 10), ("35-64", 50, 15, 16), ("65+", 20, 6, 7)], comment="ONS 2021"),
        _category(SOURCE, "District", [("Northgate", 50, 15, 16), ("Southbank", 30, 9, 10), ("Hillside", 20, 6, 7)]),
        # Typed by hand: no percentages, only min and max.
        _category(SOURCE, "Tenure", [("Owner", None, 10, 12), ("Renter", None, 18, 20)]),
    ],
    OTHER: [_category(OTHER, "Age", [("18-44", 60, 18, 19), ("45+", 40, 12, 13)])],
}


def read_targets(assembly_id):
    return SOURCES[assembly_id]


def _resolve(categories, seats=60, notes=""):
    spec = parse_clone_spec({
        "target": {"title": "Riverside 2027", "number_to_select": seats},
        "categories": categories,
        "notes": notes,
    })
    return spec, resolve(spec, read_targets)


def _copy(category, assembly_id=SOURCE, **extra):
    return {"from": {"assembly_id": str(assembly_id), "category": category}, **extra}


def _rows(resolved_category):
    return [(v.value, v.percentage, v.min, v.max) for v in resolved_category.values]


def _refusal(categories) -> str:
    with pytest.raises(SpecError) as caught:
        _resolve(categories)
    return str(caught.value)


class TestCopy:
    def test_copies_values_percentages_and_comments(self):
        _, [age] = _resolve([_copy("age")], seats=30)

        assert age.name == "Age"
        assert age.comment == "ONS 2021"
        assert age.origin == f"copied from assembly {SOURCE} / 'Age'"
        assert _rows(age) == [("18-34", 30.0, 9, 10), ("35-64", 50.0, 15, 16), ("65+", 20.0, 6, 7)]
        assert [v.comment for v in age.values] == ["18-34 note", "35-64 note", "65+ note"]
        assert all(v.note == "" for v in age.values)

    def test_resizes_min_max_from_30_to_60_seats(self):
        _, [age] = _resolve([_copy("Age")], seats=60)

        for value, source_pct in zip(age.values, (30, 50, 20), strict=True):
            assert (value.min, value.max) == min_max_for_percentage(source_pct, 60)
        assert age.values[1].note == "min/max 15/16 -> 30/31 for 60 seats"

    def test_derives_percentages_from_min_max_when_none_are_stated(self):
        _, [tenure] = _resolve([_copy("Tenure")])

        assert [v.percentage for v in tenure.values] == [36.7, 63.3]
        assert [(v.min, v.max) for v in tenure.values] == [
            min_max_for_percentage(36.7, 60),
            min_max_for_percentage(63.3, 60),
        ]

    def test_comment_replaces_the_source_comment(self):
        _, [age] = _resolve([_copy("Age", comment="")])

        assert age.comment == ""


class TestDropAndRename:
    def test_drop_renormalises_the_rest_to_100(self):
        _, [district] = _resolve([_copy("District", drop_values=["hillside"])])

        assert _rows(district) == [
            ("Northgate", 62.5, *min_max_for_percentage(62.5, 60)),
            ("Southbank", 37.5, *min_max_for_percentage(37.5, 60)),
        ]
        assert district.notes == ["dropped ['hillside'] (20%); remaining values scaled x1.250"]

    def test_renames_a_value_and_the_category(self):
        _, [age] = _resolve([_copy("Age", rename_values={"65+": "65 and over"}, rename_category="Age band")])

        assert age.name == "Age band"
        assert [v.value for v in age.values] == ["18-34", "35-64", "65 and over"]
        assert age.values[2].note.startswith("renamed from '65+'; min/max 6/7 -> ")

    def test_refuses_to_drop_a_value_the_source_lacks(self):
        assert _refusal([_copy("Age", drop_values=["16-17"])]) == (
            "'Age' has no value '16-17' to drop or rename (it has: 18-34, 35-64, 65+)"
        )

    def test_refuses_to_drop_every_value(self):
        assert _refusal([_copy("Tenure", drop_values=["Owner", "Renter"])]) == "every value of 'Tenure' was dropped"


class TestNewCategory:
    def test_min_max_are_computed_for_the_seat_count(self):
        values = [{"value": "Owner", "percentage": 62}, {"value": "Renter", "percentage": 38}]

        _, [tenure] = _resolve([{"new": {"name": "Housing", "values": values}}])

        assert tenure.origin == "new"
        assert _rows(tenure) == [
            ("Owner", 62.0, *min_max_for_percentage(62, 60)),
            ("Renter", 38.0, *min_max_for_percentage(38, 60)),
        ]
        assert {v.note for v in tenure.values} == {"new"}


class TestRefusals:
    def test_not_an_assembly_id(self):
        assert _refusal([_copy("Age", assembly_id="Bristol")]) == "'Bristol' is not an assembly id"

    def test_unknown_category_lists_what_the_source_has(self):
        assert (
            _refusal([_copy("Gender")]) == f"assembly {SOURCE} has no target 'Gender' (it has: Age, District, Tenure)"
        )

    def test_two_categories_with_the_same_name(self):
        assert _refusal([_copy("Age"), _copy("Age", assembly_id=OTHER)]) == (
            "resulting assembly would have two targets named ['age']; use rename_category"
        )

    def test_renaming_one_of_them_resolves_the_clash(self):
        _, resolved = _resolve([_copy("Age"), _copy("Age", assembly_id=OTHER, rename_category="Age (wide bands)")])

        assert [c.name for c in resolved] == ["Age", "Age (wide bands)"]


class TestDiffAndEdits:
    def test_diff_lists_every_value_with_its_origin_and_notes(self):
        spec, resolved = _resolve([_copy("District", drop_values=["Hillside"])], notes="Hillside is outside the area.")

        text = diff_text(spec, resolved)

        assert text.splitlines()[0] == "New assembly: Riverside 2027 - 60 seats"
        assert f"District  (copied from assembly {SOURCE} / 'District')" in text
        assert "  ! dropped ['hillside'] (20%); remaining values scaled x1.250" in text
        assert "Northgate" in text
        assert not any(line.strip().startswith("Hillside") for line in text.splitlines())
        assert text.endswith("Notes: Hillside is outside the area.")

    def test_to_edits_is_a_save_all_targets_payload_of_new_categories(self):
        _, resolved = _resolve([_copy("Age"), _copy("District", drop_values=["Hillside"])])

        edits = to_edits(resolved)

        assert [(e.category_id, e.name, e.sort_order, e.form_id) for e in edits] == [
            (None, "Age", 0, "c0"),
            (None, "District", 1, "c1"),
        ]
        assert [(v.value, v.percentage, v.form_id) for v in edits[1].values] == [
            ("Northgate", 62.5, "c1v0"),
            ("Southbank", 37.5, "c1v1"),
        ]
        assert all(v.min is None and v.max is None for e in edits for v in e.values)
