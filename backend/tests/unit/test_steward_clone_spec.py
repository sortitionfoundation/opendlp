"""ABOUTME: Unit tests for the steward's CloneSpec parser and its hand-written JSON schema
ABOUTME: Every rule reports a "field.path: message" problem, all problems at once, and the schema agrees with the parser"""

import copy

import jsonschema
import pytest

from opendlp.service_layer.steward.clone_spec import (
    CLONE_SPEC_EXAMPLE,
    CLONE_SPEC_SCHEMA,
    SpecError,
    clone_spec_to_dict,
    parse_clone_spec,
)

SOURCE = "00000000-0000-0000-0000-000000000001"


def _spec(**overrides):
    spec = {
        "target": {"title": "Riverside 2027", "number_to_select": 60},
        "categories": [{"from": {"assembly_id": SOURCE, "category": "Age"}}],
    }
    spec.update(overrides)
    return spec


def _problems(data) -> list[str]:
    with pytest.raises(SpecError) as caught:
        parse_clone_spec(data)
    return caught.value.problems


def _new(values, name="Housing tenure"):
    return {"new": {"name": name, "values": values}}


class TestParsesAValidSpec:
    def test_the_documented_example(self):
        spec = parse_clone_spec(CLONE_SPEC_EXAMPLE)

        assert spec.target.title == "Riverside 2027"
        assert spec.target.number_to_select == 60
        assert spec.target.mode == "new_assembly"
        assert len(spec.categories) == 4
        assert spec.categories[1].drop_values == ["16-17"]
        assert spec.categories[1].rename_values == {"65+": "65 and over"}
        assert spec.categories[2].comment == "Hillside is outside the new area."
        assert spec.categories[0].comment is None
        assert spec.categories[3].new is not None
        assert [v.percentage for v in spec.categories[3].new.values] == [62.0, 38.0]

    def test_round_trips_through_its_dict(self):
        spec = parse_clone_spec(CLONE_SPEC_EXAMPLE)

        assert parse_clone_spec(clone_spec_to_dict(spec)) == spec

    def test_new_percentages_within_one_point_of_100_are_accepted(self):
        values = [{"value": name, "percentage": 33.3} for name in ("Owner", "Renter", "Other")]

        spec = parse_clone_spec(_spec(categories=[_new(values)]))

        assert spec.categories[0].new is not None


