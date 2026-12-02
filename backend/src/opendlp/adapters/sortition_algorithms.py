"""ABOUTME: Adapters around the sortition-algorithms data sources for an assembly's Google Sheet
ABOUTME: The factories that build its data source, and the CSV stand-in the BDD tests use instead of Google"""

from abc import ABC, abstractmethod
from collections.abc import Generator, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sortition_algorithms import AbstractDataSource, CSVFileDataSource, GSheetDataSource, RunReport, errors

from opendlp.domain.assembly import AssemblyGSheet


@dataclass
class FakeSpreadsheet:
    title: str


class CSVGSheetDataSource(AbstractDataSource):
    """
    This is a fake that can be used by the code in tasks.py that expects a GSheetDataSource
    but where we want to actually use CSV data.

    This is for BDD tests - see `CSVGSheetSourceFactory` below, which bootstrap chooses when
    USE_CSV_DATA_SOURCE is set.
    """

    def __init__(self, csv_data_source: CSVFileDataSource, gsheet_data_source: GSheetDataSource) -> None:
        self.csv_data_source = csv_data_source
        self.gsheet_data_source = gsheet_data_source
        self.spreadsheet = FakeSpreadsheet("spreadsheet title")
        # For testing delete_old_output_tabs functionality
        self._simulated_old_tabs: list[str] = []
        # For testing the read-only spreadsheet failure path
        self._simulated_read_only = False

    @property
    def people_data_container(self) -> str:
        return self.gsheet_data_source.people_data_container

    @property
    def already_selected_data_container(self) -> str:
        return self.gsheet_data_source.already_selected_data_container

    @contextmanager
    def read_feature_data(self, report: RunReport) -> Generator[tuple[Iterable[str], Iterable[dict[str, str]]]]:
        with self.csv_data_source.read_feature_data(report) as feature_data:
            yield feature_data

    @contextmanager
    def read_people_data(self, report: RunReport) -> Generator[tuple[Iterable[str], Iterable[dict[str, str]]]]:
        with self.csv_data_source.read_people_data(report) as people_data:
            yield people_data

    @contextmanager
    def read_already_selected_data(
        self, report: RunReport
    ) -> Generator[tuple[Iterable[str], Iterable[dict[str, str]]]]:
        with self.csv_data_source.read_already_selected_data(report) as people_data:
            yield people_data

    def write_selected(self, selected: list[list[str]], report: RunReport) -> None:
        self.csv_data_source.write_selected(selected, report)

    def write_remaining(self, remaining: list[list[str]], report: RunReport) -> None:
        self.csv_data_source.write_remaining(remaining, report)

    def highlight_dupes(self, dupes: list[int]) -> None:
        self.csv_data_source.highlight_dupes(dupes)

    @property
    def feature_tab_name(self) -> str:
        return self.gsheet_data_source.feature_tab_name

    @property
    def people_tab_name(self) -> str:
        return self.gsheet_data_source.people_tab_name

    @property
    def already_selected_tab_name(self) -> str:
        return self.gsheet_data_source.already_selected_tab_name

    @property
    def _g_sheet_name(self) -> str:
        return self.gsheet_data_source._g_sheet_name

    def get_title(self) -> str:
        return self.spreadsheet.title

    @property
    def can_edit(self) -> bool:
        return not self._simulated_read_only

    def require_writable(self) -> None:
        if self._simulated_read_only:
            raise errors.SpreadsheetReadOnlyError(
                spreadsheet_name=self.spreadsheet.title,
                title=self.spreadsheet.title,
                service_account_email="test-service-account@example.com",
            )

    def simulate_read_only(self) -> None:
        """Make require_writable() fail, as it does for a sheet shared as Viewer."""
        self._simulated_read_only = True

    def delete_old_output_tabs(self, dry_run: bool = False) -> list[str]:
        """
        Simulate deleting old output tabs for testing.

        In test mode, this tracks simulated tabs and optionally clears them.

        Args:
            dry_run: If True, return list of tabs without deleting. If False, delete and return list.

        Returns:
            List of tab names that were (or would be) deleted.
        """
        tabs_to_delete = self._simulated_old_tabs.copy()

        if not dry_run:
            # Actually "delete" the tabs by clearing the list
            self._simulated_old_tabs.clear()

        return tabs_to_delete

    def add_simulated_old_tab(self, tab_name: str) -> None:
        """Add a simulated old tab for testing purposes."""
        self._simulated_old_tabs.append(tab_name)

    def customise_features_parse_error(
        self, error: errors.ParseTableMultiError, headers: Sequence[str]
    ) -> errors.SelectionMultilineError:
        return error

    def customise_people_parse_error(
        self, error: errors.ParseTableMultiError, headers: Sequence[str]
    ) -> errors.SelectionMultilineError:
        return error

    def customise_already_selected_parse_error(
        self, error: errors.ParseTableMultiError, headers: Sequence[str]
    ) -> errors.SelectionMultilineError:
        return error


GSheetSource = GSheetDataSource | CSVGSheetDataSource


class GSheetSourceFactory(ABC):
    """Builds the data source a Google Sheets task reads from and writes to.

    The services that start those tasks take one as ``gsheet_source_factory``.
    Entrypoints get it from ``bootstrap.get_gsheet_source_factory()``; tests pass
    the one they want.
    """

    @abstractmethod
    def for_gsheet(
        self, gsheet: AssemblyGSheet, *, for_replacements: bool = False, id_column: str = ""
    ) -> GSheetSource:
        raise NotImplementedError


class GoogleSheetSourceFactory(GSheetSourceFactory):
    """The production factory: the assembly's Google Sheet itself."""

    def for_gsheet(
        self, gsheet: AssemblyGSheet, *, for_replacements: bool = False, id_column: str = ""
    ) -> GSheetSource:
        return gsheet.to_data_source(for_replacements=for_replacements, id_column=id_column)


class CSVGSheetSourceFactory(GSheetSourceFactory):
    """Reads the CSV files in ``csv_dir`` instead of the Google Sheet, and writes results to ``output_dir``.

    The Google Sheet's data source is still built and wrapped, so the tab names
    and URL the task reports come from the assembly as they would in production.
    """

    def __init__(self, csv_dir: Path, output_dir: Path) -> None:
        self.csv_dir = csv_dir
        self.output_dir = output_dir

    def for_gsheet(
        self, gsheet: AssemblyGSheet, *, for_replacements: bool = False, id_column: str = ""
    ) -> GSheetSource:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        csv_data_source = CSVFileDataSource(
            features_file=self.csv_dir / "features.csv",
            people_file=self.csv_dir / "candidates.csv",
            already_selected_file=self.csv_dir / "already_selected.csv",
            selected_file=self.output_dir / "selected.csv",
            remaining_file=self.output_dir / "remaining.csv",
        )
        return CSVGSheetDataSource(
            csv_data_source=csv_data_source,
            gsheet_data_source=gsheet.to_data_source(for_replacements=for_replacements, id_column=id_column),
        )
