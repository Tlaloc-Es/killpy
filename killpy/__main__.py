"""killpy CLI entry point: the ``cli`` click group and its subcommands."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.prompt import Confirm

from killpy.cleaner import Cleaner, CleanerError
from killpy.cli import TableApp
from killpy.commands._utils import partition_in_use
from killpy.commands.clean import clean_cmd
from killpy.commands.delete import delete_cmd
from killpy.commands.doctor import doctor_cmd
from killpy.commands.find import find_cmd
from killpy.commands.info import info_cmd
from killpy.commands.list import list_cmd
from killpy.commands.stats import stats_cmd
from killpy.files import format_size
from killpy.hints import maybe_star_hint
from killpy.intelligence.tracker import UsageTracker
from killpy.scanner import Scanner


def _run_delete_all(
    path: Path, excluded: set[str], yes: bool, force: bool = False
) -> None:
    """Scan and delete all discovered environments without launching the TUI."""
    console = Console()
    scanner = Scanner(excluded=excluded)
    cleaner = Cleaner(force=force)

    with Progress(
        SpinnerColumn(),
        TextColumn("[bold cyan]Scanning…"),
        console=console,
        transient=True,
    ):
        envs = scanner.scan(path)

    envs = partition_in_use(envs, force, console)

    if not envs:
        console.print("[yellow]No environments found.[/yellow]")
        return

    total_size = sum(e.size_bytes for e in envs)
    console.print(
        f"Found [bold]{len(envs)}[/bold] environment(s) totalling "
        f"[bold red]{format_size(total_size)}[/bold red]."
    )
    for env in envs:
        console.print(f"  [dim]{env.path}[/dim]  [cyan]{env.size_human}[/cyan]")

    if not yes:
        if not Confirm.ask(
            f"\nDelete all [bold]{len(envs)}[/bold] environments?", default=False
        ):
            console.print("Aborted.")
            return

    # Record this cleanup session up-front so `killpy stats --history` reflects
    # it; record_deletion() below updates the same record with the freed bytes.
    tracker = UsageTracker()
    try:
        tracker.record_scan_result(envs, path)
    except Exception:  # noqa: BLE001
        pass

    deleted = 0
    freed = 0
    errors = 0
    for env in envs:
        try:
            freed += cleaner.delete(env)
            deleted += 1
        except CleanerError as exc:
            console.print(f"  [red]✗ Failed to delete:[/red] {env.path}: {exc}")
            errors += 1

    console.print(
        f"\n[bold green]Done.[/bold green] Deleted {deleted}/{len(envs)} environment(s), "  # noqa: E501
        f"freed [bold]{format_size(freed)}[/bold]."
        + (f" [red]{errors} error(s).[/red]" if errors else "")
    )

    # Best-effort: update the history record created above with freed bytes.
    try:
        tracker.record_deletion(freed)
    except Exception:  # noqa: BLE001
        pass

    if errors:
        sys.exit(1)

    maybe_star_hint(freed, console)


def _print_version(ctx: click.Context, _param: click.Parameter, value: bool) -> None:
    """Eager ``--version`` callback: print the version and exit before any scan."""
    if not value or ctx.resilient_parsing:
        return
    # Same source as the TUI banner, including its "dev" fallback for a
    # checkout that was never installed (click.version_option would raise).
    click.echo(f"killpy {TableApp.get_app_version()}")
    ctx.exit()


@click.group(
    invoke_without_command=True,
    # Inherited by every subcommand, so `killpy list -h` works too.
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.option(
    "--path",
    default=Path.cwd,
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    help="Path to scan for virtual environments",
)
@click.option(
    "--exclude",
    "-E",
    default="",
    type=str,
    help='Comma-separated path patterns to exclude, e.g. "backups,legacy".',
)
@click.option(
    "--delete-all",
    "-D",
    is_flag=True,
    default=False,
    help="Scan and delete ALL found environments without launching the TUI.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip the confirmation prompt (use together with --delete-all).",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help=(
        "With --delete-all: also delete environments currently in use "
        "(flagged system-critical)."
    ),
)
@click.option(
    "--version",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=_print_version,
    help="Show the installed killpy version and exit.",
)
@click.pass_context
def cli(ctx, path: Path, exclude: str, delete_all: bool, yes: bool, force: bool):
    logging.basicConfig(level=logging.WARNING)
    excluded = (
        {p.strip() for p in exclude.split(",") if p.strip()} if exclude else set()
    )
    if not ctx.invoked_subcommand:
        if delete_all:
            _run_delete_all(path, excluded, yes, force)
        else:
            app = TableApp(root_dir=path, excluded=excluded)
            app.run()
            maybe_star_hint(app.bytes_release)


cli.add_command(clean_cmd, name="clean")
cli.add_command(list_cmd, name="list")
cli.add_command(delete_cmd, name="delete")
cli.add_command(stats_cmd, name="stats")
cli.add_command(doctor_cmd, name="doctor")
cli.add_command(find_cmd, name="find")
cli.add_command(info_cmd, name="info")


if __name__ == "__main__":
    cli()
