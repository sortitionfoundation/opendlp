"""ABOUTME: CLI commands for project (assembly) operations
ABOUTME: Lists projects one per line, clones a project, and sets a project's type"""

import uuid
from typing import NoReturn

import click

from opendlp import bootstrap
from opendlp.domain.permissions import GlobalPermission
from opendlp.domain.value_objects import ProjectType
from opendlp.service_layer.assembly_clone_service import (
    CloneOptions,
    CloneResult,
    clone_assembly,
    count_respondents_to_clone,
    validate_clone_options,
)
from opendlp.service_layer.assembly_service import change_project_type, list_assemblies
from opendlp.service_layer.exceptions import AssemblyTitleTaken, OpenDLPError
from opendlp.service_layer.permissions import has_global_permission
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


@click.group()
@click.pass_context
def projects(ctx: click.Context) -> None:
    """Project management commands."""
    ctx.ensure_object(dict)


@projects.command("list")
@click.option("--member", "member_email", default="", help="Only projects this user holds a role on")
@click.option("--include-archived", is_flag=True, help="Include archived projects")
@click.pass_context
def list_projects(ctx: click.Context, member_email: str, include_archived: bool) -> None:
    """List projects, newest first, one per line: id, status, type, data source, title - separated by tabs."""
    session_factory = ctx.obj.get("session_factory") if ctx.obj else None
    uow = bootstrap.bootstrap(session_factory=session_factory)
    with uow:
        member_user_id = None
        if member_email:
            member = uow.users.get_by_email(member_email)
            if not member:
                click.echo(click.style(f"✗ User with email '{member_email}' not found.", "red"), err=True)
                raise click.Abort()
            member_user_id = member.id

        listings = list_assemblies(uow, member_user_id=member_user_id, include_archived=include_archived)

    for listing in listings:
        assembly = listing.assembly
        click.echo(
            f"{assembly.id}\t{assembly.status.value}\t{assembly.project_type.value}\t"
            f"{listing.data_source or '-'}\t{assembly.title}"
        )


# The copy's type as `--type` names it. "demo" rather than the stored "dummy",
# which is how the interface says it.
CLONE_TYPES = {"live": ProjectType.LIVE, "template": ProjectType.TEMPLATE, "demo": ProjectType.DUMMY}


@projects.command("clone")
@click.argument("source_id", type=click.UUID)
@click.option("--user-email", required=True, help="Email of the admin doing the clone, who will manage the copy")
@click.option("--title", default="", help='Title for the copy (default: "<original title> (copy)")')
@click.option("--targets/--no-targets", default=True, help="Clone the targets, and the derived fields feeding them")
@click.option("--questions/--no-questions", default=True, help="Clone the registration questions")
@click.option("--registration/--no-registration", default=True, help="Clone the registration pages and their assets")
@click.option("--respondents", is_flag=True, help="Clone the respondents (only from a demo or training project)")
# Kept so that existing scripts still run: the project's type now decides whether
# its respondents may be cloned, so this flag no longer changes anything.
@click.option("--for-training-or-demo", is_flag=True, hidden=True)
@click.option(
    "--type",
    "clone_type",
    type=click.Choice(list(CLONE_TYPES)),
    default=None,
    help="What the copy is (default: live from a template, otherwise the original's type)",
)
# The same as --type template; kept for scripts written before --type.
@click.option("--as-template", is_flag=True, hidden=True)
@click.option("--preserve-respondent-status", is_flag=True, help="Keep respondent statuses instead of resetting")
@click.option("--team", is_flag=True, help="Clone the team members and their roles")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@click.pass_context
def clone_project(
    ctx: click.Context,
    source_id: uuid.UUID,
    user_email: str,
    title: str,
    targets: bool,
    questions: bool,
    registration: bool,
    respondents: bool,
    for_training_or_demo: bool,
    preserve_respondent_status: bool,
    team: bool,
    clone_type: str | None,
    as_template: bool,
    yes: bool,
) -> None:
    """Copy a project held in OpenDLP. Selection history is never copied.

    --type says what the copy is. Without it a template gives a live project,
    and anything else a copy of its own type. A demo or training project is
    never saved as a template. A live or template copy keeps the reply-to
    settings and leaves the question, first date and number to select blank; a
    demo copy takes those and blanks reply-to. Respondents are cloned only out
    of a demo or training project, into another one.
    """
    del for_training_or_demo  # accepted for old scripts; the project type decides now
    if as_template:
        if clone_type not in (None, "template"):
            _fail("--as-template asks for a template; leave it out, or use --type template alone.")
        clone_type = "template"
    options = CloneOptions(
        title=title,
        targets=targets,
        questions=questions,
        registration=registration,
        respondents=respondents,
        preserve_respondent_status=preserve_respondent_status,
        team=team,
        project_type=CLONE_TYPES[clone_type] if clone_type else None,
    )
    session_factory = ctx.obj.get("session_factory") if ctx.obj else None
    uow = bootstrap.bootstrap(session_factory=session_factory)
    try:
        validate_clone_options(options)
        # Checked before any prompt, and no transaction is held open while
        # waiting for the operator to answer.
        with uow:
            admin_id = _admin_id(uow, user_email)
            respondent_count = count_respondents_to_clone(uow, admin_id, source_id) if respondents else 0

        if (
            respondents
            and not yes
            and not click.confirm(
                f"This will copy {respondent_count} respondents. Confirm they contain no real personal data"
            )
        ):
            click.echo("Operation cancelled.")
            return

        with uow:
            result = clone_assembly(uow, admin_id, source_id, options)
            uow.commit()
    except AssemblyTitleTaken as e:
        _fail(f"{e.user_msg()}. Choose another title with --title.")
    except OpenDLPError as e:
        _fail(e.user_msg())

    _print_result(result)


