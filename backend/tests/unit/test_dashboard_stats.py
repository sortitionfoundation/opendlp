"""ABOUTME: Unit tests for the pure parts of the dashboard report derivation.
ABOUTME: Category matching, row arithmetic and the percentage fallback, with no database."""

import uuid

import pytest

from opendlp.domain.respondents import matching_attribute_column
from opendlp.domain.targets import TargetCategory, TargetValue, percentages_from_minmax
from opendlp.domain.value_objects import RespondentStatus
from opendlp.service_layer.dashboard_stats import (
    CategoryValueRow,
    DashboardCategory,
    DashboardReport,
    _build_category,
    _value_row,
    build_dashboard_table,
)


class _StubRespondentRepository:
    def __init__(self, by_status=None, available=None):
        self._by_status = by_status or {}
        self._available = available or {}
        self.queried_attributes: list[str] = []

    def get_attribute_value_counts_by_status(self, assembly_id, attribute_name):
        self.queried_attributes.append(attribute_name)
        return self._by_status

    def get_attribute_value_available_counts(self, assembly_id, attribute_name, *, address_check):
        return self._available


class _StubUnitOfWork:
    def __init__(self, respondents):
        self.respondents = respondents


def _category(*values: TargetValue) -> TargetCategory:
    return TargetCategory(assembly_id=uuid.uuid4(), name="Gender", values=list(values))


class TestMatchingAnAttributeColumn:
    def test_matches_an_exact_name(self):
        assert matching_attribute_column("Gender", ["age", "Gender"]) == "Gender"

    def test_matches_loosely_across_case_and_punctuation(self):
        assert matching_attribute_column("Age Range", ["age_range"]) == "age_range"
        assert matching_attribute_column("age-range", ["AgeRange"]) == "AgeRange"

    def test_returns_empty_when_nothing_matches(self):
        assert matching_attribute_column("Gender", ["age", "postcode"]) == ""

    def test_returns_empty_when_there_are_no_columns(self):
        assert matching_attribute_column("Gender", []) == ""


class TestTheValueRow:
    def test_pool_count_is_pool_selected_and_confirmed(self):
        """Withdrawn respondents are no longer part of the pool a target is measured against."""
        row = _value_row(
            TargetValue(value="Male", min=0, max=10),
            target_pct=50.0,
            by_status={
                RespondentStatus.POOL: 5,
                RespondentStatus.SELECTED: 2,
                RespondentStatus.CONFIRMED: 1,
                RespondentStatus.WITHDRAWN: 4,
            },
            available_count=5,
        )

        assert row.pool_count == 8

    def test_selected_count_includes_the_confirmed(self):
        row = _value_row(
            TargetValue(value="Male", min=0, max=10),
            target_pct=50.0,
            by_status={RespondentStatus.SELECTED: 2, RespondentStatus.CONFIRMED: 3},
            available_count=0,
        )

        assert row.selected_count == 5
        assert row.confirmed_count == 3

    def test_shortfall_is_measured_over_the_available_count(self):
        """Not over pool_count: a selection run can only draw on who is available."""
        row = _value_row(
            TargetValue(value="Male", min=10, max=12),
            target_pct=50.0,
            by_status={RespondentStatus.POOL: 9, RespondentStatus.CONFIRMED: 6},
            available_count=4,
        )

        assert row.pool_count == 15
        assert row.shortfall == 6
        assert row.meetable is False

    def test_a_met_target_has_no_shortfall(self):
        row = _value_row(
            TargetValue(value="Male", min=3, max=5),
            target_pct=50.0,
            by_status={RespondentStatus.POOL: 4},
            available_count=4,
        )

        assert row.shortfall == 0
        assert row.meetable is True

    def test_a_surplus_never_gives_a_negative_shortfall(self):
        row = _value_row(
            TargetValue(value="Male", min=2, max=4),
            target_pct=50.0,
            by_status={RespondentStatus.POOL: 40},
            available_count=40,
        )

        assert row.shortfall == 0

    def test_a_value_nobody_holds_is_all_zeros(self):
        row = _value_row(TargetValue(value="Male", min=0, max=4), target_pct=50.0, by_status={}, available_count=0)

        assert (row.pool_count, row.available_count, row.selected_count, row.confirmed_count) == (0, 0, 0, 0)


