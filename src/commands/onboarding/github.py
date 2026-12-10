import datetime
import re

import click
import requests
from treelib import Tree

from backend import bot_identity
from backend.accounts.storage import (find_account_by_any_email, find_provisions_by_any_username, find_provisions_by_github_id, get_account, get_account_by_email,
                                     get_provision, LIVE_STATUSES, REINVITABLE_STATUSES,
                                     find_provisions_by_username, get_last_status_times, get_or_create_account, get_pending_provisions,
                                     get_provisions, list_roles, rename_github_team, resolve_role, set_membership,
                                     set_provision_status, update_account)
from backend.accounts import Provision
from backend.approval import requires_approval
from backend.team_admin import person_teams, teams_of
from backend.arguments import extract_email
from backend.constants import TableFormat
from backend.people.email_domains import domain_in, is_allowed_email
from backend.messaging.email_logging import send_email
from backend.integrations.github_api import GitHubApi
from backend.people.ldap_directory import verify_person
from backend.accounts.manager import refresh_manager
from backend.messaging.outcome_mail import note_onboarding, notice_contacts
from backend.providers import ProvisionRequest, PROVIDERS, RESOURCE_LABELS
from backend.teams.team_mapping import normalize
from commands import DefaultCommandGroup
from commands.extended_context import ExtendedContext
from commands.team_columns import team_level_columns


def _github_summary(params: dict) -> str:
    role = f" as {params['role']}" if params.get('role') else ''
    name = f" ({params['given_name']} {params['surname']})" if params.get('given_name') and params.get('surname') else ''
    return f"onboard {params['username']}{name} to GitHub team {params['team']}{role}"


def _display_name(given_name: str | None, surname: str | None) -> str | None:
    return f"{given_name} {surname}" if given_name and surname else None


def _check_directory(params: dict, github: GitHubApi) -> str | None:
    """Verify the email in the directory (for the domains in ``ad_check_email_domains``) and resolve the person's name.

    On success ``params['email']`` is the directory's address and ``given_name``/``surname`` hold the names to use:
    the ones given on the command line, else the directory's.
    """
    if not domain_in(params['email'], github.ad_check_email_domains):
        return None
    try:
        person, error = verify_person(params['email'])
    except Exception as e:
        return f"Could not check {params['email']} in the directory: {e}"
    if error:
        return error
    params['email'] = person.mail
    params['given_name'] = (params.get('given_name') or '').strip() or person.first_name
    params['surname'] = (params.get('surname') or '').strip() or person.last_name
    return None


github_client: GitHubApi | None = None


def _send_invitation_email(ctx: ExtendedContext, username: str, email: str, team: str) -> str:
    """Email the invitee a bilingual note with the direct acceptance link.

    Never raises: the invitation was already sent, so a mail problem is only reported in the result text.
    """
    api = GitHubApi()
    if not api.send_invitation_email:
        return ''
    try:
        send_email(
            'github_invitation', to=email,
            subject='GitHub invitation / Πρόσκληση GitHub',
            bot_name=bot_identity.bot_name(),
            username=username, team=team, expiry_days=api.invitation_expiry_days,
            invitation_url=f"https://github.com/enterprises/{api.enterprise}/member_invitation")
    except Exception as e:
        ctx.logger.warning(f"Could not send invitation email to {email}: {e!r}")
        return f" (invitation email to {email} FAILED: {e})"
    return f" (invitation email sent to {email})"

def _github_validate(params: dict, ctx: ExtendedContext) -> str | None:
    # ensure GitHub username exists
    # ensure team is valid
    global github_client
    if github_client is None:
        github_client = GitHubApi()

    username = params['username']
    if params.get('role'):
        role_key = resolve_role(params['role'])
        if role_key is None:
            valid = ', '.join(r.key for r in list_roles())
            return f"Unknown role '{params['role']}'. Valid roles: {valid}."
        params['role'] = role_key
    params['team'] = params['team'].strip().lower().removeprefix('ent:')
    team = 'ent:' + params['team']

    try:
        user = github_client.get_user_details(username)
    except requests.exceptions.HTTPError as r:
        return f"User {username} not found.\n" + r.args[0]

    # Use the correct casing from the GitHub API response
    if 'login' in user:
        params['username'] = user['login']

    existing = find_provisions_by_username('github', [params['username']])
    if not existing and user.get('id'):
        # The account may have been onboarded under a previous username
        existing = find_provisions_by_github_id(user['id'])
    if existing:
        current = existing[0]
        return (f"User {params['username']} is already onboarded to GitHub "
                f"(status: {current.status}, email: {current.data.get('email', 'unknown')}).")

    teams = github_client.get_ent_teams()
    if team not in [t['slug'] for t in teams]:
        raise RuntimeError(f"Team {team} not found.")

    email = params['email']
    if extracted_email := extract_email(ctx, email):
        params['email'] = email = extracted_email

    if '@' in email:
        domain = email.split('@')[1]
        if not is_allowed_email(email, github_client.allowed_email_domains):
            raise RuntimeError(f"Invalid Email Domain {domain}.")
        return _check_directory(params, github_client)

    return None


