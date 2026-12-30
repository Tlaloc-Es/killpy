"""``killpy delete`` – non-interactively remove detected environments."""

from __future__ import annotations

import sys
from pathlib import Path

import click
from rich.console import Console

from killpy.cleaner import Cleaner, CleanerError
from killpy.commands._utils import ENV_TYPE, SIZE, filter_envs, partition_in_use
from killpy.files import format_size
from killpy.hints import maybe_star_hint
from killpy.intelligence.tracker import UsageTracker
from killpy.scanner import Scanner


@click.command("delete")
@click.option(
    "--path",
    default=Path.cwd,
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    help="Root directory to scan.",
)
@click.option(
    "--type",
    "types",
    type=ENV_TYPE,
    multiple=True,
    metavar="TYPE",
    help=(
        "Limit deletion to these environment types (repeatable). "
        "Example: --type venv --type conda"
    ),
)
@click.option(
    "--older-than",
    type=int,
    default=None,
    metavar="DAYS",
    help="Only delete environments not modified in the last N days.",
)
@click.option(
    "--min-size",
    type=SIZE,
    default=None,
    metavar="SIZE",
    help="Only delete environments at least this large (for example, 500MB or 1.5GB).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be deleted without actually deleting.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Skip confirmation prompt.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Also delete environments currently in use (flagged system-critical).",
)
def delete_cmd(  # noqa: PLR0913
    path: Path,
    types: tuple[str, ...],
    older_than: int | None,
    min_size: int | None,
    dry_run: bool,
    yes: bool,
    force: bool,
) -> None:
    """Delete detected Python environments under PATH.

    By default, shows a confirmation prompt before deleting.
    Use --dry-run to preview which environments would be removed.
    Environments currently in use (system-critical) are skipped
    unless --force is given.
    """
    console = Console()

    scanner = Scanner(types=set(types) if types else None)
    envs = scanner.scan(path)
    envs = filter_envs(envs, types or None, older_than, min_size)
    envs = partition_in_use(envs, force, console)

    if not envs:
        console.print("[yellow]No environments found matching the criteria.[/yellow]")
        return

    total_bytes = sum(e.size_bytes for e in envs)

    console.print(
        f"\nFound [bold]{len(envs)}[/bold] environment(s) — "
        f"[bold]{format_size(total_bytes)}[/bold] total\n"
    )
    for env in envs:
        flag = "[dim][dry-run][/dim] " if dry_run else ""
        console.print(
            f"  {flag}[red]{env.type}[/red]  {env.name}  {env.size_human}  {env.path}"
        )

    if dry_run:
        console.print("\n[bold yellow]Dry run — nothing deleted.[/bold yellow]")
        return

    if not yes:
        click.confirm(
            f"\nDelete {len(envs)} environment(s)? This cannot be undone.",
            abort=True,
        )

    # Record this cleanup session up-front so `killpy stats --history` reflects
    # it; record_deletion() below updates the same record with the freed bytes.
    tracker = UsageTracker()
    try:
        tracker.record_scan_result(envs, path)
    except Exception:  # noqa: BLE001
        pass

    cleaner = Cleaner(dry_run=False, force=force)
    freed = 0
    errors = 0

    for env in envs:
        try:
            freed += cleaner.delete(env)
            console.print(f"  [green]✓[/green] Deleted {env.name} ({env.size_human})")
        except CleanerError as exc:
            console.print(f"  [red]✗[/red] {env.name}: {exc}")
            errors += 1

    console.print(
        f"\n[bold green]Done.[/bold green] "
        f"Freed [bold]{format_size(freed)}[/bold]"
        + (f" — [red]{errors} error(s)[/red]" if errors else "")
    )

    # Best-effort: update the history record created above with freed bytes.
    try:
        tracker.record_deletion(freed)
    except Exception:  # noqa: BLE001
        pass

    if errors:
        sys.exit(1)

    maybe_star_hint(freed, console)
