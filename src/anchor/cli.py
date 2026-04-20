"""Anchor CLI entry point."""

import click

from anchor.storage import ensure_dirs
from anchor.commands.deadline import (
    add_deadline, list_deadlines, mark_done, edit_deadline, remove_deadline, slip_task,
)
from anchor.commands.daily import show_today, show_week, daily_log, checkin
from anchor.commands.block import generate_blocks
from anchor.commands.ingest import ingest_document
from anchor.commands.config_cmd import config_cmd, init_anchor, recur_group
from anchor.commands.context import export_context


@click.group()
@click.version_option(package_name="anchor")
def cli():
    """Anchor - personal deadline and executive function management."""
    ensure_dirs()


cli.add_command(init_anchor)
cli.add_command(add_deadline)
cli.add_command(list_deadlines)
cli.add_command(edit_deadline)
cli.add_command(mark_done)
cli.add_command(remove_deadline)
cli.add_command(slip_task)
cli.add_command(show_today)
cli.add_command(show_week)
cli.add_command(daily_log)
cli.add_command(checkin)
cli.add_command(generate_blocks)
cli.add_command(ingest_document)
cli.add_command(config_cmd)
cli.add_command(recur_group)
cli.add_command(export_context)


if __name__ == "__main__":
    cli()