@click.group('github', cls=DefaultCommandGroup)
def github_group():
    """Onboard a colleague for GitHub Copilot, check/cancel invitations, and inspect the GitHub enterprise.

    Without a subcommand this is "add": bot onboard github <username> <email> <team>

    Read-only lookups (not gated by approval): teams, members, pending-invitations, expired, whois.
    """


@github_group.command('teams')
@click.argument('team_prefix', required=False)
@click.option('-f', '--flat', is_flag=True, help='List the real teams (slugs) as a flat list, not a tree')
@click.pass_context
def github_teams(ctx: ExtendedContext, team_prefix: str | None, flat: bool):
    """Display the GitHub enterprise teams as a tree, optionally only those starting with TEAM_PREFIX.

    The parents of matching teams are shown too, to keep the tree readable.
    With --flat, only the real teams are listed, sorted, one slug per line.
    """

    def generate_tree(node_name, parent_node=None):
        # Check if this node is a leaf (has no children)
        is_leaf = node_name not in connections or len(connections[node_name]) == 0

        # Use different display based on whether it's a leaf
        display_name = f"📄 {node_name}" if is_leaf else f"📁 {node_name}"

        parent = tree.create_node(display_name, node_name.lower(), parent=parent_node)
        for branch_name in sorted(connections.get(node_name, []), key=lambda x: x.lower()):
            generate_tree(branch_name, parent)

    teams = GitHubApi().get_ent_teams()
    if team_prefix:
        prefix = team_prefix.lower().removeprefix('ent:')
        teams = [t for t in teams if t['slug'].lower().removeprefix('ent:').startswith(prefix)]
        if not teams:
            ctx.chat.send_text(f"No teams found starting with {team_prefix}.")
            return
    if flat:
        slugs = (t['slug'].removeprefix('ent:') for t in teams)
        ctx.chat.send_code('\n'.join(sorted(slugs, key=str.lower)))
        return
    connections, root_item, _slug_set = GitHubApi().build_team_connections(teams)

    tree = Tree()
    generate_tree(root_item)
    text = tree.show(key=lambda x: x.identifier, line_type='ascii-ex', stdout=False)

    ctx.chat.send_code(text)


@github_group.command("members")
@click.argument("team_slug")
@click.option('-x', '--excel', 'as_excel', is_flag=True, help='Send the result as an Excel file')
@click.pass_context
def github_team_members(ctx: ExtendedContext, team_slug: str, as_excel: bool):
    """Display members (login, email, team) of enterprise teams whose slug starts with TEAM_SLUG"""
    members = GitHubApi().get_ent_team_members_by_prefix(team_slug)

    if not members:
        ctx.chat.send_text(f"No members found for teams starting with {team_slug}.")
        return

    # Fall back to the email recorded when the bot onboarded the user
    missing = {m['login'] for m in members if not m['emails']}
    fallback: dict[str, str] = {}
    if missing:
        try:
            # Ordered by creation, so the most recent provision wins
            for provision in find_provisions_by_username('github', list(missing)):
                email = provision.data.get('email')
                if email:
                    fallback[provision.data['username'].lower()] = email
        except Exception:
            ctx.logger.warning('Could not look up fallback emails in the database', exc_info=True)

    table = []
    for m in sorted(members, key=lambda m: (m['team'], m['login'].lower())):
        if m['emails']:
            email, source = ', '.join(m['emails']), 'github'
        elif m['login'].lower() in fallback:
            email, source = fallback[m['login'].lower()], bot_identity.bot_name()
        else:
            email, source = '', ''
        table.append({'Username': m['login'], 'Email': email, 'Email source': source, 'Team': m['team']})
    ctx.chat.send_table(title=f'Members of teams starting with {team_slug}', table=table,
                        table_format=TableFormat.EXCEL if as_excel else TableFormat.TABLE,
                        formula_columns=team_level_columns)


