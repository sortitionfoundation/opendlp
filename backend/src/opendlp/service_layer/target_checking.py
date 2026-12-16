"""ABOUTME: Detailed target validation service for inline feedback on the targets page.
ABOUTME: Runs structured checks and maps errors to specific categories/values for UI annotation."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import structlog
from sortition_algorithms import adapters
from sortition_algorithms.committee_generation.common import setup_committee_generation
from sortition_algorithms.errors import (
    InfeasibleQuotasError,
    ParseTableMultiError,
    ParseTableMultiValueErrorMsg,
    SortitionBaseError,
)
from sortition_algorithms.features import (
    FeatureCollection,
    iterate_feature_collection,
    report_min_max_issues_structured,
)
from sortition_algorithms.people import (
    FeatureValueCountCheck,
    check_people_per_feature_value,
)

from opendlp.adapters.sortition_data_adapter import DB_ID_COLUMN, OpenDLPDataAdapter
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.selection_settings import SelectionSettings
from opendlp.service_layer.address_check_service import address_check_is_on
from opendlp.service_layer.exceptions import AssemblyNotFoundError
from opendlp.service_layer.permissions import (
    require_project_permission,
)
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork

if TYPE_CHECKING:
    from sortition_algorithms.people import People
    from sortition_algorithms.settings import Settings

    from opendlp.domain.targets import TargetCategory
from opendlp.translations import gettext as _

logger = structlog.get_logger(__name__)


@dataclass
class TargetAnnotation:
    level: str  # "error", "warning", "suggestion"
    message: str
    field: str | None = None  # "min", "max", or None for whole-value
    suggested_value: int | None = None

    @property
    def is_applicable(self) -> bool:
        """True for a suggestion that names a number for a min or a max.

        Only these can be accepted: everything that offers an Accept, and the
        route that applies it, asks this rather than repeating the test.
        """
        return self.level == "suggestion" and self.suggested_value is not None and self.field in ("min", "max")


# annotations[category_name][value_name] -> list of annotations
AnnotationsDict = dict[str, dict[str, list[TargetAnnotation]]]
# category_annotations[category_name] -> list of annotations
CategoryAnnotationsDict = dict[str, list[TargetAnnotation]]


@dataclass
class DetailedCheckResult:
    success: bool
    global_errors: list[str]
    # Checks that could not be run, and why. They do not make the check fail,
    # but the targets are not "ready for selection" while any are outstanding.
    global_warnings: list[str] = field(default_factory=list)
    annotations: AnnotationsDict = field(default_factory=dict)
    category_annotations: CategoryAnnotationsDict = field(default_factory=dict)
    num_features: int = 0
    num_people: int = 0

    @property
    def has_suggestions(self) -> bool:
        """True when any value carries an applicable min/max suggestion.

        Drives whether the targets page offers the "accept recommended changes"
        actions: there is nothing to accept unless the solver relaxed a quota.
        """
        return any(
            annotation.is_applicable
            for value_annotations in self.annotations.values()
            for annotations in value_annotations.values()
            for annotation in annotations
        )


def _add_annotation(annotations: AnnotationsDict, category: str, value: str, annotation: TargetAnnotation) -> None:
    if category not in annotations:
        annotations[category] = defaultdict(list)
    annotations[category][value].append(annotation)


def _add_category_annotation(
    category_annotations: CategoryAnnotationsDict, category: str, annotation: TargetAnnotation
) -> None:
    if category not in category_annotations:
        category_annotations[category] = []
    category_annotations[category].append(annotation)


def _annotations_from_parse_errors(
    error: ParseTableMultiError,
    annotations: AnnotationsDict,
) -> None:
    for sub_error in error.all_errors:
        row_name = sub_error.row_name
        if "/" in row_name:
            category, value = row_name.split("/", 1)
        else:
            category = row_name
            value = ""

        if isinstance(sub_error, ParseTableMultiValueErrorMsg):
            field_name = ", ".join(sub_error.keys) if sub_error.keys else None
        else:
            field_name = sub_error.key or None

        _add_annotation(
            annotations,
            category,
            value,
            TargetAnnotation(level="error", message=sub_error.msg, field=field_name),
        )


def _annotations_from_cross_feature_issues(
    issues: list,
    category_annotations: CategoryAnnotationsDict,
) -> None:
    for issue in issues:
        if issue.issue_type == "inconsistent_min_max":
            _add_category_annotation(
                category_annotations,
                issue.smallest_maximum_feature,
                TargetAnnotation(
                    level="error",
                    message=_(
                        "Sum of max values (%(value)s) is the smallest across all targets — "
                        "conflicts with target '%(other)s'",
                        value=issue.smallest_maximum_value,
                        other=issue.largest_minimum_feature,
                    ),
                ),
            )
            _add_category_annotation(
                category_annotations,
                issue.largest_minimum_feature,
                TargetAnnotation(
                    level="error",
                    message=_(
                        "Sum of min values (%(value)s) is the largest across all targets — "
                        "conflicts with target '%(other)s'",
                        value=issue.largest_minimum_value,
                        other=issue.smallest_maximum_feature,
                    ),
                ),
            )
        elif issue.issue_type == "min_exceeds_number_to_select":
            _add_category_annotation(
                category_annotations,
                issue.feature_name,
                TargetAnnotation(
                    level="error",
                    message=_(
                        "Sum of minimums (%(sum)s) exceeds the panel size (%(limit)s)",
                        sum=issue.feature_sum,
                        limit=issue.limit,
                    ),
                ),
            )
        elif issue.issue_type == "max_below_number_to_select":
            _add_category_annotation(
                category_annotations,
                issue.feature_name,
                TargetAnnotation(
                    level="error",
                    message=_(
                        "Sum of maximums (%(sum)s) is less than the panel size (%(limit)s)",
                        sum=issue.feature_sum,
                        limit=issue.limit,
                    ),
                ),
            )


def _annotations_from_people_checks(
    issues: list[FeatureValueCountCheck],
    annotations: AnnotationsDict,
) -> None:
    for issue in issues:
        _add_annotation(
            annotations,
            issue.feature_name,
            issue.value_name,
            TargetAnnotation(
                level="error",
                field="min",
                message=_(
                    "Need minimum %(min)s but only %(count)s respondents match",
                    min=issue.min_required,
                    count=issue.actual_count,
                ),
            ),
        )


def _annotations_from_infeasible_quotas(
    original_features: FeatureCollection,
    error: InfeasibleQuotasError,
    annotations: AnnotationsDict,
) -> None:
    relaxed = error.features
    for feature_name, value_name, original_fv in iterate_feature_collection(original_features):
        if feature_name not in relaxed or value_name not in relaxed[feature_name]:
            continue
        relaxed_fv = relaxed[feature_name][value_name]
        if relaxed_fv.min < original_fv.min:
            _add_annotation(
                annotations,
                feature_name,
                value_name,
                TargetAnnotation(
                    level="suggestion",
                    field="min",
                    message=_(
                        "Suggested minimum: %(value)s (currently %(current)s)",
                        value=relaxed_fv.min,
                        current=original_fv.min,
                    ),
                    suggested_value=relaxed_fv.min,
                ),
            )
        if relaxed_fv.max > original_fv.max:
            _add_annotation(
                annotations,
                feature_name,
                value_name,
                TargetAnnotation(
                    level="suggestion",
                    field="max",
                    message=_(
                        "Suggested maximum: %(value)s (currently %(current)s)",
                        value=relaxed_fv.max,
                        current=original_fv.max,
                    ),
                    suggested_value=relaxed_fv.max,
                ),
            )


def _run_feasibility_check(
    features: FeatureCollection,
    people: People,
    number_to_select: int,
    settings_obj: Settings,
    result: DetailedCheckResult,
) -> None:
    # With fewer people in the pool than the number to select no committee exists
    # at all, so the solver would only say the targets cannot be met, whatever they are.
    if people.count < number_to_select:
        result.global_warnings.append(
            _(
                "There are only %(people)s respondents in the pool, fewer than the %(number)s to select, "
                "so the targets could not be checked to see whether a selection can meet them.",
                people=people.count,
                number=number_to_select,
            )
        )
        return
    try:
        setup_committee_generation(
            features=features,
            people=people,
            number_people_wanted=number_to_select,
            check_same_address_columns=settings_obj.check_same_address_columns
            if settings_obj.check_same_address
            else [],
            solver_backend=settings_obj.solver_backend,
        )
    except InfeasibleQuotasError as e:
        result.success = False
        _annotations_from_infeasible_quotas(features, e, result.annotations)
    except SortitionBaseError as e:
        result.success = False
        result.global_errors.append(str(e))


def _annotations_from_percentage_totals(
    categories: list[TargetCategory],
    category_annotations: CategoryAnnotationsDict,
) -> None:
    """Warn when a category's percentages do not add up to about 100.

    Always a warning, never an error: this must not block a selection run.
    """
    for category in categories:
        if category.percentage_total_is_plausible():
            continue
        _add_category_annotation(
            category_annotations,
            category.name,
            TargetAnnotation(
                level="warning",
                message=_(
                    "Percentages for this target add up to %(total)s%%, not 100%%",
                    total=category.percentage_total(),
                ),
            ),
        )


@require_project_permission(ProjectPermission.EDIT_TARGETS)
def check_targets_detailed(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
) -> DetailedCheckResult:
    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    number_to_select = assembly.number_to_select
    sel_settings = (
        assembly.selection_settings
        if assembly.selection_settings is not None
        else SelectionSettings.for_assembly(assembly)
    )

    result = DetailedCheckResult(success=True, global_errors=[])

    # Before anything that can bail out, so a category whose percentages do not add
    # up is still reported when the library rejects the data for another reason.
    _annotations_from_percentage_totals(
        uow.target_categories.get_by_assembly_id(assembly_id), result.category_annotations
    )

    try:
        settings_obj = sel_settings.to_settings(id_column=DB_ID_COLUMN)
    except SortitionBaseError as e:
        result.success = False
        result.global_errors.append(str(e))
        return result

    data_source = OpenDLPDataAdapter(uow, assembly_id, address_check=address_check_is_on(uow, assembly_id))
    select_data = adapters.SelectionData(data_source)

    # Load features without the min/max check, so we get the FeatureCollection back
    # even when the mins and maxes cannot be met. We run the structured checks
    # ourselves below, to annotate each target with its own problem.
    try:
        features, _f_report = select_data.load_features(validate_min_max=False)
    except ParseTableMultiError as e:
        result.success = False
        _annotations_from_parse_errors(e, result.annotations)
        return result
    except SortitionBaseError as e:
        result.success = False
        result.global_errors.append(str(e))
        return result

    result.num_features = len(features)

    # Run structured cross-feature checks - against number_to_select when it is set
    cross_issues = report_min_max_issues_structured(features, number_to_select)
    if cross_issues:
        result.success = False
        _annotations_from_cross_feature_issues(cross_issues, result.category_annotations)

    # The checks below are against the respondents, so there must be some to check against
    if not uow.respondents.count_available_for_selection(
        assembly_id, address_check=address_check_is_on(uow, assembly_id)
    ):
        result.global_warnings.append(
            _("There are no respondents in the pool yet, so the targets have not been checked against them.")
        )
        return result

    # Load people
    try:
        people, _p_report = select_data.load_people(settings_obj, features)
    except SortitionBaseError as e:
        result.success = False
        result.global_errors.append(str(e))
        return result

    result.num_people = people.count

    # Check enough people per feature value
    people_issues = check_people_per_feature_value(features, people)
    if people_issues:
        result.success = False
        _annotations_from_people_checks(people_issues, result.annotations)

    # Feasibility check (only if number_to_select is set)
    if number_to_select > 0:
        _run_feasibility_check(features, people, number_to_select, settings_obj, result)

    return result
