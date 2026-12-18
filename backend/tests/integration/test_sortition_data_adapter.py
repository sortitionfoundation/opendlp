"""ABOUTME: Integration tests for OpenDLPDataAdapter
ABOUTME: Tests the data adapter that bridges OpenDLP database with sortition-algorithms library"""

import pytest
from sortition_algorithms import BadDataError
from sortition_algorithms.adapters import SelectionData
from sortition_algorithms.settings import Settings

from opendlp.adapters.sortition_data_adapter import OpenDLPDataAdapter
from opendlp.domain.assembly import Assembly
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.value_objects import RespondentStatus
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork


@pytest.fixture
def test_assembly(postgres_session):
    """Create a test assembly with number_to_select set."""
    assembly = Assembly(title="Test Assembly", question="Test?", number_to_select=30)
    postgres_session.add(assembly)
    postgres_session.commit()
    return assembly


class TestOpenDLPDataAdapter:
    def test_read_feature_data(self, postgres_session_factory, test_assembly: Assembly):
        """Test loading target categories as feature data."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Create target categories
        cat = TargetCategory(assembly_id=test_assembly.id, name="Gender", sort_order=0)
        cat.add_value(TargetValue(value="Male", min=10, max=15, min_flex=8, max_flex=18))
        cat.add_value(TargetValue(value="Female", min=10, max=15, min_flex=8, max_flex=18))

        with uow:
            uow.target_categories.add(cat)
            uow.commit()

        # Test adapter reading features
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=30)

            assert "Gender" in features
            assert "Male" in features["Gender"]
            assert "Female" in features["Gender"]
            assert features["Gender"]["Male"].min == 10
            assert features["Gender"]["Male"].max == 15
            assert features["Gender"]["Male"].min_flex == 8
            assert features["Gender"]["Male"].max_flex == 18

    def test_read_people_data(self, postgres_session_factory, test_assembly: Assembly):
        """Test loading respondents as people data."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Create respondents
        resp1 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB001",
            attributes={"Gender": "Male", "Age": "30-44"},
            eligible=True,
            can_attend=True,
        )
        resp2 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB002",
            attributes={"Gender": "Female", "Age": "16-29"},
            eligible=True,
            can_attend=True,
        )

        with uow:
            uow.respondents.add(resp1)
            uow.respondents.add(resp2)
            uow.commit()

        # Test adapter reading people
        with uow:
            # Need features to load people
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Male", min=1, max=1))
            cat.add_value(TargetValue(value="Female", min=1, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            settings = Settings(id_column="external_id", columns_to_keep=[])
            features, _ = select_data.load_features(number_to_select=2)
            people, _ = select_data.load_people(settings, features)

            assert people.count == 2
            assert set(people) == {"NB001", "NB002"}

    def test_only_eligible_respondents_loaded(self, subtests, postgres_session_factory, test_assembly: Assembly):
        """Test that only eligible respondents are loaded for selection."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Create respondents with different eligibility
        resp1 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB001",
            attributes={"Gender": "Male"},
            eligible=True,
            can_attend=True,
            selection_status=RespondentStatus.POOL,
        )
        resp2 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB002",
            attributes={"Gender": "Female"},
            eligible=False,  # Not eligible
            can_attend=True,
            selection_status=RespondentStatus.POOL,
        )
        resp3 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB003",
            attributes={"Gender": "Male"},
            eligible=True,
            can_attend=False,  # Can't attend
            selection_status=RespondentStatus.POOL,
        )
        resp4 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB004",
            attributes={"Gender": "Female"},
            eligible=True,
            can_attend=True,  # Can't attend
            selection_status=RespondentStatus.SELECTED,  # Already selected
        )

        with uow:
            uow.respondents.add(resp1)
            uow.respondents.add(resp2)
            uow.respondents.add(resp3)
            uow.respondents.add(resp4)
            uow.commit()

        # Add features
        with uow:
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Male", min=0, max=1))
            cat.add_value(TargetValue(value="Female", min=0, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        settings = Settings(id_column="external_id", columns_to_keep=[])
        with subtests.test("Default - eligible_only is True"), uow:
            # Test adapter - should only load NB001
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False, eligible_only=True)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=1)
            people, _ = select_data.load_people(settings, features)

            assert people.count == 1
            assert set(people) == {"NB001"}

        with subtests.test("All people - eligible_only is False"), uow:
            # Test adapter with eligible_only=False - should load all 4
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False, eligible_only=False)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=1)
            people, _ = select_data.load_people(settings, features)

            assert people.count == 4
            assert set(people) == {"NB001", "NB002", "NB003", "NB004"}

    def test_empty_data_sources(self, postgres_session_factory, test_assembly: Assembly):
        """Test adapter behavior with no features or people."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            # Load empty features
            features, _ = select_data.load_features(number_to_select=30)
            assert len(features) == 0

        # Add features but no people
        with uow:
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Male", min=1, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            settings = Settings(id_column="external_id", columns_to_keep=[])
            features, _ = select_data.load_features(number_to_select=1)
            with pytest.raises(BadDataError):
                select_data.load_people(settings, features)

    def test_no_eligible_respondents_gives_clear_error(self, postgres_session_factory, test_assembly: Assembly):
        """Test that when respondents exist but none are eligible, the error message is clear."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Create respondents that are explicitly NOT eligible
        resp1 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB001",
            attributes={"Gender": "Male"},
            eligible=False,
            can_attend=True,
        )
        resp2 = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB002",
            attributes={"Gender": "Female"},
            eligible=True,
            can_attend=False,
        )

        with uow:
            uow.respondents.add(resp1)
            uow.respondents.add(resp2)
            uow.commit()

        # Add features
        with uow:
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Male", min=0, max=1))
            cat.add_value(TargetValue(value="Female", min=0, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        # When we try to load people, we should get a clear error about no eligible respondents
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            settings = Settings(id_column="external_id", columns_to_keep=[])
            features, _ = select_data.load_features(number_to_select=1)
            with pytest.raises(BadDataError, match="No eligible respondents"):
                select_data.load_people(settings, features)

    def test_respondents_with_none_eligibility_are_included(self, postgres_session_factory, test_assembly: Assembly):
        """Test that respondents with eligible=None and can_attend=None are included in selection.

        These are three-way states: True means yes, False means no, None means not yet set.
        Only respondents explicitly marked as False should be excluded.
        """
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Create respondents with various eligibility states
        resp_none = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB001",
            attributes={"Gender": "Male"},
            eligible=None,
            can_attend=None,
        )
        resp_true = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB002",
            attributes={"Gender": "Female"},
            eligible=True,
            can_attend=True,
        )
        resp_false_eligible = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB003",
            attributes={"Gender": "Male"},
            eligible=False,
            can_attend=True,
        )
        resp_false_attend = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB004",
            attributes={"Gender": "Female"},
            eligible=True,
            can_attend=False,
        )

        with uow:
            uow.respondents.add(resp_none)
            uow.respondents.add(resp_true)
            uow.respondents.add(resp_false_eligible)
            uow.respondents.add(resp_false_attend)
            uow.commit()

        # Add features
        with uow:
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Male", min=0, max=1))
            cat.add_value(TargetValue(value="Female", min=0, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        # NB001 (None/None) and NB002 (True/True) should be included
        # NB003 (False/True) and NB004 (True/False) should be excluded
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            settings = Settings(id_column="external_id", columns_to_keep=[])
            features, _ = select_data.load_features(number_to_select=2)
            people, _ = select_data.load_people(settings, features)

            assert people.count == 2
            assert set(people) == {"NB001", "NB002"}

    def test_multiple_features(self, postgres_session_factory, test_assembly: Assembly):
        """Test loading multiple target categories as features."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Create multiple target categories
        cat1 = TargetCategory(assembly_id=test_assembly.id, name="Gender", sort_order=0)
        cat1.add_value(TargetValue(value="Male", min=10, max=15))
        cat1.add_value(TargetValue(value="Female", min=10, max=15))

        cat2 = TargetCategory(assembly_id=test_assembly.id, name="Age", sort_order=1)
        cat2.add_value(TargetValue(value="16-29", min=5, max=10))
        cat2.add_value(TargetValue(value="30-44", min=5, max=10))
        cat2.add_value(TargetValue(value="45-64", min=5, max=10))

        with uow:
            uow.target_categories.add(cat1)
            uow.target_categories.add(cat2)
            uow.commit()

        # Test adapter
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=30)

            assert len(features) == 2
            assert "Gender" in features
            assert "Age" in features
            assert len(features["Gender"]) == 2
            assert len(features["Age"]) == 3

    def test_mixed_flex_values_loads_successfully(self, postgres_session_factory, test_assembly: Assembly):
        """Test that categories with a mix of explicit and unset max_flex values
        load correctly. When any value has MAX_FLEX_UNSET, flex columns are omitted
        and the library recalculates safe defaults for all values."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        # Category with explicit flex (e.g. from CSV import)
        cat1 = TargetCategory(assembly_id=test_assembly.id, name="Gender", sort_order=0)
        cat1.add_value(TargetValue(value="Male", min=10, max=15, min_flex=8, max_flex=18))
        cat1.add_value(TargetValue(value="Female", min=10, max=15, min_flex=8, max_flex=18))

        # Category with unset flex (e.g. created via UI form)
        cat2 = TargetCategory(assembly_id=test_assembly.id, name="Age", sort_order=1)
        cat2.add_value(TargetValue(value="Young", min=10, max=15))
        cat2.add_value(TargetValue(value="Old", min=10, max=15))

        with uow:
            uow.target_categories.add(cat1)
            uow.target_categories.add(cat2)
            uow.commit()

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=30)

            assert "Gender" in features
            assert "Age" in features
            # All values get library-calculated defaults since flex columns are omitted
            assert features["Gender"]["Male"].max_flex >= features["Gender"]["Male"].max
            assert features["Age"]["Young"].max_flex >= features["Age"]["Young"].max

    def test_all_unset_flex_loads_successfully(self, postgres_session_factory, test_assembly: Assembly):
        """Test that categories where all values have unset max_flex load correctly."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        cat = TargetCategory(assembly_id=test_assembly.id, name="Gender", sort_order=0)
        cat.add_value(TargetValue(value="Male", min=10, max=15))
        cat.add_value(TargetValue(value="Female", min=10, max=15))

        with uow:
            uow.target_categories.add(cat)
            uow.commit()

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=30)

            assert "Gender" in features
            # Library should calculate safe max_flex defaults
            assert features["Gender"]["Male"].max_flex >= features["Gender"]["Male"].max

    def test_adapter_properties(self, postgres_session_factory, test_assembly: Assembly):
        """Test adapter property methods."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)

            assert adapter.people_data_container == "OpenDLP respondents database"
            assert adapter.already_selected_data_container == "OpenDLP already selected respondents"

    def test_eligible_only_excludes_deleted(self, postgres_session_factory, test_assembly: Assembly):
        """DELETED respondents must never enter a live selection pool."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        alive = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB-ALIVE",
            attributes={"Gender": "Female"},
            eligible=True,
            can_attend=True,
        )
        dead = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB-DEAD",
            attributes={"Gender": ""},
            selection_status=RespondentStatus.DELETED,
        )

        with uow:
            uow.respondents.add(alive)
            uow.respondents.add(dead)
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Female", min=0, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        settings = Settings(id_column="external_id", columns_to_keep=[])
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False, eligible_only=True)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=1)
            people, _ = select_data.load_people(settings, features)

            assert set(people) == {"NB-ALIVE"}

    def test_eligible_only_false_excludes_deleted(self, postgres_session_factory, test_assembly: Assembly):
        """DELETED rows must be filtered out of the adapter: the sortition
        validator would reject their blanked attribute values. Historical CSV
        generation synthesises their rows separately."""
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)

        alive = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB-ALIVE",
            attributes={"Gender": "Female"},
            eligible=True,
            can_attend=True,
        )
        dead = Respondent(
            assembly_id=test_assembly.id,
            external_id="NB-DEAD",
            attributes={"Gender": ""},
            selection_status=RespondentStatus.DELETED,
        )

        with uow:
            uow.respondents.add(alive)
            uow.respondents.add(dead)
            cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
            cat.add_value(TargetValue(value="Female", min=0, max=1))
            uow.target_categories.add(cat)
            uow.commit()

        settings = Settings(id_column="external_id", columns_to_keep=[])
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False, eligible_only=False)
            select_data = SelectionData(adapter)

            features, _ = select_data.load_features(number_to_select=1)
            people, _ = select_data.load_people(settings, features)

            assert set(people) == {"NB-ALIVE"}


