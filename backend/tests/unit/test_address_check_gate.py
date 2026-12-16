"""ABOUTME: Unit tests for how a selection run records and reads whether the address check applies to it
ABOUTME: Covers the project switch, the per-run override, the counts stored, and the callers of the available counts"""

import uuid

import pytest

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckDecision
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.assembly_csv import AssemblyCSV
from opendlp.domain.selection_settings import SelectionSettings
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.value_objects import RespondentStatus, SelectionRunStatus, SelectionTaskType
from opendlp.service_layer import selection_run, sortition
from opendlp.service_layer.address_check_service import address_check_run_settings
from opendlp.service_layer.dashboard_stats import get_assembly_dashboard_report
from opendlp.service_layer.replacement_targets import build_replacement_plan
from tests.unit.address_check_helpers import add_admin, add_invited, add_project, add_respondent, configure

COUNTS = {"ok": 2, "waiting": 2, "bad": 1}


@pytest.fixture
def project(uow):
    """A project ready to select from, with a pool of five: two OK, one CHECK, one never checked, one BAD."""
    assembly = add_project(uow)
    assembly.csv = AssemblyCSV(assembly_id=assembly.id)
    assembly.selection_settings = SelectionSettings(assembly_id=assembly.id, check_same_address=False)
    configure(assembly, enabled=True)
    add_invited(uow, assembly, "12 HIGH STREET")
    for calc, decision in [
        (AddressCheckCalc.OK, AddressCheckDecision.NONE),
        (AddressCheckCalc.CHECK, AddressCheckDecision.OK),
        (AddressCheckCalc.CHECK, AddressCheckDecision.NONE),
        (AddressCheckCalc.NOT_CHECKED, AddressCheckDecision.NONE),
        (AddressCheckCalc.OK, AddressCheckDecision.BAD),
    ]:
        respondent = add_respondent(
            uow, assembly, "12 High St", address_check_calc=calc, address_check_decision=decision
        )
        respondent.attributes["gender"] = "Female"
    add_respondent(
        uow, assembly, "12 High St", address_check_calc=AddressCheckCalc.CHECK, status=RespondentStatus.SELECTED
    )
    return {"user": add_admin(uow), "assembly": assembly}


def _settings_used(uow, task_id):
    return uow.selection_run_records.get_by_task_id(task_id).settings_used


class TestRunSettings:
    def test_nothing_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        assert address_check_run_settings(uow, project["assembly"].id, apply=True) is None

    def test_counts_of_the_pool_when_on(self, uow, project):
        assert address_check_run_settings(uow, project["assembly"].id, apply=True) == {"applied": True, **COUNTS}

    def test_the_override_is_recorded_with_the_same_counts(self, uow, project):
        assert address_check_run_settings(uow, project["assembly"].id, apply=False) == {"applied": False, **COUNTS}


class TestStartingASelection:
    @pytest.mark.parametrize("test_selection", [False, True])
    def test_the_run_records_that_the_check_applied(self, uow, project, task_runner, test_selection):
        task_id = sortition.start_db_select_task(
            uow, project["user"].id, project["assembly"].id, test_selection, task_runner=task_runner
        )
        assert _settings_used(uow, task_id)["address_check"] == {"applied": True, **COUNTS}
        assert selection_run.run_applies_address_check(uow, task_id) is True

    def test_the_check_can_be_left_out_of_one_run(self, uow, project, task_runner):
        task_id = sortition.start_db_select_task(
            uow, project["user"].id, project["assembly"].id, task_runner=task_runner, apply_address_check=False
        )
        assert _settings_used(uow, task_id)["address_check"] == {"applied": False, **COUNTS}
        assert selection_run.run_applies_address_check(uow, task_id) is False
        assert project["assembly"].address_check.enabled is True

    def test_a_project_with_the_check_off_records_nothing(self, uow, project, task_runner):
        project["assembly"].address_check.set_enabled(False)
        task_id = sortition.start_db_select_task(
            uow, project["user"].id, project["assembly"].id, task_runner=task_runner
        )
        assert "address_check" not in _settings_used(uow, task_id)
        assert selection_run.run_applies_address_check(uow, task_id) is False

    def test_the_task_is_sent_nothing_new(self, uow, project, task_runner):
        """The worker reads the run record, so the task's signature is the same on either side of a deploy."""
        sortition.start_db_select_task(uow, project["user"].id, project["assembly"].id, task_runner=task_runner)
        assert "address_check" not in task_runner.submitted[0].kwargs
        assert "apply_address_check" not in task_runner.submitted[0].kwargs

    @pytest.mark.parametrize(("apply", "applied"), [(True, True), (False, False)])
    def test_a_replacement_selection_records_it_too(self, uow, project, task_runner, apply, applied):
        task_id = sortition.start_db_replace_task(
            uow,
            project["user"].id,
            project["assembly"].id,
            1,
            [],
            {"held_total": 1},
            task_runner=task_runner,
            apply_address_check=apply,
        )
        used = _settings_used(uow, task_id)
        assert used["address_check"] == {"applied": applied, **COUNTS}
        assert used["replacement"] == {"held_total": 1}


class TestReadingTheRunRecord:
    def test_a_run_from_before_the_address_check_does_not_apply_it(self, uow, project):
        record = SelectionRunRecord(
            assembly_id=project["assembly"].id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.PENDING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            settings_used={"id_column": "external_id"},
        )
        uow.selection_run_records.add(record)
        assert selection_run.run_applies_address_check(uow, record.task_id) is False

    def test_a_run_that_cannot_be_found_does_not_apply_it(self, uow):
        assert selection_run.run_applies_address_check(uow, uuid.uuid4()) is False


class TestAvailableCounts:
    @pytest.fixture
    def with_targets(self, uow, project):
        category = TargetCategory(assembly_id=project["assembly"].id, name="gender")
        category.add_value(TargetValue(value="Female", min=1, max=2))
        uow.target_categories.add(category)
        return project

    def _dashboard_available(self, uow, project):
        report = get_assembly_dashboard_report(uow, project["user"].id, project["assembly"].id)
        return [row.available_count for category in report.categories for row in category.rows]

    def test_the_dashboard_counts_only_ok_while_the_check_is_on(self, uow, with_targets):
        assert self._dashboard_available(uow, with_targets) == [2]

    def test_and_everyone_in_the_pool_while_it_is_off(self, uow, with_targets):
        with_targets["assembly"].address_check.set_enabled(False)
        assert self._dashboard_available(uow, with_targets) == [5]

    def test_the_replacement_plan_counts_only_ok_while_the_check_is_on(self, uow, with_targets):
        plan = build_replacement_plan(uow, with_targets["user"].id, with_targets["assembly"].id)
        assert [row.available for category in plan.categories for row in category.rows] == [2]