@github_group.command("pending-invitations")
@click.argument("team_prefix", required=False)
@click.option('-x', '--excel', 'as_excel', is_flag=True, help='Send the result as an Excel file')
@click.pass_context
def github_pending_invitations(ctx: ExtendedContext, team_prefix: str | None, as_excel: bool):
    """Display pending invitations, optionally only for teams starting with TEAM_PREFIX"""
    invitations = GitHubApi().get_pending_invitations()

    if not invitations:
        ctx.chat.send_text("No pending invitations found.")
        return

    usernames = [invite['login'] for invite in invitations]

    db_rows = find_provisions_by_any_username(usernames)

    users_by_username = {p.data['username']: p for p in db_rows}
    for inv in invitations:
        user = users_by_username.get(inv['login'])
        if not user:
            continue
        inv['email'] = user.data['email']
        inv['team'] = user.data['team']

    if team_prefix:
        prefix = team_prefix.lower().removeprefix('ent:')
        # Only invitations made through the bot have a team on record
        invitations = [inv for inv in invitations if inv.get('team', '').lower().removeprefix('ent:').startswith(prefix)]
        if not invitations:
            ctx.chat.send_text(f"No pending invitations found for teams starting with {team_prefix}.")
            return

    title = 'Pending Invitations' + (f' (teams starting with {team_prefix})' if team_prefix else '')
    ctx.chat.send_table(title=title, table=invitations,
                        table_format=TableFormat.EXCEL if as_excel else TableFormat.TABLE,
                        formula_columns=team_level_columns)


@github_group.command('add', default_command=True)
@click.argument('username')
@click.argument('email')
@click.argument('team')
@click.option('-r', '--role', default=None, help='Optional role in the team (e.g. scrum_master)')
@click.option('--given-name', default=None, help='Given name, if the directory has it wrong')
@click.option('--surname', default=None, help='Surname, if the directory has it wrong')
@click.pass_context
@requires_approval(summarize=_github_summary, validate=_github_validate, request_notice=True,
                   team_scope=teams_of('team'))
def onboard_github(ctx: ExtendedContext, username: str, email: str, team: str, role: str | None,
                   given_name: str | None, surname: str | None):
    """Onboard a colleague for GitHub Copilot.

    For the domains in ad_check_email_domains the email is verified in the directory, which also supplies the
    person's name (the account name); --given-name/--surname override it.

    USAGE: bot onboard github [add] <username> <email> <team> [--role <role>] [--given-name <name>] [--surname <name>]
    """
    provision_data = {'username': username, 'email': email, 'team': team}
    try:
        provision_data.update(GitHubApi().get_user_ids(username))
    except Exception as e:
        # Not fatal: scripts/backfill_github_ids.py can fill the ids in later
        ctx.logger.warning(f"Could not look up GitHub id of {username}: {e}")

    # For now, provision via the stub (using email for ProviderAccount)
    # In real integration, the provider will populate node_id, login, enterprise_user_id
    account_obj = ProvisionRequest(name=email.split('@')[0], userid=username, email=email, team=team, role=role)
    outcome = PROVIDERS['github'].provision(ctx, account_obj)
    message = str(outcome)

    provision_data.update(account_obj.provision_data)
    provision_data.update(notice_contacts(ctx))

    # Store account and provision status
    display_name = _display_name(given_name, surname)
    account = get_or_create_account(primary_email=email, name=display_name, team=team)
    account = refresh_manager(account)
    if display_name and account.name != display_name:
        account = update_account(account.id, name=display_name) or account
    set_provision_status(account.id, 'github', 'invited', provision_data)
    set_membership(account.id, team, role)
    note_onboarding(ctx, 'github', RESOURCE_LABELS['github'], outcome, email, account.name)

    message += _send_invitation_email(ctx, username, email, team)

    result = [{'Resource': RESOURCE_LABELS['github'], 'Result': message}]
    ctx.chat.send_table(title=f'Onboarded {username}', table=result)
    return f"{RESOURCE_LABELS['github']}: {message}"


