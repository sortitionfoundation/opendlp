"""ABOUTME: CLI commands for the target steward, behind the `steward` feature flag
ABOUTME: `steward mcp` serves the steward's tools over local HTTP, acting as one named admin"""

import click

from opendlp import bootstrap
from opendlp.feature_flags import has_feature

from .projects import _admin_id

DEFAULT_PORT = 8772


@click.group()
@click.pass_context
def steward(ctx: click.Context) -> None:
    """Target steward commands (needs FF_STEWARD=true)."""
    ctx.ensure_object(dict)


@steward.command("mcp")
@click.option("--user-email", required=True, help="Email of the admin the tools act as")
@click.option(
    "--port", default=DEFAULT_PORT, show_default=True, type=click.IntRange(1, 65535), help="Port on 127.0.0.1"
)
@click.pass_context
def mcp_server(ctx: click.Context, user_email: str, port: int) -> None:
    """Serve the steward's tools to an MCP client at http://127.0.0.1:PORT/mcp. Reads only; writes nothing."""
    if not has_feature("steward"):
        click.echo(click.style("✗ The steward is switched off: set FF_STEWARD=true to run it.", "red"), err=True)
        ctx.exit(1)
    try:
        from opendlp.entrypoints.mcp.server import serve  # noqa: PLC0415 - optional dependency group
    except ImportError:
        click.echo(
            click.style("✗ The MCP server needs the steward dependency group: uv sync --group steward", "red"),
            err=True,
        )
        ctx.exit(1)

    session_factory = ctx.obj.get("session_factory") if ctx.obj else None
    uow = bootstrap.bootstrap(session_factory=session_factory)
    with uow:
        admin_id = _admin_id(uow, user_email, purpose="to run the steward")

    click.echo(f"Steward MCP server for {user_email} at http://127.0.0.1:{port}/mcp - Ctrl-C to stop", err=True)
    serve(admin_id, port=port, session_factory=session_factory)
