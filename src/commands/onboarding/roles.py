import os
import re

import click

from backend.accounts.storage import get_account_by_email, list_roles, resolve_role, role_offered, save_role, \
    set_membership_role
from backend.approval import requires_approval
from backend.team_admin import teams_of
from backend.arguments import extract_email
from backend.teams.team_mapping import normalize
from commands.extended_context import ExtendedContext

if 'DATABASE_URL' not in os.environ:
    raise ImportError('DATABASE_URL not found in environment')

ROLE_KEY = re.compile(r'[a-z][a-z0-9_]{1,49}')
NO_ROLE = ('none', '-')


def _role_summary(params: dict) -> str:
    role = params['role'] if params['role'].lower() not in NO_ROLE else 'no role'
    return f"set the role of {params['email']} in team {params['team']} to {role}"


def _role_validate(params: dict, ctx: ExtendedContext) -> str | None:
    email = extract_email(ctx, params['email'])
    if not email:
        return f"'{params['email']}' is not a valid email address."
    params['email'] = email
    params['team'] = team = normalize(params['team'])
    if not team:
        return 'A team is required.'
    if not get_account_by_email(email):
        return f"No account found for {email}."
    if params['role'].strip().lower() in NO_ROLE:
        params['role'] = 'none'
        return None
    key = resolve_role(params['role'])
    if key is None:
        return f"Unknown role '{params['role']}'. Valid roles: {', '.join(r.key for r in list_roles())}."
    role = next(r for r in list_roles() if r.key == key)
    if not role_offered(role, team):
        return f"The role {key} is only offered for team {role.team_prefix} and the teams below it, not {team}."
    params['role'] = key
    return None


@click.command('role')
@click.argument('email')
@click.argument('team')
@click.argument('role')
@click.pass_context
@requires_approval(summarize=_role_summary, validate=_role_validate, team_scope=teams_of('team'))
def onboard_role(ctx: ExtendedContext, email: str, team: str, role: str):
    """Set the role of a colleague in a team ("none" removes it).

    TEAM is the canonical team (the GitHub enterprise team slug). The colleague is added to the team's members if
    they were not listed there yet; nothing is provisioned. ROLE is a role key or display name (see the roles page).

    USAGE: bot onboard role <email> <team> <role|none>
    """
    team = normalize(team)
    account = get_account_by_email(email)
    if not account:
        ctx.chat.send_text(f"No account found for {email}", is_error=True)
        return f"Error: No account found for {email}"
    role_key = None if role.strip().lower() in NO_ROLE else resolve_role(role)
    set_membership_role(account.id, team, role_key)
    message = f"{email}: role in {team} is now {role_key or 'none'}"
    ctx.chat.send_table(title=f'Role of {email}', table=[{'Resource': 'Role', 'Result': message}])
    return message


def _save_summary(params: dict) -> str:
    flags = ', '.join(filter(None, [
        'team admin' if params['team_admin'] else '', 'active' if params['active'] else 'retired',
        f"only for {params['prefix']}" if params['prefix'] else 'any team']))
    return f"save role {params['key']} ({params['name']}): {flags}"


def _save_validate(params: dict, ctx: ExtendedContext) -> str | None:
    params['key'] = params['key'].strip().lower()
    params['name'] = params['name'].strip()
    params['prefix'] = normalize(params['prefix'] or '')
    if not ROLE_KEY.fullmatch(params['key']):
        return 'The role key must be 2-50 characters: lowercase letters, digits and underscores, starting with a letter.'
    if not params['name']:
        return 'The role needs a display name.'
    return None


@click.command('role-save')
@click.argument('key')
@click.argument('name')
@click.option('--team-admin/--no-team-admin', 'team_admin', default=False, help='whoever holds it administers the team')
@click.option('--active/--retired', 'active', default=True, help='retired roles can no longer be given')
@click.option('--prefix', default='', help='only offer the role for this canonical team and the teams below it')
@click.pass_context
@requires_approval(summarize=_save_summary, validate=_save_validate)
def onboard_role_save(ctx: ExtendedContext, key: str, name: str, team_admin: bool, active: bool, prefix: str):
    """Create a role or replace its settings (roles are retired, never deleted).

    USAGE: bot onboard role-save <key> "<display name>" [--team-admin] [--retired] [--prefix <team>]
    """
    save_role(key, name, team_admin, active, normalize(prefix) or None)
    message = f"Role {key} saved: {_save_summary({'key': key, 'name': name, 'team_admin': team_admin, 'active': active, 'prefix': prefix})}"
    ctx.chat.send_table(title=f'Role {key}', table=[{'Resource': 'Role definition', 'Result': message}])
    return message
