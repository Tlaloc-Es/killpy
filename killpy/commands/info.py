"""``killpy info`` – inspect Python version and installed packages for an env."""

from __future__ import annotations

import json
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from killpy.env_info import inspect_environment
from killpy.models import EnvironmentInfo


def _print_info(info: EnvironmentInfo, console: Console) -> None:
    """Render *info* as a Rich summary followed by an installed-packages table."""
    console.rule("[bold cyan]Environment Info[/bold cyan]")
    python_label = (
        f"[bold green]{escape(info.python_version)}[/bold green]"
        if info.python_version is not None
        else "[dim]unknown[/dim]"
    )
    console.print(
        f"  [bold]Path:[/bold]          {escape(str(info.path))}\n"
        f"  [bold]Python:[/bold]        {python_label}\n"
        f"  [bold]Size:[/bold]          [yellow]{info.size_human}[/yellow]\n"
        f"  [bold]Last modified:[/bold] {info.last_modified_str}\n"
        f"  [bold]Packages:[/bold]      [bold]{info.package_count}[/bold]"
    )

    if not info.packages:
        console.print("\n[dim]No installed packages found.[/dim]")
        return

    table = Table(
        title=f"Installed packages ({info.package_count})",
        show_lines=False,
    )
    table.add_column("Package", style="cyan")
    table.add_column("Version", style="green")

    for pkg in info.packages:
        table.add_row(escape(pkg.name), escape(pkg.version))

    console.print()
    console.print(table)


@click.command("info")
@click.argument(
    "env_path",
    metavar="ENV",
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Output as a JSON object.",
)
def info_cmd(env_path: Path, as_json: bool) -> None:
    """Show the Python version and installed packages for ENV."""
    try:
        info = inspect_environment(env_path)
    except (FileNotFoundError, NotADirectoryError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc

    if as_json:
        click.echo(json.dumps(info.to_dict(), indent=2))
        return

    _print_info(info, Console())