def _github_cancel_summary(params: dict) -> str:
    return f"cancel the GitHub invitation of {params['identifier']}"


def _resolve_cancellation(ctx: ExtendedContext, identifier: str) -> tuple[dict | None, Provision | None, str | None]:
    """Find what ``identifier`` (GitHub login, email or invitation id) refers to.

    Returns (pending GitHub invitation, invited provision in the database, error). Either of the first two may be
    missing (for example an invitation sent outside the bot, or one already withdrawn on GitHub).
    """
    wanted = (extract_email(ctx, identifier) or identifier).strip()
    lowered = wanted.lower()
    api = GitHubApi()

    invitations = api.find_pending_invitations(wanted)
    provisions = [p for p in get_pending_provisions('github', 'invited')
                  if lowered in {str(p.data.get(key) or '').lower() for key in ('invitation_id', 'username', 'email')}]

    if len(provisions) > 1:
        names = ', '.join(p.data.get('username', '?') for p in provisions)
        return None, None, f"'{wanted}' matches several invitations ({names}); use the GitHub login or invitation id."
    provision = provisions[0] if provisions else None

    if provision and not invitations:
        # Found through the database only: look for the matching invitation on GitHub
        for key in (provision.data.get('invitation_id'), provision.data.get('username')):
            if key and (invitations := api.find_pending_invitations(key)):
                break
    if len(invitations) > 1:
        names = ', '.join((i.get('invitee') or {}).get('login') or i.get('email') or i['id'] for i in invitations)
        return None, None, f"'{wanted}' matches several invitations on GitHub ({names}); use the invitation id."
    invitation = invitations[0] if invitations else None

    if not invitation and not provision:
        return None, None, f"No pending GitHub invitation found for '{wanted}'."
    if not invitation:
        username = provision.data.get('username')
        if username and username.lower() in api.enterprise_member_logins([username]):
            return None, None, (f"{username} has already accepted the invitation; "
                                f"use 'offboard {provision.data.get('email', '<email>')}' to remove access.")
    return invitation, provision, None


def _github_cancel_validate(params: dict, ctx: ExtendedContext) -> str | None:
    return _resolve_cancellation(ctx, params['identifier'])[2]


@github_group.command('cancel')
@click.argument('identifier')
@click.pass_context
@requires_approval(summarize=_github_cancel_summary, validate=_github_cancel_validate)
def github_cancel(ctx: ExtendedContext, identifier: str):
    """Cancel a pending GitHub invitation.

    IDENTIFIER is the GitHub login, the email address or the invitation id.

    USAGE: bot onboard github cancel <login|email|invitation_id>
    """
    invitation, provision, error = _resolve_cancellation(ctx, identifier)
    if error:
        ctx.chat.send_text(error, is_error=True)
        return f"Error: {error}"

    lines = []
    if invitation:
        lines.append(f"GitHub: {GitHubApi().cancel_invitation(invitation['id'])}")
    else:
        lines.append("GitHub: no pending invitation (already withdrawn or expired)")
    if provision:
        provision.data['cancelled_at'] = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
        provision.data['cancelled_by'] = ctx.chat.user_id
        set_provision_status(provision.account_id, 'github', 'cancelled', provision.data)
        lines.append(f"Database: provision of {provision.data.get('username')} marked as cancelled")
    else:
        lines.append("Database: no matching provision (invitation was not sent by the bot)")

    message = '\n'.join(lines)
    ctx.chat.send_text(message)
    return message


ANY_STATUS = LIVE_STATUSES + ('expired', 'cancelled', 'deprovisioned', 'failed')



def _find_reinvite_provision(ctx: ExtendedContext, params: dict) -> tuple[Provision | None, str | None]:
    """The GitHub provision of the account with ``params['email']`` (normalised in place), or an error."""
    email = params['email']
    if extracted := extract_email(ctx, email):
        params['email'] = email = extracted
    account = find_account_by_any_email(email)
    provision = account and get_provision(account.id, 'github')
    if not provision:
        return None, f"No GitHub provision found for {email}. Use 'onboard github <username> {email} <team>' instead."
    username = provision.data.get('username')
    if not username:
        return None, f"The GitHub provision of {email} has no username."
    if provision.status == 'invited':
        return None, f"{username} already has a pending invitation (see 'onboard github pending-invitations')."
    if provision.status not in REINVITABLE_STATUSES:
        return None, f"{username} cannot be reinvited: the provision is {provision.status}."
    return provision, None