class TestBuildingACategory:
    def _uow(self, **kwargs):
        return _StubUnitOfWork(_StubRespondentRepository(**kwargs))

    def test_the_stored_percentage_is_the_population_share_not_the_target(self):
        """The population share never bleeds into target_pct - the two are kept
        apart because they deliberately differ when a group is over-sampled."""
        category = _category(
            TargetValue(value="Male", min=1, max=1, percentage_target=40.0),
            TargetValue(value="Female", min=1, max=1, percentage_target=60.0),
        )

        result = _build_category(self._uow(), uuid.uuid4(), category, ["gender"], False)

        assert [row.population_pct for row in result.rows] == [40.0, 60.0]
        assert [row.target_pct for row in result.rows] == [50.0, 50.0]

    def test_the_target_share_is_what_the_band_implies(self):
        category = _category(
            TargetValue(value="Male", min=1, max=3),
            TargetValue(value="Female", min=3, max=5),
        )

        result = _build_category(self._uow(), uuid.uuid4(), category, ["gender"], False)

        # (1 + 3) and (3 + 5) out of 12
        assert [row.target_pct for row in result.rows] == [pytest.approx(33.3), pytest.approx(66.7)]

    def test_a_value_without_a_stored_percentage_has_no_population_share(self):
        """None, not the band share - a silent fallback was the confusion the
        population/target split removed."""
        category = _category(
            TargetValue(value="Male", min=1, max=1, percentage_target=90.0),
            TargetValue(value="Female", min=1, max=1),
        )

        result = _build_category(self._uow(), uuid.uuid4(), category, ["gender"], False)

        assert [row.population_pct for row in result.rows] == [90.0, None]
        assert [row.target_pct for row in result.rows] == [50.0, 50.0]

    def test_counts_respondents_holding_a_value_the_targets_do_not_declare(self):
        category = _category(TargetValue(value="Male", min=0, max=10))
        uow = self._uow(
            by_status={
                "Male": {RespondentStatus.POOL: 3},
                "Non-binary": {RespondentStatus.POOL: 2, RespondentStatus.CONFIRMED: 1},
            },
        )

        result = _build_category(uow, uuid.uuid4(), category, ["gender"], False)

        assert result.rows[0].pool_count == 3
        assert result.unmatched_count == 3

    def test_withdrawn_respondents_do_not_count_as_unmatched(self):
        """Unmatched counts the same population as pool_count, so the two are comparable."""
        category = _category(TargetValue(value="Male", min=0, max=10))
        uow = self._uow(by_status={"Other": {RespondentStatus.WITHDRAWN: 5}})

        assert _build_category(uow, uuid.uuid4(), category, ["gender"], False).unmatched_count == 0

    def test_a_category_matching_no_attribute_keeps_its_values_at_zero(self):
        """The targets are still set - there is just nothing to measure them against."""
        category = _category(TargetValue(value="Male", min=4, max=6))
        uow = self._uow(by_status={"Male": {RespondentStatus.POOL: 99}})

        result = _build_category(uow, uuid.uuid4(), category, ["postcode"], False)

        assert uow.respondents.queried_attributes == []
        assert result.rows[0].pool_count == 0
        assert result.rows[0].shortfall == 4
        assert result.unmatched_count == 0

    def test_a_category_with_no_values_has_no_rows(self):
        assert _build_category(self._uow(), uuid.uuid4(), _category(), ["gender"], False).rows == []


class TestThePercentageHelper:
    def test_identical_bands_split_evenly(self):
        assert percentages_from_minmax([(1, 1), (1, 1)]) == [50.0, 50.0]

    def test_all_zero_bands_give_all_zeros_rather_than_dividing_by_zero(self):
        assert percentages_from_minmax([(0, 0), (0, 0)]) == [0.0, 0.0]

    def test_an_empty_set_gives_no_percentages(self):
        assert percentages_from_minmax([]) == []


def _table_row(value: str, pool_count: int, **kwargs) -> CategoryValueRow:
    defaults = {
        "target_min": 5,
        "target_max": 7,
        "population_pct": None,
        "target_pct": 50.0,
        "available_count": pool_count,
        "selected_count": 0,
        "confirmed_count": 0,
        "shortfall": 0,
        "meetable": True,
    }
    defaults.update(kwargs)
    return CategoryValueRow(value=value, pool_count=pool_count, **defaults)


def _report(*categories: DashboardCategory) -> DashboardReport:
    return DashboardReport(
        assembly_id="a-1",
        assembly_title="An Assembly",
        number_to_select=30,
        pool_size=sum(row.pool_count for c in categories for row in c.rows),
        categories=list(categories),
        unmet_targets=[],
    )


class TestBuildingTheExportTable:
    def _gender(self, **kwargs) -> DashboardCategory:
        return DashboardCategory(
            name="Gender",
            rows=[_table_row("Male", 6), _table_row("Female", 14)],
            **kwargs,
        )

    def test_has_one_row_per_target_value(self):
        table = build_dashboard_table(_report(self._gender()))

        assert [row[1] for row in table.rows] == ["Male", "Female"]

    def test_every_row_is_as_wide_as_the_headers(self):
        """write_sheet takes a table of uniform width."""
        table = build_dashboard_table(_report(self._gender(unmatched_count=2)))

        assert all(len(row) == len(table.headers) for row in table.rows)

    def test_names_the_category_on_every_row(self):
        """Flat rather than blocked, so the sheet can be sorted and filtered."""
        table = build_dashboard_table(
            _report(self._gender(), DashboardCategory(name="Age", rows=[_table_row("60+", 3)]))
        )

        assert [row[0] for row in table.rows] == ["Gender", "Gender", "Age"]

    def test_percentages_are_computed_over_the_category(self):
        table = build_dashboard_table(_report(self._gender()))

        # 6 and 14 of 20
        assert [row[6] for row in table.rows] == ["30.0", "70.0"]

    def test_an_empty_category_gives_zero_percentages_not_a_divide_by_zero(self):
        table = build_dashboard_table(_report(DashboardCategory(name="Gender", rows=[_table_row("Male", 0)])))

        assert table.rows[0][6] == "0.0"

    def test_unmatched_respondents_get_their_own_row(self):
        table = build_dashboard_table(_report(self._gender(unmatched_count=4)))

        unmatched = table.rows[-1]
        assert unmatched[0] == "Gender"
        assert unmatched[1] == "Not in targets"
        assert unmatched[5] == "4"
        # No target band applies to a value the targets do not declare.
        assert unmatched[2] == ""

    def test_a_category_with_nothing_unmatched_gets_no_extra_row(self):
        assert len(build_dashboard_table(_report(self._gender())).rows) == 2

    def test_an_assembly_with_no_targets_still_has_headers(self):
        table = build_dashboard_table(_report())

        assert table.rows == []
        assert table.headers[:2] == ["Target", "Value"]