class TestTargetsSnapshotOverride:
    """A targets snapshot replaces the stored target categories as the feature feed."""

    def test_snapshot_rows_are_used_instead_of_stored_targets(self, postgres_session_factory, test_assembly):
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)
        cat = TargetCategory(assembly_id=test_assembly.id, name="Gender")
        cat.add_value(TargetValue(value="Male", min=10, max=15))
        cat.add_value(TargetValue(value="Female", min=10, max=15))
        with uow:
            uow.target_categories.add(cat)
            uow.commit()

        snapshot = [
            {
                "name": "Gender",
                "values": [
                    {"value": "Male", "min": 4, "max": 9},
                    {"value": "Female", "min": 3, "max": 8},
                ],
            }
        ]
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False, targets_snapshot=snapshot)
            features, _ = SelectionData(adapter).load_features()

        assert features["Gender"]["Male"].min == 4
        assert features["Gender"]["Male"].max == 9
        assert features["Gender"]["Female"].min == 3
        assert features["Gender"]["Female"].max == 8

    def test_snapshot_flex_columns_emitted_only_when_all_set(self, postgres_session_factory, test_assembly):
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)
        snapshot = [
            {
                "name": "Gender",
                "values": [
                    {"value": "Male", "min": 4, "max": 9, "min_flex": 2, "max_flex": 12},
                    {"value": "Female", "min": 3, "max": 8, "min_flex": 1, "max_flex": 11},
                ],
            }
        ]
        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False, targets_snapshot=snapshot)
            features, _ = SelectionData(adapter).load_features()

        assert features["Gender"]["Male"].min_flex == 2
        assert features["Gender"]["Male"].max_flex == 12


