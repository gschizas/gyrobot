#!/usr/bin/env python3
"""Load config/team_mapping.yml into the team_mappings table.

Usage (from the repository root; reads the database settings from .env.d/<env-name>.env):

    uv run python scripts/import_team_mapping.py <env-name>

Existing entries are updated to the file's values, entries only in the database are left alone, and each
change is recorded in the history as made by "import". Safe to run again. Once the table has rows the
file is no longer read by the bot.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

import click

from backend.cli import gyrobot_env  # noqa: E402


@click.command(help=__doc__.split('\n\n', 1)[0])
@gyrobot_env
def main() -> None:
    from backend.teams import team_mapping_admin
    created, updated = team_mapping_admin.import_file('import')
    print(f"{created} created, {updated} updated")


if __name__ == '__main__':
    main()
