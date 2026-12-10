import os

import click

from backend.accounts.storage import LIVE_STATUSES, get_account_by_email, get_active_provisions, \
    set_provision_status, update_account
from backend.approval import requires_approval
from backend.team_admin import both, person_teams, teams_of
from backend.arguments import extract_email
from backend.integrations.github_api import GitHubApi
from backend.providers import PROVIDERS, RESOURCE_LABELS
from backend.teams.team_mapping import normalize, resolve_team, resolve_teams
from commands.extended_context import ExtendedContext

if 'DATABASE_URL' not in os.environ:
    raise ImportError('DATABASE_URL not found in environment')


def _move_summary(params: dict) -> str:
    return f"move {params['email']} to team {params['team']} on all resources"


def _move_validate(params: dict, ctx: ExtendedContext) -> str | None:
    email = extract_email(ctx, params['email'])
    if not email:
        return f"'{params['email']}' is not a valid email address."
    params['email'] = email
    params['team'] = team = normalize(params['team'])
    account = get_account_by_email(email)
    if not account:
        return f"No account found for {email}."
    if not any(p.status in LIVE_STATUSES for p in get_active_provisions(account.id)):
        return f"{email} has no active provisions to move."
    if team not in {t['slug'].removeprefix('ent:') for t in GitHubApi().get_ent_teams()}:
        return f"Team {team} not found."
    return None


@click.command('move')
@click.argument('email')
@click.argument('team')
@click.pass_context
@requires_approval(summarize=_move_summary, validate=_move_validate, team_scope=both(teams_of('team'), person_teams()))
def onboard_move(ctx: ExtendedContext, email: str, team: str):
    """Move a colleague to another team on every resource they hold.

    TEAM is the canonical team, i.e. the GitHub enterprise team slug (without "ent:"). Each resource's own team
    is found through config/team_mapping.yml. The account's team is only updated if every resource succeeded;
    after fixing a failure the command can simply be run again.

    USAGE: bot onboard move <email> <team>
    """
    team = normalize(team)
    email = extract_email(ctx, email) or email.strip()
    account = get_account_by_email(email)
    if not account:
        ctx.chat.send_text(f"No account found for {email}", is_error=True)
        return f"Error: No account found for {email}"

    results = []
    failed = False
    for provision in get_active_provisions(account.id):
        if provision.status not in LIVE_STATUSES:
            continue
        label = RESOURCE_LABELS.get(provision.resource, provision.resource)
        provider = PROVIDERS.get(provision.resource)
        change_team = getattr(provider, 'change_team', None)
        if not change_team:
            results.append({'Resource': label, 'Result': 'Has no teams, nothing to do'})
            continue
        target = resolve_team(provision.resource, team)
        if not target:
            failed = True
            results.append({'Resource': label, 'Result': f"FAILED: no team mapping for {team}"})
            continue
        if getattr(provider, 'RECEIVES_ALL_TEAMS', False):
            target = resolve_teams(provision.resource, team)
        try:
            message = change_team(ctx, provision, target)
            set_provision_status(provision.account_id, provision.resource, provision.status, provision.data)
            results.append({'Resource': label, 'Result': message})
        except Exception as e:
            failed = True
            ctx.logger.exception(f"Error moving {email} to {target} on {provision.resource}")
            results.append({'Resource': label, 'Result': f"FAILED: {e}"})

    if failed:
        results.append({'Resource': 'Account', 'Result': f"Team left at {account.team or '(none)'}; fix and re-run"})
    else:
        update_account(account.id, team=team)
        results.append({'Resource': 'Account', 'Result': f"Team set to {team}"})

    ctx.chat.send_table(title=f'Moved {email} to {team}', table=results)
    return '\n'.join(f"{row['Resource']}: {row['Result']}" for row in results)