class TestAlreadySelectedFeed:
    """The already-selected feed carries selected and confirmed people, never withdrawn."""

    def _add_respondents(self, uow, assembly_id):
        rows = [
            ("S1", RespondentStatus.SELECTED, "1 High St"),
            ("C1", RespondentStatus.CONFIRMED, "2 High St"),
            ("W1", RespondentStatus.WITHDRAWN, "3 High St"),
            ("P1", RespondentStatus.POOL, "4 High St"),
        ]
        with uow:
            for ext_id, status, address in rows:
                uow.respondents.add(
                    Respondent(
                        assembly_id=assembly_id,
                        external_id=ext_id,
                        selection_status=status,
                        attributes={"Gender": "Male", "address": address},
                    )
                )
            uow.commit()

    def test_feed_contains_selected_and_confirmed_only(self, postgres_session_factory, test_assembly):
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)
        self._add_respondents(uow, test_assembly.id)
        settings = Settings(
            id_column="external_id",
            columns_to_keep=[],
            check_same_address=True,
            check_same_address_columns=["address"],
        )

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            already_selected, _ = SelectionData(adapter).load_already_selected(settings)

        assert set(already_selected) == {"S1", "C1"}
        assert already_selected.get_address("S1", ["address"]) == ("1 high st",)

    def test_feed_is_empty_when_nobody_holds_a_place(self, postgres_session_factory, test_assembly):
        uow = SqlAlchemyUnitOfWork(postgres_session_factory)
        with uow:
            uow.respondents.add(
                Respondent(assembly_id=test_assembly.id, external_id="P1", attributes={"Gender": "Male"})
            )
            uow.commit()
        settings = Settings(id_column="external_id", columns_to_keep=[])

        with uow:
            adapter = OpenDLPDataAdapter(uow, test_assembly.id, address_check=False)
            already_selected, _ = SelectionData(adapter).load_already_selected(settings)

        assert already_selected.count == 0
