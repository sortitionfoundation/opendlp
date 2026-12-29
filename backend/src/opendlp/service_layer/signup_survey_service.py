"""ABOUTME: Signup survey service - stores and reads the optional answers given at registration
ABOUTME: Answers persist on the user_signup_surveys table, one optional row per user"""

import uuid

import structlog

from opendlp.adapters.tabular_export import AbstractTabularExportTarget, TabularData
from opendlp.domain.permissions import GlobalPermission
from opendlp.domain.user_signup_surveys import SIGNUP_SURVEY_QUESTIONS, UserSignupSurvey, leftover_answer_keys
from opendlp.domain.validators import GoogleSpreadsheetURLValidator

from .exceptions import UserNotFoundError
from .permissions import check_global_permission
from .unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)

# The tab a Google Sheets export of the users writes to when none is given.
USERS_WORKSHEET_NAME = "OpenDLP Users"


def _require_admin(uow: AbstractUnitOfWork, admin_user_id: uuid.UUID, action: str) -> None:
    admin_user = uow.users.get(admin_user_id)
    if not admin_user:
        raise UserNotFoundError(f"Admin user {admin_user_id} not found")
    check_global_permission(admin_user, GlobalPermission.VIEW_SIGNUP_SURVEYS)


def save_signup_survey(uow: AbstractUnitOfWork, user_id: uuid.UUID, answers: dict[str, str]) -> None:
    """
    Store the optional signup survey answers for a newly registered user.

    Empty answers are dropped; if nothing was answered no record is stored at
    all, so a survey row always means the user told us something.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    survey = UserSignupSurvey(user_id=user_id, answers=answers)
    if not survey.has_any_answers():
        return
    uow.user_signup_surveys.add(survey)
    # The answered keys are safe to log; the answers themselves are personal data.
    logger.info("Signup survey saved", user_id=str(user_id), answered=sorted(survey.answers))


def get_signup_survey(uow: AbstractUnitOfWork, user_id: uuid.UUID, admin_user_id: uuid.UUID) -> UserSignupSurvey | None:
    """
    Get a user's signup survey answers (admin only), or None if they have none.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _require_admin(uow, admin_user_id, "view user details")
    survey = uow.user_signup_surveys.get_by_user_id(user_id)
    return survey.create_detached_copy() if survey else None


def export_users(uow: AbstractUnitOfWork, admin_user_id: uuid.UUID, *, target: AbstractTabularExportTarget) -> None:
    """
    Export every user with their signup survey answers to the given target (admin only).

    Survey columns come from SIGNUP_SURVEY_QUESTIONS, keyed by question key so
    the export is stable across UI languages. Answers stored under keys no
    longer in the spec get their own columns after the current ones, so old
    data is never silently dropped.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _require_admin(uow, admin_user_id, "export users")
    _write_users(uow, target, "users")


def export_users_to_gsheet(
    uow: AbstractUnitOfWork,
    admin_user_id: uuid.UUID,
    *,
    spreadsheet_url: str,
    worksheet_name: str,
    target: AbstractTabularExportTarget,
) -> None:
    """
    Export every user with their signup survey answers to a tab of a Google Sheet (admin only).

    Nothing about the destination is saved: different admins may want the users
    in different spreadsheets, so each export names its own. A blank tab name
    means USERS_WORKSHEET_NAME.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _require_admin(uow, admin_user_id, "export users")
    # Validate the URL BEFORE writing: gspread's URL parsing is laxer than the
    # domain validator, and the write clears the tab.
    GoogleSpreadsheetURLValidator().validate_str(spreadsheet_url.strip())
    _write_users(uow, target, worksheet_name.strip() or USERS_WORKSHEET_NAME)


def _write_users(uow: AbstractUnitOfWork, target: AbstractTabularExportTarget, sheet_title: str) -> None:
    """Build the users table and write it to the target as one sheet. Assumes an
    open uow and an already-authorised caller."""
    surveys = {survey.user_id: survey for survey in uow.user_signup_surveys.all()}
    leftover: set[str] = set()
    for survey in surveys.values():
        leftover.update(leftover_answer_keys(survey.answers))
    leftover_keys = sorted(leftover)

    question_keys = [question.key for question in SIGNUP_SURVEY_QUESTIONS]
    headers = [
        "email",
        "first_name",
        "last_name",
        "global_role",
        "active",
        "created_at",
        "email_confirmed_at",
        # What the user agreed to at sign-up, and which version of each. The terms
        # columns are there even before there are terms, so a sheet built on the
        # export keeps its columns when they launch.
        "data_agreement_agreed_at",
        "data_agreement_version",
        "terms_agreed_at",
        "terms_version",
        *question_keys,
        *leftover_keys,
    ]
    rows: list[list[str]] = []
    for user in sorted(uow.users.all(), key=lambda user: user.created_at):
        user_survey = surveys.get(user.id)
        answers = user_survey.answers if user_survey else {}
        rows.append([
            user.email,
            user.first_name,
            user.last_name,
            user.global_role.value,
            "yes" if user.is_active else "no",
            user.created_at.isoformat(),
            user.email_confirmed_at.isoformat() if user.email_confirmed_at else "",
            user.user_data_agreement_agreed_at.isoformat() if user.user_data_agreement_agreed_at else "",
            # Before versions were recorded there was only the first data agreement.
            user.user_data_agreement_version or ("1" if user.user_data_agreement_agreed_at else ""),
            user.terms_agreed_at.isoformat() if user.terms_agreed_at else "",
            user.terms_version or "",
            *(answers.get(key, "") for key in question_keys),
            *(answers.get(key, "") for key in leftover_keys),
        ])
    target.write_sheet(sheet_title, TabularData(headers=headers, rows=rows))
