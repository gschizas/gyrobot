#!/usr/bin/env python3
"""Find accounts whose team is empty now but was set earlier, using the account history, and restore it.

Usage (from the repository root; reads the database settings from .env.d/<env-name>.env):

    uv run python scripts/restore_lost_teams.py <env-name>           # report only
    uv run python scripts/restore_lost_teams.py <env-name> --apply   # set accounts.team back

For every account whose current team is empty, the latest earlier snapshot in ``account_history`` that had a team
is shown with the time it was recorded and the time the team was lost. ``--apply`` restores that team (the change is
recorded in the history). Accounts that never had a team are not listed; see fix_missing_canonical_teams.py.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

import click

from backend.cli import gyrobot_env  # noqa: E402

QUERY = """
SELECT a.id AS account_id, a.primary_email, last_set.team, last_set.recorded_at AS last_seen,
       lost.recorded_at AS lost_at
FROM accounts a
JOIN LATERAL (
    SELECT h.team, h.recorded_at FROM account_history h
    WHERE h.account_id = a.id AND nullif(btrim(h.team), '') IS NOT NULL
    ORDER BY h.recorded_at DESC, h.id DESC LIMIT 1
) last_set ON true
LEFT JOIN LATERAL (
    SELECT h.recorded_at FROM account_history h
    WHERE h.account_id = a.id AND nullif(btrim(h.team), '') IS NULL
      AND h.recorded_at >= last_set.recorded_at
    ORDER BY h.recorded_at, h.id LIMIT 1
) lost ON true
WHERE nullif(btrim(a.team), '') IS NULL
ORDER BY lower(a.primary_email)
"""


@click.command(help=__doc__.split('\n\n', 1)[0])
@click.option('--apply', is_flag=True, help='write to the database (default: report only)')
@gyrobot_env
def main(apply: bool) -> None:
    from sqlalchemy import text

    from backend.accounts import storage

    with storage._session() as session:
        rows = session.execute(text(QUERY)).mappings().all()

    for row in rows:
        lost = f"{row['lost_at']:%Y-%m-%d %H:%M}" if row['lost_at'] else 'unknown'
        print(f"{'restore' if apply else 'would restore':14} {row['primary_email']:40} {row['team']:35} "
              f"last set {row['last_seen']:%Y-%m-%d %H:%M}, lost {lost}")
        if apply:
            storage.update_account(row['account_id'], team=row['team'])

    print(f"\n{len(rows)} account(s) with a lost team" + ('' if apply else "  -- report only, rerun with --apply"))


if __name__ == '__main__':
    main()