def _reinvite_validate(params: dict, ctx: ExtendedContext) -> str | None:
    provision, error = _find_reinvite_provision(ctx, params)
    if error:
        return error
    username = provision.data['username']
    try:
        GitHubApi().get_user_details(username)
    except requests.exceptions.HTTPError as r:
        return f"GitHub user {username} not found (renamed or deleted?).\n" + r.args[0]
    return None


def _reinvite_summary(params: dict) -> str:
    return f"send a new GitHub invitation to {params['email']}"


@github_group.command('reinvite')
@click.argument('email')
@click.pass_context
@requires_approval(summarize=_reinvite_summary, validate=_reinvite_validate, team_scope=person_teams())
def github_reinvite(ctx: ExtendedContext, email: str):
    """Send a new GitHub invitation to someone whose invitation expired, was cancelled or failed.

    The username, team and role are taken from the existing provision; the previous values stay in the history.

    USAGE: bot onboard github reinvite <email>
    """
    params = {'email': email}
    provision, error = _find_reinvite_provision(ctx, params)
    if error:
        ctx.chat.send_text(error, is_error=True)
        return f"Error: {error}"

    data = provision.data
    username, team = data['username'], data.get('team', '')
    for stale in ('expired_at', 'cancelled_at', 'cancelled_by', 'accepted_at', 'assigned_at'):
        data.pop(stale, None)

    request = ProvisionRequest(name=params['email'].split('@')[0], userid=username, email=data.get('email', params['email']),
                               team=team)
    message = PROVIDERS['github'].provision(ctx, request)
    data.update(request.provision_data)
    data['reinvited_at'] = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
    data['reinvited_by'] = ctx.chat.user_id
    set_provision_status(provision.account_id, 'github', 'invited', data)

    message += _send_invitation_email(ctx, username, data.get('email', params['email']), team)
    ctx.chat.send_table(title=f'Reinvited {username}', table=[{'Resource': RESOURCE_LABELS['github'], 'Result': message}])
    return f"{RESOURCE_LABELS['github']}: {message}"


def _set_email_summary(params: dict) -> str:
    return f"record the email {params['email']} for existing GitHub user {params['username']}"


def _set_email_validate(params: dict, ctx: ExtendedContext) -> str | None:
    global github_client
    if github_client is None:
        github_client = GitHubApi()

    email = extract_email(ctx, params['email'])
    if not email:
        return f"'{params['email']}' is not a valid email address."
    params['email'] = email
    if not is_allowed_email(email, github_client.allowed_email_domains):
        return f"Invalid Email Domain {email.split('@')[1]}."

    try:
        user = github_client.get_user_details(params['username'])
    except requests.exceptions.HTTPError as r:
        return f"User {params['username']} not found.\n" + r.args[0]
    params['username'] = user.get('login', params['username'])

    if existing := find_provisions_by_username('github', [params['username']], statuses=ANY_STATUS):
        return (f"{params['username']} already has a GitHub provision (status: {existing[0].status}, "
                f"email: {existing[0].data.get('email', 'unknown')}).")
    if (account := get_account_by_email(email)) and get_provision(account.id, 'github'):
        return f"{email} already belongs to an account with a GitHub provision."
    return None


