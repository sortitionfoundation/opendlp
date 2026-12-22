"""ABOUTME: Unit tests for the address check's settings, switch, per-respondent check and whole-pool recheck
ABOUTME: Runs against the in-memory unit of work; every address is made up"""

import uuid
from datetime import date

import pytest

from opendlp.domain import events
from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
)
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.respondent_derivation import AgeBracket, AgeBracketRule, output_options
from opendlp.domain.respondent_field_schema import ChoiceOption, DerivationType, FieldType
from opendlp.domain.value_objects import (
    AssemblyRole,
    DataSource,
    RespondentAction,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.service_layer.address_check_service import (
    AddressCheckError,
    address_check_counts,
    address_check_is_on,
    apply_address_check,
    disable_address_check,
    enable_address_check,
    get_address_check_overview,
    load_address_check_context,
    load_address_check_context_for_batch,
    questions_used_by_address_check,
    recheck_pool,
    set_address_check_questions,
)
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    FieldDefinitionConflictError,
    InsufficientPermissions,
    ProjectArchived,
)
from opendlp.service_layer.respondent_field_schema_service import add_field, delete_field
from tests.fakes.activity import was_recorded
from tests.unit.address_check_helpers import (
    add_admin,
    add_invited,
    add_member,
    add_project,
    add_question,
    add_respondent,
    configure,
)


