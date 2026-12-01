"""ABOUTME: Unit tests for the factories that build a Google Sheets task's data source
ABOUTME: Covers the Google and CSV factories, and which one bootstrap chooses from configuration"""

import uuid

from sortition_algorithms import GSheetDataSource

from opendlp import bootstrap
from opendlp.adapters.sortition_algorithms import (
    CSVGSheetDataSource,
    CSVGSheetSourceFactory,
    GoogleSheetSourceFactory,
)
from opendlp.domain.assembly import AssemblyGSheet
from tests.data import VALID_GSHEET_URL


def _gsheet() -> AssemblyGSheet:
    return AssemblyGSheet(assembly_id=uuid.uuid4(), url=VALID_GSHEET_URL)


class TestAssemblyGSheetToDataSource:
    def test_is_the_google_sheet_even_when_the_csv_data_source_is_configured(self, temp_env_vars):
        """The domain builds the Google Sheet's data source; choosing another is the factory's job."""
        temp_env_vars(USE_CSV_DATA_SOURCE="true")

        data_source = _gsheet().to_data_source()

        assert type(data_source) is GSheetDataSource


class TestGoogleSheetSourceFactory:
    def test_selection_reads_the_selection_tabs(self):
        gsheet = _gsheet()

        data_source = GoogleSheetSourceFactory().for_gsheet(gsheet)

        assert isinstance(data_source, GSheetDataSource)
        assert data_source.feature_tab_name == gsheet.select_targets_tab
        assert data_source.people_tab_name == gsheet.select_registrants_tab

    def test_replacements_read_the_replacement_tabs_and_already_selected(self):
        gsheet = _gsheet()

        data_source = GoogleSheetSourceFactory().for_gsheet(gsheet, for_replacements=True, id_column="ref")

        assert isinstance(data_source, GSheetDataSource)
        assert data_source.feature_tab_name == gsheet.replace_targets_tab
        assert data_source.people_tab_name == gsheet.replace_registrants_tab
        assert data_source.already_selected_tab_name == gsheet.already_selected_tab
        assert data_source.id_column == "ref"


class TestCSVGSheetSourceFactory:
    def test_wraps_the_google_sheet_around_the_csv_files(self, tmp_path):
        csv_dir = tmp_path / "csv"
        output_dir = tmp_path / "out"
        gsheet = _gsheet()

        data_source = CSVGSheetSourceFactory(csv_dir=csv_dir, output_dir=output_dir).for_gsheet(
            gsheet, for_replacements=True, id_column="ref"
        )

        assert isinstance(data_source, CSVGSheetDataSource)
        assert data_source.csv_data_source.features_file == csv_dir / "features.csv"
        assert data_source.csv_data_source.people_file == csv_dir / "candidates.csv"
        assert data_source.csv_data_source.already_selected_file == csv_dir / "already_selected.csv"
        assert data_source.csv_data_source.selected_file == output_dir / "selected.csv"
        assert data_source.csv_data_source.remaining_file == output_dir / "remaining.csv"
        assert data_source.gsheet_data_source.people_tab_name == gsheet.replace_registrants_tab
        assert data_source.gsheet_data_source.id_column == "ref"

    def test_creates_the_output_directory(self, tmp_path):
        output_dir = tmp_path / "out" / "nested"

        CSVGSheetSourceFactory(csv_dir=tmp_path, output_dir=output_dir).for_gsheet(_gsheet())

        assert output_dir.is_dir()


class TestBootstrapChoosesTheFactory:
    def test_google_by_default(self, clear_env_vars):
        clear_env_vars("USE_CSV_DATA_SOURCE")

        assert isinstance(bootstrap.get_gsheet_source_factory(), GoogleSheetSourceFactory)

    def test_csv_when_configured(self, temp_env_vars, tmp_path):
        temp_env_vars(USE_CSV_DATA_SOURCE="true", CSV_TEST_DATA_DIR=str(tmp_path))

        factory = bootstrap.get_gsheet_source_factory()

        assert isinstance(factory, CSVGSheetSourceFactory)
        assert factory.csv_dir == tmp_path