@github_group.command('set-email')
@click.argument('username')
@click.argument('email')
@click.pass_context
@requires_approval(summarize=_set_email_summary, validate=_set_email_validate)
def github_set_email(ctx: ExtendedContext, username: str, email: str):
    """Record the email of a GitHub user who is already a member but unknown to the bot.

    Creates (or reuses) the account for EMAIL and an active GitHub provision for USERNAME, the way the
    import script does. The team is recorded only if the user is in exactly one enterprise team.
    The users that need this are the blanks of "onboard github members"; the web UI lists them too.

    USAGE: bot onboard github set-email <username> <email>
    """
    api = GitHubApi()
    data = {'username': username, 'email': email, 'recorded_by': ctx.chat.user_id,
            'recorded_at': datetime.datetime.now(tz=datetime.timezone.utc).isoformat()}
    try:
        data.update(api.get_user_ids(username))
    except Exception as e:
        ctx.logger.warning(f"Could not look up GitHub id of {username}: {e}")

    team = None
    team_note = " (no single team, left empty)"
    try:
        teams = api.get_ent_team_logins().get(username.lower(), [])
        if len(teams) == 1:
            team = data['team'] = teams[0]
    except Exception as e:
        ctx.logger.warning(f"Could not look up the teams of {username}: {e}")
        team_note = " (the team lookup failed, left empty)"

    name = None
    try:
        if domain_in(email, api.ad_check_email_domains):
            person, _error = verify_person(email)
            name = person.display_name if person else None
    except Exception as e:
        ctx.logger.warning(f"Could not look up the name of {email} in the directory: {e}")
    account = get_or_create_account(primary_email=email, name=name, team=team)
    if name and account.name != name:
        account = update_account(account.id, name=name) or account
    set_provision_status(account.id, 'github', 'active', data)

    message = f"Recorded {email} for {username}" + (f" (team {team})" if team else team_note)
    ctx.chat.send_text(message)
    return message


def _team_move_check(params: dict) -> str | None:
    params['old_team'] = old = normalize(params['old_team'])
    params['new_team'] = new = normalize(params['new_team'])
    if not re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', new):
        return f"'{new}' is not a valid team name (lowercase letters, digits and dashes)."
    if old == new:
        return "The old and new team names are the same."
    slugs = {t['slug'].removeprefix('ent:').lower() for t in GitHubApi().get_ent_teams()}
    if new in slugs:
        # An earlier run may have renamed the team on GitHub and failed afterwards: allow finishing the database part
        return None if old not in slugs else f"Team {new} already exists."
    if old not in slugs:
        return f"Team {old} not found."
    return None


def _team_move_summary(params: dict) -> str:
    return f"rename GitHub team {params['old_team']} to {params['new_team']} and update the database"


@github_group.command('team-move')
@click.argument('old_team')
@click.argument('new_team')
@click.pass_context
@requires_approval(summarize=_team_move_summary, validate=lambda params, ctx: _team_move_check(params))
def github_team_move(ctx: ExtendedContext, old_team: str, new_team: str):
    """Rename a GitHub enterprise team and update the accounts and GitHub provisions that hold it.

    Both names are enterprise team slugs, without "ent:". Child teams (corp-red-alpha-xyz) are not renamed.
    Other resources' teams (JetBrains, Crowd) are untouched; update config/team_mapping.yml if it names the old team.
    If the team was already renamed on GitHub but the database update failed, running it again finishes the job.

    USAGE: bot onboard github team-move <old_team> <new_team>
    """
    params = {'old_team': old_team, 'new_team': new_team}
    if error := _team_move_check(params):
        ctx.chat.send_text(error, is_error=True)
        return f"Error: {error}"
    old, new = params['old_team'], params['new_team']

    api = GitHubApi()
    lines = []
    if old in {t['slug'].removeprefix('ent:').lower() for t in api.get_ent_teams()}:
        result = api.rename_ent_team(old, new)
        actual = result.get('slug', '').removeprefix('ent:')
        if actual != new:
            message = f"GitHub renamed the team, but its slug is now '{actual}', not '{new}'. Database not updated."
            ctx.chat.send_text(message, is_error=True)
            return f"Error: {message}"
        lines.append(f"GitHub: team {old} renamed to {new}")
    else:
        lines.append(f"GitHub: team {new} already exists, nothing to rename")

    accounts, provisions = rename_github_team(old, new)
    lines.append(f"Database: {accounts} account(s) and {provisions} GitHub provision(s) updated")

    message = '\n'.join(lines)
    ctx.chat.send_text(message)
    return message