@projects.command("set-type")
@click.argument("project_id", type=click.UUID)
@click.argument("project_type", type=click.Choice([t.value for t in ProjectType]))
@click.option("--user-email", required=True, help="Email of the admin making the change")
@click.option(
    "--confirm-no-real-personal-data",
    is_flag=True,
    help="State that a live project holds no real personal data, so it may become a demo or training project",
)
@click.pass_context
def set_project_type(
    ctx: click.Context, project_id: uuid.UUID, project_type: str, user_email: str, confirm_no_real_personal_data: bool
) -> None:
    """Change a project's type: live, template or dummy (demo or training).

    The same rules as the Project details page, except that a live project may
    become a demo or training project here, once --confirm-no-real-personal-data
    states that it holds no real personal data: the way to mark the demo
    projects made before there were types.
    """
    session_factory = ctx.obj.get("session_factory") if ctx.obj else None
    uow = bootstrap.bootstrap(session_factory=session_factory)
    try:
        with uow:
            admin_id = _admin_id(uow, user_email)
            assembly = change_project_type(
                uow,
                project_id,
                admin_id,
                ProjectType(project_type),
                confirmed_no_real_data=confirm_no_real_personal_data,
            )
    except OpenDLPError as e:
        _fail(e.user_msg())
    click.echo(click.style(f"✓ '{assembly.title}' is now {assembly.project_type.value}.", "green"))


def _fail(message: str) -> NoReturn:
    click.echo(click.style(f"✗ {message}", "red"), err=True)
    raise click.Abort()


def _admin_id(uow: AbstractUnitOfWork, email: str) -> uuid.UUID:
    user = uow.users.get_by_email(email)
    if not user:
        _fail(f"User with email '{email}' not found.")
    if not user.is_active or not has_global_permission(user, GlobalPermission.SEE_ALL_PROJECTS):
        _fail(f"User '{email}' must be an active user with the ADMIN role to clone projects.")
    return user.id


def _print_result(result: CloneResult) -> None:
    assembly = result.assembly
    click.echo(click.style(f"✓ Cloned as '{assembly.title}'", "green"))
    click.echo(f"  ID: {assembly.id}")
    click.echo(f"  Type: {assembly.project_type.value}")
    click.echo(f"  Backoffice: /backoffice/project/{assembly.id}")
    for page in result.registration_pages:
        label = page.name or page.language or "Registration page"
        click.echo(f"  {label}: /register/{page.url_slug} (short code {page.short_url_slug})")
    for part, count in result.counts.items():
        click.echo(f"  {part.replace('_', ' ')}: {count}")