class TestReportsEachRule:
    def test_not_an_object(self):
        assert _problems([]) == ["must be an object"]

    def test_target_and_categories_are_required(self):
        assert _problems({}) == ["target: is required", "categories: is required"]

    def test_empty_title(self):
        assert _problems(_spec(target={"title": "  ", "number_to_select": 60})) == ["target.title: must not be empty"]

    @pytest.mark.parametrize(
        ("seats", "message"),
        [
            (0, "must be greater than 0"),
            (-5, "must be greater than 0"),
            (60.5, "must be a whole number"),
            ("60", "must be a whole number"),
            (True, "must be a whole number"),
        ],
    )
    def test_number_to_select(self, seats, message):
        problems = _problems(_spec(target={"title": "T", "number_to_select": seats}))

        assert problems == [f"target.number_to_select: {message}"]

    def test_unknown_target_mode(self):
        problems = _problems(_spec(target={"title": "T", "number_to_select": 60, "mode": "existing_project"}))

        assert problems == ["target.mode: must be one of ['new_assembly']"]

    def test_categories_must_not_be_empty(self):
        assert _problems(_spec(categories=[])) == ["categories: needs at least one category"]

    def test_neither_from_nor_new(self):
        assert _problems(_spec(categories=[{"rename_category": "X"}])) == [
            "categories.0: a category is either copied ('from') or created ('new'), exactly one"
        ]

    def test_both_from_and_new(self):
        category = {"from": {"assembly_id": SOURCE, "category": "Age"}, **_new([{"value": "A", "percentage": 100}])}

        assert "categories.0: a category is either copied ('from') or created ('new'), exactly one" in _problems(
            _spec(categories=[category])
        )

    @pytest.mark.parametrize("percentage", [-1, 100.5])
    def test_percentage_out_of_range(self, percentage):
        problems = _problems(_spec(categories=[_new([{"value": "A", "percentage": percentage}])]))

        assert problems == ["categories.0.new.values.0.percentage: must be between 0 and 100"]

    def test_percentage_must_be_a_number(self):
        problems = _problems(_spec(categories=[_new([{"value": "A", "percentage": "50"}])]))

        assert problems == ["categories.0.new.values.0.percentage: must be a number"]

    def test_new_category_must_sum_to_100(self):
        values = [{"value": "Owner", "percentage": 40}, {"value": "Renter", "percentage": 30}]

        assert _problems(_spec(categories=[_new(values)])) == [
            "categories.0.new: percentages of new category 'Housing tenure' sum to 70, not 100"
        ]

    def test_new_category_must_not_repeat_a_value(self):
        values = [{"value": "Owner", "percentage": 50}, {"value": "owner ", "percentage": 50}]

        assert _problems(_spec(categories=[_new(values)])) == [
            "categories.0.new: new category 'Housing tenure' repeats a value"
        ]

    def test_new_category_needs_values(self):
        assert _problems(_spec(categories=[_new([])])) == ["categories.0.new.values: needs at least one value"]

    def test_drop_and_rename_only_apply_to_copies(self):
        category = {**_new([{"value": "A", "percentage": 100}]), "drop_values": ["A"]}

        assert _problems(_spec(categories=[category])) == [
            "categories.0: drop_values/rename_values apply to copied categories only"
        ]

    def test_a_value_cannot_be_dropped_and_renamed(self):
        category = {
            "from": {"assembly_id": SOURCE, "category": "Age"},
            "drop_values": ["16-17"],
            "rename_values": {"16-17": "Under 18"},
        }

        assert _problems(_spec(categories=[category])) == ["categories.0: values both dropped and renamed: ['16-17']"]

    def test_source_fields_are_required(self):
        assert _problems(_spec(categories=[{"from": {}}])) == [
            "categories.0.from.assembly_id: is required",
            "categories.0.from.category: is required",
        ]

    def test_types_are_checked(self):
        category = {"from": {"assembly_id": 7, "category": "Age"}, "drop_values": "16-17", "rename_values": []}

        assert _problems(_spec(categories=[category], notes=5)) == [
            "notes: must be a string",
            "categories.0.from.assembly_id: must be a string",
            "categories.0.drop_values: must be a list of strings",
            "categories.0.rename_values: must be an object mapping old names to new ones",
        ]

    def test_unknown_fields_are_named(self):
        category = {"from": {"assembly_id": SOURCE, "category": "Age"}, "drop": ["16-17"]}

        assert _problems(_spec(categories=[category])) == ["categories.0.drop: unknown field"]

    def test_every_problem_is_reported_at_once(self):
        problems = _problems({
            "target": {"title": "", "number_to_select": 0},
            "categories": [_new([{"value": "A", "percentage": 120}]), {"rename_category": "X"}],
        })

        assert problems == [
            "target.title: must not be empty",
            "target.number_to_select: must be greater than 0",
            "categories.0.new.values.0.percentage: must be between 0 and 100",
            "categories.1: a category is either copied ('from') or created ('new'), exactly one",
        ]


class TestSchemaParity:
    """The hand-written schema and the parser must agree on the documented cases."""

    def test_schema_is_a_valid_json_schema(self):
        jsonschema.Draft202012Validator.check_schema(CLONE_SPEC_SCHEMA)

    def test_schema_accepts_the_example(self):
        jsonschema.validate(CLONE_SPEC_EXAMPLE, CLONE_SPEC_SCHEMA)

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda s: s["target"].update(number_to_select=0),
            lambda s: s["target"].update(title=""),
            lambda s: s.update(categories=[]),
            lambda s: s["categories"][3]["new"]["values"][0].update(percentage=101),
            lambda s: s["categories"][0].update(surprise=True),
            lambda s: s.pop("target"),
        ],
        ids=["no-seats", "empty-title", "no-categories", "percentage-over-100", "unknown-field", "no-target"],
    )
    def test_schema_and_parser_both_reject(self, mutate):
        bad = copy.deepcopy(CLONE_SPEC_EXAMPLE)
        mutate(bad)

        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, CLONE_SPEC_SCHEMA)
        with pytest.raises(SpecError):
            parse_clone_spec(bad)