@github_group.command('check')
@click.pass_context
def github_check(ctx: ExtendedContext):
    """Manually check pending GitHub invitations and auto-assign accepted users.

    This checks all pending GitHub provisioning invitations and attempts to assign
    users to their teams if their invitations have been accepted.

    USAGE: bot onboard github check
    """
    results = GitHubApi().check_github_invitations()

    summary_lines = [
        f"Total pending: {results['total_pending']}",
        f"Accepted & assigned: {len(results['accepted_and_assigned'])}",
        f"Expired: {len(results['expired'])}",
        f"Failed: {len(results['failed'])}",
        f"Errors: {len(results['errors'])}",
    ]

    if results['accepted_and_assigned']:
        summary_lines.append(f"✓ Assigned: {', '.join(results['accepted_and_assigned'])}")

    if results['expired']:
        summary_lines.append(f"⌛ Expired: {', '.join(results['expired'])}")

    if results['failed']:
        summary_lines.append("✗ Failed:")
        for item in results['failed']:
            summary_lines.append(f"  - {item['username']}: {item['error']}")

    if results['errors']:
        summary_lines.append("⚠ Errors:")
        for error in results['errors']:
            summary_lines.append(f"  - {error}")

    message = '\n'.join(summary_lines)
    ctx.chat.send_text(message)
    return message


@github_group.command('whois')
@click.argument('username')
@click.pass_context
def github_whois(ctx: ExtendedContext, username: str):
    """Find who a GitHub username belongs to, from the bot's database.

    Searches only the GitHub provisions (any status, including expired or deprovisioned ones), then shows
    the account each belongs to. The reverse of "bot onboard whois <email>". Read-only, not gated by approval.

    USAGE: bot onboard github whois <username>
    """
    username = username.strip().lstrip('@')
    provisions = find_provisions_by_username('github', [username], statuses=None)
    if not provisions:
        ctx.chat.send_text(f"No GitHub provision found for {username}", is_error=True)
        return

    table = []
    for provision in provisions:
        account = get_account(provision.account_id)
        table.append({'Username': provision.data.get('username', ''), 'Status': provision.status,
                      'Provision team': provision.data.get('team', ''),
                      'Provision email': provision.data.get('email', ''),
                      'Account': account.name or '' if account else '',
                      'Account email': account.primary_email if account else '',
                      'Canonical team': account.team or '' if account else '',
                      'Updated': f"{provision.updated_at:%Y-%m-%d %H:%M}"})
    ctx.chat.send_table(title=f'GitHub user {username}', table=table)


@github_group.command('expired')
@click.argument('team_prefix', required=False)
@click.option('-x', '--excel', 'as_excel', is_flag=True, help='Send the result as an Excel file')
@click.pass_context
def github_expired(ctx: ExtendedContext, team_prefix: str | None, as_excel: bool):
    """List GitHub invitations that expired without being accepted.

    Expired invitations no longer exist on GitHub, so they come from the bot's database.
    Optionally only for teams starting with TEAM_PREFIX.

    USAGE: bot onboard github expired [team_prefix] [-x]
    """
    prefix = team_prefix.lower().removeprefix('ent:') if team_prefix else ''
    invited_at = get_last_status_times('github', 'invited')
    expired_at = get_last_status_times('github', 'expired')

    def local_time(moment: datetime.datetime | None):
        # Excel has no time zones: use the server's local time, and real datetimes so that Excel sorts them as such
        if moment is None:
            return None
        moment = moment.astimezone().replace(tzinfo=None, microsecond=0)
        return moment if as_excel else moment.strftime('%Y-%m-%d %H:%M')

    table = []
    for provision in get_provisions('github'):
        data = provision.data
        team = data.get('team', '')
        if provision.status != 'expired' or not team.lower().removeprefix('ent:').startswith(prefix):
            continue
        # History first; accounts imported without history fall back to what the provision itself recorded
        stored_expiry = data.get('expired_at')
        table.append({'Username': data.get('username', ''), 'Email': data.get('email', ''), 'Team': team,
                      'Invited': local_time(invited_at.get(provision.account_id) or provision.created_at),
                      'Expired': local_time(expired_at.get(provision.account_id) or
                                            (datetime.datetime.fromisoformat(stored_expiry) if stored_expiry else None)),
                      '_sort': expired_at.get(provision.account_id)
                               or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)})

    if not table:
        suffix = f' for teams starting with {team_prefix}' if team_prefix else ''
        ctx.chat.send_text(f"No expired invitations found{suffix}.")
        return

    table.sort(key=lambda row: row['_sort'], reverse=True)
    for row in table:
        del row['_sort']
    title = 'Expired Invitations' + (f' (teams starting with {team_prefix})' if team_prefix else '')
    ctx.chat.send_table(title=title, table=table,
                        table_format=TableFormat.EXCEL if as_excel else TableFormat.TABLE,
                        formula_columns=team_level_columns)
