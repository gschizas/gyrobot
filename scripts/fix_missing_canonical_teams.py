#!/usr/bin/env python3
"""Find accounts with a GitHub team but no canonical team, and give them one.

Usage (from the repository root; reads the database and GitHub settings from .env.d/<env-name>.env):

    uv run python scripts/fix_missing_canonical_teams.py <env-name>           # report only
    uv run python scripts/fix_missing_canonical_teams.py <env-name> --apply   # set accounts.team

Looks at the accounts that have no team and a live GitHub provision. The candidate teams are the enterprise teams
the user is in on GitHub; if GitHub says nothing, the team stored in the provision is used. One candidate is used
as is. With several, the deepest one is used when all the others are above it (a person in a team and its parent
team); anything else is listed as ambiguous and left alone, to be set by hand (``onboard move``).
Changes are recorded in the account history. Costs one GitHub GraphQL read of all enterprise teams.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

import click

from backend.cli import gyrobot_env  # noqa: E402


def choose_team(candidates: list[str]) -> str | None:
    """The one team to use out of ``candidates`` (normalized slugs), or None when it is not clear."""
    from backend.teams.team_mapping import is_under

    unique = sorted(set(candidates))
    if len(unique) == 1:
        return unique[0]
    deepest = max(unique, key=len, default=None)
    if deepest and all(is_under(deepest, other) for other in unique):
        return deepest
    return None


@click.command(help=__doc__.split('\n\n', 1)[0])
@click.option('--apply', is_flag=True, help='write to the database (default: report only)')
@gyrobot_env
def main(apply: bool) -> None:
    from backend.accounts import storage
    from backend.integrations.github_api import GitHubApi
    from backend.teams.team_mapping import normalize

    print('Reading the enterprise teams from GitHub...')
    try:
        github_teams = GitHubApi().get_ent_team_logins()
    except Exception as e:
        print(f"Could not read the GitHub teams ({e}); using the teams stored in the provisions only.")
        github_teams = {}

    counts = {'fixed': 0, 'ambiguous': 0, 'none': 0}
    for provision in storage.get_provisions('github'):
        if provision.status not in storage.LIVE_STATUSES:
            continue
        account = storage.get_account(provision.account_id)
        if not account or (account.team or '').strip():
            continue
        username = str(provision.data.get('username') or '')
        on_github = [normalize(t) for t in github_teams.get(username.lower(), [])]
        stored = normalize(str(provision.data.get('team') or ''))
        candidates = on_github or ([stored] if stored else [])
        team = choose_team(candidates)
        source = 'GitHub' if on_github else 'provision'
        if team:
            print(f"{'set' if apply else 'would set':10} {account.primary_email:40} {username:25} -> {team} ({source})")
            if apply:
                storage.update_account(account.id, team=team)
            counts['fixed'] += 1
        elif candidates:
            print(f"{'ambiguous':10} {account.primary_email:40} {username:25} {', '.join(sorted(set(candidates)))}")
            counts['ambiguous'] += 1
        else:
            print(f"{'no team':10} {account.primary_email:40} {username:25} (none on GitHub or in the provision)")
            counts['none'] += 1

    print(f"\n{counts['fixed']} {'fixed' if apply else 'to fix'}, {counts['ambiguous']} ambiguous, "
          f"{counts['none']} without any team" + ('' if apply else "  -- report only, rerun with --apply to write"))


if __name__ == '__main__':
    main()