class TestSetQuestions:
    def test_saves_the_questions_and_does_not_recheck_while_off(self, uow):
        user, assembly = add_admin(uow), add_project(uow)

        report = set_address_check_questions(uow, user.id, assembly.id, " postcode ", ["line1", "", "line2"])

        assert report is None
        assert assembly.address_check.postcode_field_key == "postcode"
        assert assembly.address_check.address_line_field_keys == ["line1", "line2"]
        assert assembly.address_check.enabled is False
        assert not was_recorded(uow, events.RespondentsChanged, assembly.id)

    @pytest.mark.parametrize(
        ("postcode_key", "line_keys", "message"),
        [
            ("", ["line1"], "holds the postcode"),
            ("postcode", [], "at least one"),
            ("postcode", ["line1", "postcode"], "cannot also be a line"),
            ("postcode", ["line1", "line1"], "only be chosen once"),
            ("postcode", ["nosuch"], "not one of this project's questions"),
            ("nosuch", ["line1"], "not one of this project's questions"),
        ],
    )
    def test_refuses_questions_that_do_not_fit(self, uow, postcode_key, line_keys, message):
        user, assembly = add_admin(uow), add_project(uow)
        with pytest.raises(AddressCheckError, match=message):
            set_address_check_questions(uow, user.id, assembly.id, postcode_key, line_keys)
        assert assembly.address_check is None

    @pytest.mark.parametrize("field_type", [FieldType.BOOL, FieldType.BOOL_OR_NONE])
    def test_refuses_a_checkbox(self, uow, field_type):
        user, assembly = add_admin(uow), add_project(uow)
        add_question(uow, assembly, "agrees", field_type=field_type)
        with pytest.raises(AddressCheckError, match="checkbox"):
            set_address_check_questions(uow, user.id, assembly.id, "postcode", ["agrees"])

    def test_refuses_a_computed_question(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        rule = AgeBracketRule(as_of_date=date(2026, 5, 13), brackets=(AgeBracket(16, "16+"),))
        add_question(
            uow,
            assembly,
            "age_band",
            field_type=FieldType.CHOICE_RADIO,
            options=output_options(rule),
            is_derived=True,
            derived_from=["line1"],
            derivation_type=DerivationType.AGE_BRACKET,
            derivation_config=rule.to_config(),
        )
        with pytest.raises(AddressCheckError, match="worked out from other answers"):
            set_address_check_questions(uow, user.id, assembly.id, "postcode", ["age_band"])

    @pytest.mark.parametrize("field_type", [FieldType.CHOICE_DROPDOWN, FieldType.INTEGER, FieldType.LONGTEXT])
    def test_other_kinds_of_question_are_allowed(self, uow, field_type):
        user, assembly = add_admin(uow), add_project(uow)
        options = [ChoiceOption(value="Anytown")] if field_type is FieldType.CHOICE_DROPDOWN else None
        add_question(uow, assembly, "extra", field_type=field_type, options=options)
        set_address_check_questions(uow, user.id, assembly.id, "postcode", ["line1", "extra"])
        assert assembly.address_check.address_line_field_keys == ["line1", "extra"]

    def test_while_on_everyone_is_rechecked_and_decisions_kept(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_question(uow, assembly, "street")
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        decided = add_respondent(uow, assembly, "", address_check_decision=AddressCheckDecision.OK)
        decided.attributes["street"] = "99 Nowhere"
        mover = add_respondent(uow, assembly, "")
        mover.attributes["street"] = "12 High Street"

        report = set_address_check_questions(uow, user.id, assembly.id, "postcode", ["street"])

        assert report.total == 2
        assert mover.address_check_calc is AddressCheckCalc.OK
        assert decided.address_check_decision is AddressCheckDecision.OK
        assert decided.address_check_calc is AddressCheckCalc.CHECK

    def test_needs_the_manage_permission(self, uow):
        assembly = add_project(uow)
        caller = add_member(uow, assembly, AssemblyRole.CONFIRMATION_CALLER)
        with pytest.raises(InsufficientPermissions):
            set_address_check_questions(uow, caller.id, assembly.id, "postcode", ["line1"])

    def test_refused_on_an_archived_project(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        assembly.archive()
        with pytest.raises(ProjectArchived):
            set_address_check_questions(uow, user.id, assembly.id, "postcode", ["line1"])


class TestTheSwitch:
    def test_cannot_be_switched_on_before_the_questions_are_chosen(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        add_invited(uow, assembly, "12 HIGH STREET")
        with pytest.raises(AddressCheckError, match="questions"):
            enable_address_check(uow, user.id, assembly.id)
        assert address_check_is_on(uow, assembly.id) is False

    def test_cannot_be_switched_on_with_no_invited_addresses(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly)
        with pytest.raises(AddressCheckError, match="Upload the invited addresses"):
            enable_address_check(uow, user.id, assembly.id)

    def test_cannot_be_switched_on_for_a_google_sheet_project(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly)
        add_invited(uow, assembly, "12 HIGH STREET")
        assembly.data_source = DataSource.GSHEET
        with pytest.raises(AddressCheckError, match="Google Sheet"):
            enable_address_check(uow, user.id, assembly.id)

    def test_switching_on_checks_everyone(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly)
        add_invited(uow, assembly, "12 HIGH STREET")
        match = add_respondent(uow, assembly, "12 High St")
        stranger = add_respondent(uow, assembly, "99 Nowhere Lane", postcode="QQ1 1QQ")

        report = enable_address_check(uow, user.id, assembly.id)

        assert address_check_is_on(uow, assembly.id) is True
        assert (report.total, report.ok, report.check, report.changed, report.newly_check) == (2, 1, 1, 2, 1)
        assert match.address_check is AddressCheckState.OK
        assert stranger.address_check is AddressCheckState.CHECK
        assert stranger.address_check_reason is AddressCheckReason.POSTCODE_NOT_ON_LIST
        assert was_recorded(uow, events.RespondentsChanged, assembly.id)

    def test_switching_off_keeps_everything(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(uow, assembly, "12 High St")
        enable_address_check(uow, user.id, assembly.id)
        uow.events.clear()

        disable_address_check(uow, user.id, assembly.id)

        assert address_check_is_on(uow, assembly.id) is False
        assert respondent.address_check_calc is AddressCheckCalc.OK
        assert assembly.address_check.is_configured()
        assert uow.invited_addresses.count_for_assembly(assembly.id) == 1
        assert was_recorded(uow, events.RespondentsChanged, assembly.id)

    def test_switching_off_when_already_off_records_nothing(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        disable_address_check(uow, user.id, assembly.id)
        assert uow.events == []

    @pytest.mark.parametrize("switch", [enable_address_check, disable_address_check])
    def test_needs_the_manage_permission(self, uow, switch):
        assembly = add_project(uow)
        reader = add_member(uow, assembly, AssemblyRole.READ_ONLY)
        with pytest.raises(InsufficientPermissions):
            switch(uow, reader.id, assembly.id)

    @pytest.mark.parametrize("switch", [enable_address_check, disable_address_check])
    def test_refused_on_an_archived_project(self, uow, switch):
        user, assembly = add_admin(uow), add_project(uow)
        assembly.archive()
        with pytest.raises(ProjectArchived):
            switch(uow, user.id, assembly.id)

    def test_is_on_is_false_for_a_project_that_does_not_exist(self, uow):
        assert address_check_is_on(uow, uuid.uuid4()) is False


class TestOverviewAndCounts:
    def test_a_project_never_set_up(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        overview = get_address_check_overview(uow, user.id, assembly.id)
        assert (overview.enabled, overview.configured, overview.address_count) == (False, False, 0)
        assert overview.counts == dict.fromkeys(AddressCheckState, 0)

    def test_a_project_in_use(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        add_respondent(uow, assembly, "x", address_check_calc=AddressCheckCalc.OK)
        add_respondent(uow, assembly, "x", address_check_calc=AddressCheckCalc.CHECK)
        add_respondent(uow, assembly, "x", address_check_decision=AddressCheckDecision.BAD)
        add_respondent(uow, assembly, "x", address_check_calc=AddressCheckCalc.CHECK, status=RespondentStatus.SELECTED)

        overview = get_address_check_overview(uow, user.id, assembly.id)

        assert (overview.enabled, overview.configured, overview.address_count) == (True, True, 1)
        assert overview.postcode_field_key == "postcode"
        assert overview.address_line_field_keys == ["line1", "line2"]
        assert overview.counts == {
            AddressCheckState.NOT_CHECKED: 0,
            AddressCheckState.OK: 1,
            AddressCheckState.CHECK: 1,
            AddressCheckState.BAD: 1,
        }

    def test_a_read_only_member_may_look(self, uow):
        assembly = add_project(uow)
        reader = add_member(uow, assembly, AssemblyRole.READ_ONLY)
        assert get_address_check_overview(uow, reader.id, assembly.id).enabled is False

    def test_someone_with_no_role_may_not(self, uow):
        assembly = add_project(uow)
        other = add_member(uow, add_project(uow), AssemblyRole.ASSEMBLY_MANAGER)
        with pytest.raises(InsufficientPermissions):
            get_address_check_overview(uow, other.id, assembly.id)

    def test_counts_are_of_the_pool_only(self, uow):
        assembly = add_project(uow)
        add_respondent(uow, assembly, "x", address_check_calc=AddressCheckCalc.CHECK)
        add_respondent(uow, assembly, "x", address_check_calc=AddressCheckCalc.CHECK, status=RespondentStatus.CONFIRMED)
        assert address_check_counts(uow, assembly.id)[AddressCheckState.CHECK] == 1


class TestQuestionsUsedAndTheDeleteGuard:
    def test_none_until_set_up(self, uow):
        assert questions_used_by_address_check(uow, add_project(uow).id) == []
        assert questions_used_by_address_check(uow, uuid.uuid4()) == []

    def test_the_postcode_and_the_lines_even_while_off(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=False)
        assert questions_used_by_address_check(uow, assembly.id) == ["postcode", "line1", "line2"]

    def test_a_question_the_check_uses_cannot_be_deleted(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly)
        line1 = uow.respondent_field_definitions.get_by_assembly_and_key(assembly.id, "line1")

        with pytest.raises(FieldDefinitionConflictError, match="used by the address check"):
            delete_field(uow, user.id, assembly.id, line1.id)
        assert uow.respondent_field_definitions.get(line1.id) is not None

    @pytest.mark.parametrize("key", ["address_check", "Address Check", "address_check_calc", "created_at"])
    def test_a_question_cannot_take_a_name_a_respondent_already_has(self, uow, key):
        """Every registration would fail afterwards: an answer under that key cannot be stored."""
        user, assembly = add_admin(uow), add_project(uow)

        with pytest.raises(FieldDefinitionConflictError, match="OpenDLP uses that name"):
            add_field(uow, user.id, assembly.id, key)
        assert uow.respondent_field_definitions.get_by_assembly_and_key(assembly.id, key) is None

    def test_a_question_that_fills_a_field_of_its_own_keeps_its_name(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        assert add_field(uow, user.id, assembly.id, "can_attend").field_key == "can_attend"

    def test_a_question_the_check_does_not_use_can_be_deleted(self, uow):
        user, assembly = add_admin(uow), add_project(uow)
        configure(assembly)
        spare = add_question(uow, assembly, "spare")

        delete_field(uow, user.id, assembly.id, spare.id)
        assert uow.respondent_field_definitions.get(spare.id) is None


class TestApplyToOneRespondent:
    def test_no_context_while_the_check_is_off(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=False)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(uow, assembly, "12 High St")

        context = load_address_check_context(uow, assembly.id)

        assert context is None
        assert apply_address_check(respondent, context) is False
        assert respondent.address_check is AddressCheckState.NOT_CHECKED

    def test_a_matching_address_is_ok_and_names_the_address(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        invited = add_invited(uow, assembly, "12 HIGH STREET", "ANYTOWN")
        respondent = add_respondent(uow, assembly, "12 High St")

        assert apply_address_check(respondent, load_address_check_context(uow, assembly.id)) is True

        assert respondent.address_check is AddressCheckState.OK
        assert respondent.address_check_matched_id == invited.id
        assert respondent.comments == []

    def test_an_address_at_another_postcode_is_never_matched(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET", postcode="ZZ9 9ZZ")
        respondent = add_respondent(uow, assembly, "12 High St")

        apply_address_check(respondent, load_address_check_context(uow, assembly.id))

        assert respondent.address_check is AddressCheckState.CHECK
        assert respondent.address_check_reason is AddressCheckReason.POSTCODE_NOT_ON_LIST

    def test_an_invited_address_with_no_postcode_is_never_matched(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET", postcode="")
        respondent = add_respondent(uow, assembly, "12 High St", postcode="")

        apply_address_check(respondent, load_address_check_context(uow, assembly.id))

        assert respondent.address_check is AddressCheckState.CHECK

    def test_another_projects_list_is_not_read(self, uow):
        assembly, other = add_project(uow), add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, other, "12 HIGH STREET")
        respondent = add_respondent(uow, assembly, "12 High St")

        apply_address_check(respondent, load_address_check_context(uow, assembly.id))

        assert respondent.address_check is AddressCheckState.CHECK

    def test_a_decision_is_left_alone_when_the_address_was_not_edited(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(uow, assembly, "99 High St", address_check_decision=AddressCheckDecision.OK)

        apply_address_check(respondent, load_address_check_context(uow, assembly.id))

        assert respondent.address_check is AddressCheckState.OK
        assert respondent.comments == []

    def test_an_edit_to_the_address_clears_the_decision_with_a_comment(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        editor = uuid.uuid4()
        respondent = add_respondent(uow, assembly, "99 High St", address_check_decision=AddressCheckDecision.OK)

        apply_address_check(respondent, load_address_check_context(uow, assembly.id), address_edited_by=editor)

        assert respondent.address_check is AddressCheckState.CHECK
        (comment,) = respondent.comments
        assert (comment.action, comment.author_id) == (RespondentAction.ADDRESS_CHECK, editor)
        assert comment.text == "Address check: OK → CHECK. Decision cleared: the address was edited"

    def test_the_batch_context_gives_the_same_answers_from_one_query(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        add_invited(uow, assembly, "15 VICTORIA ROAD", postcode="ZZ9 9ZZ")
        here = add_respondent(uow, assembly, "12 High St")
        there = add_respondent(uow, assembly, "15 Victoria Rd", postcode="zz99zz")
        nowhere = add_respondent(uow, assembly, "1 Lost Lane", postcode="QQ1 1QQ")

        context = load_address_check_context_for_batch(uow, assembly.id, ["AB1 2CD", "zz99zz", "QQ1 1QQ"])
        for respondent in (here, there, nowhere):
            apply_address_check(respondent, context)

        assert [r.address_check for r in (here, there, nowhere)] == [
            AddressCheckState.OK,
            AddressCheckState.OK,
            AddressCheckState.CHECK,
        ]

    def test_the_batch_context_is_none_while_off(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=False)
        assert load_address_check_context_for_batch(uow, assembly.id, ["AB1 2CD"]) is None


class TestRecheckPool:
    def test_reports_nothing_while_the_check_is_off(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=False)
        respondent = add_respondent(uow, assembly, "12 High St")

        report = recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())

        assert report.total == 0
        assert respondent.address_check is AddressCheckState.NOT_CHECKED
        assert uow.events == []
        assert uow.invited_address_locks == []

    def test_holds_the_invited_addresses_to_itself_while_it_runs(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())
        assert uow.invited_address_locks[0] == (assembly.id, False)

    def test_checks_every_respondent_but_the_deleted(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        selected = add_respondent(uow, assembly, "12 High St", status=RespondentStatus.SELECTED)
        deleted = add_respondent(uow, assembly, "12 High St", status=RespondentStatus.DELETED)

        report = recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())

        assert report.total == 1
        assert selected.address_check_calc is AddressCheckCalc.OK
        assert deleted.address_check_calc is AddressCheckCalc.NOT_CHECKED

    def test_a_bad_whose_verdict_changes_to_ok_is_cleared_with_a_comment(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        invited = add_invited(uow, assembly, "12 HIGH STREET")
        uploader = uuid.uuid4()
        respondent = add_respondent(
            uow,
            assembly,
            "12 High St",
            address_check_calc=AddressCheckCalc.CHECK,
            address_check_decision=AddressCheckDecision.BAD,
        )

        report = recheck_pool(uow, assembly.id, caused_by=uploader)

        assert report.bad_decisions_cleared == 1
        assert respondent.address_check is AddressCheckState.OK
        assert respondent.address_check_decision is AddressCheckDecision.NONE
        assert respondent.address_check_matched_id == invited.id
        (comment,) = respondent.comments
        assert comment.author_id == uploader
        assert comment.text == ("Address check: BAD → OK. Decision cleared: the address now matches the invited list")

    def test_a_bad_given_to_an_address_that_matched_all_along_is_kept(self, uow):
        """Someone from a leaked link who typed a real invited address stays out."""
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(
            uow,
            assembly,
            "12 High St",
            address_check_calc=AddressCheckCalc.OK,
            address_check_decision=AddressCheckDecision.BAD,
        )

        report = recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())

        assert report.bad_decisions_cleared == 0
        assert respondent.address_check is AddressCheckState.BAD
        assert respondent.comments == []

    def test_a_bad_that_still_does_not_match_is_kept(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(
            uow,
            assembly,
            "99 Nowhere",
            address_check_calc=AddressCheckCalc.CHECK,
            address_check_decision=AddressCheckDecision.BAD,
        )
        recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())
        assert respondent.address_check is AddressCheckState.BAD

    def test_an_ok_decision_is_never_cleared(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(
            uow,
            assembly,
            "99 Nowhere",
            address_check_calc=AddressCheckCalc.OK,
            address_check_decision=AddressCheckDecision.OK,
        )

        report = recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())

        assert respondent.address_check is AddressCheckState.OK
        assert respondent.address_check_calc is AddressCheckCalc.CHECK
        assert report.newly_check == 1
        assert respondent.comments == []

    def test_a_changed_calculated_value_writes_no_comment(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        respondent = add_respondent(uow, assembly, "12 High St", address_check_calc=AddressCheckCalc.CHECK)

        report = recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())

        assert report.changed == 1
        assert respondent.comments == []

    def test_counts_completed_selections_so_the_screen_can_warn(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        for status in (SelectionRunStatus.COMPLETED, SelectionRunStatus.FAILED):
            uow.selection_run_records.add(
                SelectionRunRecord(
                    assembly_id=assembly.id,
                    task_id=uuid.uuid4(),
                    status=status,
                    task_type=SelectionTaskType.SELECT_FROM_DB,
                )
            )
        assert recheck_pool(uow, assembly.id, caused_by=uuid.uuid4()).completed_selection_runs == 1

    def test_records_that_respondents_changed(self, uow):
        assembly = add_project(uow)
        configure(assembly, enabled=True)
        add_invited(uow, assembly, "12 HIGH STREET")
        recheck_pool(uow, assembly.id, caused_by=uuid.uuid4())
        assert was_recorded(uow, events.RespondentsChanged, assembly.id)

    def test_a_project_that_does_not_exist_is_reported_as_nothing(self, uow):
        assert recheck_pool(uow, uuid.uuid4(), caused_by=uuid.uuid4()).total == 0


class TestMissingProject:
    def test_setting_questions_on_a_missing_project(self, uow):
        user = add_admin(uow)
        with pytest.raises(AssemblyNotFoundError):
            set_address_check_questions(uow, user.id, uuid.uuid4(), "postcode", ["line1"])
