"""ABOUTME: Importing target categories and values from a CSV or spreadsheet
ABOUTME: Parsing the extra columns, deriving percentages, and turning it all into TargetCategory objects"""

from typing import TYPE_CHECKING, Any, NamedTuple

from sortition_algorithms.errors import SortitionBaseError
from sortition_algorithms.features import ALL_FEATURE_FIELD_NAMES, read_in_features

from opendlp.domain.assembly_csv import AssemblyCSV
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.translations import gettext as _

from .constants import SORT_ORDER_STEP
from .error_translation import translate_sortition_error
from .exceptions import CuratedMessage, InvalidSelection
from .permissions import require_project_permission_for
from .tabular_data import rows_from_csv, select_columns
from .target_service import release_links_before_deleting_all, relink_fields

if TYPE_CHECKING:
    import uuid

    from .unit_of_work import AbstractUnitOfWork


WARNING_VALUE_CHARS = 60


class TargetsCsvError(CuratedMessage, InvalidSelection):
    """A problem with what a targets file holds, written for the organiser.

    The message names the target and the value at fault, and carries nothing
    but our own wording, the library's translated wording, or the domain's
    reason for refusing a value - so it is safe to show as it stands.
    """


class TargetImportResult(NamedTuple):
    """Imported categories, plus non-fatal warnings worth showing the user."""

    categories: list[TargetCategory]
    warnings: list[str]


VALUE_PERCENTAGE_COLUMN = "percentage"


VALUE_COMMENT_COLUMN = "comment"


CATEGORY_COMMENT_COLUMN = "category_comment"


CATEGORY_SOURCE_URL_COLUMN = "source_url"


# The library also accepts these names for the value column, but does not
# export them, unlike ALL_FEATURE_FIELD_NAMES.
_LIBRARY_VALUE_COLUMN_ALIASES = ("category value", "category_value", "category-value")

TARGET_CSV_COLUMNS = (
    *sorted(ALL_FEATURE_FIELD_NAMES),
    *_LIBRARY_VALUE_COLUMN_ALIASES,
    VALUE_PERCENTAGE_COLUMN,
    VALUE_COMMENT_COLUMN,
    CATEGORY_COMMENT_COLUMN,
    CATEGORY_SOURCE_URL_COLUMN,
)


def _truncate(text: str) -> str:
    if len(text) <= WARNING_VALUE_CHARS:
        return text
    return text[: WARNING_VALUE_CHARS - 1] + "\u2026"


def _cell(row: dict[str, str], name: str) -> str:
    """Read one of our optional columns from a cleaned CSV row."""
    return row.get(name, "").strip()


def _parse_percentage(raw: str, feature: str, value: str) -> float | None:
    if not raw:
        return None
    try:
        percentage = float(raw.rstrip("%").strip())
    except ValueError as e:
        raise TargetsCsvError(
            _("Invalid percentage '%(raw)s' for %(feature)s / %(value)s", raw=raw, feature=feature, value=value)
        ) from e
    if not 0 <= percentage <= 100:
        raise TargetsCsvError(
            _(
                "Percentage '%(raw)s' for %(feature)s / %(value)s must be between 0 and 100",
                raw=raw,
                feature=feature,
                value=value,
            )
        )
    return percentage


def _collect_csv_extras(
    body: list[dict[str, str]],
    feature_col: str,
    value_col: str,
) -> tuple[dict[tuple[str, str], dict[str, str]], dict[str, dict[str, list[str]]]]:
    """Index our optional columns out of the raw rows.

    Value-level extras are keyed by (feature, value). Category-level extras are
    keyed by feature and keep *every* distinct non-empty value seen, so a
    disagreement between rows can be reported rather than silently resolved.
    """
    value_extras: dict[tuple[str, str], dict[str, str]] = {}
    category_extras: dict[str, dict[str, list[str]]] = {}

    for row in body:
        feature = (row.get(feature_col) or "").strip()
        value = (row.get(value_col) or "").strip()
        if not feature or not value:
            continue

        value_extras[(feature, value)] = {
            VALUE_PERCENTAGE_COLUMN: _cell(row, VALUE_PERCENTAGE_COLUMN),
            VALUE_COMMENT_COLUMN: _cell(row, VALUE_COMMENT_COLUMN),
        }

        seen = category_extras.setdefault(feature, {CATEGORY_COMMENT_COLUMN: [], CATEGORY_SOURCE_URL_COLUMN: []})
        for column in (CATEGORY_COMMENT_COLUMN, CATEGORY_SOURCE_URL_COLUMN):
            cell = _cell(row, column)
            if cell and cell not in seen[column]:
                seen[column].append(cell)

    return value_extras, category_extras


def _resolve_category_column(
    feature: str,
    column: str,
    category_extras: dict[str, dict[str, list[str]]],
    warnings: list[str],
) -> str:
    """First non-empty value wins; a disagreement between rows is reported."""
    seen = category_extras.get(feature, {}).get(column, [])
    if not seen:
        return ""
    if len(seen) > 1:
        warnings.append(
            _(
                "Rows for '%(category)s' gave different values for %(column)s. "
                "Using '%(used)s' and ignoring %(count)s other value(s).",
                category=feature,
                column=column,
                used=_truncate(seen[0]),
                count=len(seen) - 1,
            )
        )
    return seen[0]


def import_targets_from_csv(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    csv_content: str,
    replace_existing: bool = False,
    filename: str = "",
) -> TargetImportResult:
    """
    Import target categories from CSV using sortition-algorithms library.

    CSV format matches sortition-algorithms feature files with columns:
    feature, value, min, max, min_flex, max_flex

    Four optional columns are read by us rather than the library:
    `percentage` and `comment` per value, `category_comment` and `source_url`
    per category. Any other column - named or not, empty or not - is ignored,
    and headers match ignoring case.

    Every imported value is marked `minmax_manual`. The CSV format makes min and
    max mandatory, so imported numbers are always deliberate; leaving the link
    intact would let a later change to number_to_select silently narrow every
    imported range from the derived percentage.

    The filename, if provided, is stored on the project's CSV settings so the
    project can say which file its targets came from.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_TARGETS)

    # Parse and validate CSV using sortition-algorithms
    # Note: read_in_features() already calls set_default_max_flex() and check_min_max()
    table = select_columns(rows_from_csv(csv_content), TARGET_CSV_COLUMNS)
    headers = table.headers
    body = table.as_dicts()

    try:
        feature_collection, feature_col, value_col = read_in_features(headers, body)
    except SortitionBaseError as e:
        # The library's own account of what is wrong with the file. Anything
        # else is a bug rather than a mistake in the file, and is left to
        # reach the route's handler, which logs it.
        raise TargetsCsvError(translate_sortition_error(e)) from e

    value_extras, category_extras = _collect_csv_extras(body, feature_col, value_col)
    warnings: list[str] = []

    # Replace existing if requested. A target that comes back under the same
    # name keeps the questions that feed it; one that does not loses them.
    held_fields: dict[str, list[Any]] = {}
    if replace_existing:
        held_fields = release_links_before_deleting_all(
            uow, assembly_id, surviving_names=set(feature_collection.keys())
        )
        uow.target_categories.delete_all_for_assembly(assembly_id)

    # Convert to TargetCategory objects
    categories = []
    for idx, (feature_name, feature_values) in enumerate(feature_collection.items(), start=1):
        # The domain refuses an over-long comment or a URL with no scheme with a
        # bare ValueError. Uncaught it reaches the route's `except Exception`,
        # which tells the user "an unexpected error occurred" and logs a stack
        # trace - for what is an ordinary mistake in their spreadsheet.
        try:
            category = TargetCategory(
                assembly_id=assembly_id,
                name=feature_name,
                sort_order=idx * SORT_ORDER_STEP,
                comment=_resolve_category_column(feature_name, CATEGORY_COMMENT_COLUMN, category_extras, warnings),
                source_url=_resolve_category_column(
                    feature_name, CATEGORY_SOURCE_URL_COLUMN, category_extras, warnings
                ),
            )
        except ValueError as e:
            raise TargetsCsvError(
                _("Invalid data for %(feature)s: %(error)s", feature=feature_name, error=str(e))
            ) from e

        # Add target values
        for value_name, fv_minmax in feature_values.items():
            extras = value_extras.get((feature_name, value_name), {})
            try:
                target_val = TargetValue(
                    value=value_name,
                    min=fv_minmax.min,
                    max=fv_minmax.max,
                    min_flex=fv_minmax.min_flex,
                    max_flex=fv_minmax.max_flex,
                    percentage_target=_parse_percentage(
                        extras.get(VALUE_PERCENTAGE_COLUMN, ""), feature_name, value_name
                    ),
                    comment=extras.get(VALUE_COMMENT_COLUMN, ""),
                    minmax_manual=True,
                )
            except ValueError as e:
                raise TargetsCsvError(
                    _(
                        "Invalid data for %(feature)s / %(value)s: %(error)s",
                        feature=feature_name,
                        value=value_name,
                        error=str(e),
                    )
                ) from e
            category.add_value(target_val)

        _fill_missing_percentages(category, assembly.number_to_select)

        uow.target_categories.add(category)
        if category.name in held_fields:
            # The category has to reach the database before a field can point at it.
            uow.flush()
            relink_fields(held_fields, category)
        categories.append(category)

    if filename:
        if assembly.csv is None:
            assembly.csv = AssemblyCSV(assembly_id=assembly_id)
        assembly.csv.last_targets_import_filename = filename

    return TargetImportResult(
        categories=[c.create_detached_copy() for c in categories],
        warnings=warnings,
    )


def _clamp_percentage(percentage: float) -> float:
    """Hold a derived percentage inside the range the domain accepts."""
    return round(min(max(percentage, 0.0), 100.0), 1)


def _fill_missing_percentages(category: TargetCategory, number_to_select: int) -> None:
    """Derive percentages for imported values that did not carry one.

    With a seat count, use midpoint/number_to_select - deliberately the same
    formula the selection report uses, so an imported percentage and the report
    agree by construction, and a CSV whose midpoints do not sum to the assembly
    size still trips the sum-to-100 warning.

    Without one, normalise within the category instead, which needs no seat count
    but always totals 100 and so can never trip that warning.

    Both branches clamp to 0-100. A CSV whose midpoint exceeds number_to_select -
    say min=50, max=60 against 10 seats - otherwise derives a percentage the
    domain rejects, and TargetValue validates on load as well as on construction,
    so the row would be written once and then raise on every read after that.
    """
    missing = [v for v in category.values if v.percentage_target is None]
    if not missing:
        return

    if number_to_select > 0:
        for target_value in missing:
            target_value.percentage_target = _clamp_percentage(
                (target_value.min + target_value.max) / 2 / number_to_select * 100
            )
        return

    denominator = sum(v.min + v.max for v in category.values)
    if denominator == 0:
        return
    for target_value in missing:
        target_value.percentage_target = _clamp_percentage((target_value.min + target_value.max) / denominator * 100)
