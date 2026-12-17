"""Onboard / offboard commands.

Both are gated behind the generic approval queue (see ``backend.approval``): issuing
them enqueues a request that a designated approver must approve before the actual
provisioning runs. Provisioning itself is delegated to the provider stubs in
``backend.providers``.

Account metadata and provisioning state are persisted to PostgreSQL via account_storage
for tracking and deprovisioning workflows.
"""
PLUGIN = {'requires_files': ['config/github.yml'], 'requires_tables': ['accounts', 'approval_requests'], 'dependencies': ['treelib>=1.8.0', 'xkcdpass', 'jinja2', 'ldap3', 'romanize']}

import copy
import datetime
import json
import pathlib

import click

from backend.accounts.storage import (
    find_account_by_any_email, find_accounts_by_login, find_provisions_by_username, get_account,
    get_account_provisions, get_provision_history,
    get_account_by_email, set_provision_status, get_active_provisions
)
from backend.accounts import Provision
from backend.approval import requires_approval
from backend.team_admin import person_teams
from backend.arguments import extract_email
from backend.messaging.email_texts import system_names
from backend.messaging.offboard_text import email_context
from backend.messaging.outcomes import DONE, FAILED, NOTHING, Outcome
from backend.accounts.manager import refresh_manager
from backend.messaging.outcome_mail import note_onboarding, send_outcome_notice
from backend.providers import PROVIDERS, RESOURCE_LABELS
from backend.providers import slack_provision
from backend.people.email_domains import email_domain, is_allowed_email
from backend.people.slack_accounts import parse_member_id
from backend.people import slack_accounts
from commands import DefaultCommandGroup, gyrobot
from commands.extended_context import ExtendedContext

from commands.onboarding import crowd,github,jetbrains,roles,team


def _slack_summary(params: dict) -> str:
    member_ids = ', '.join(params.get('member_ids', []))
    return f"link Slack member IDs {member_ids} to {params['email']}"


def _slack_validate(params: dict, ctx: ExtendedContext | None = None) -> str | None:
    bad = [m for m in params.get('member_ids', []) if not parse_member_id(m)]
    return f"Not a Slack member ID: {', '.join(bad)}" if bad else None


def _offboard_summary(params: dict) -> str:
    only = _offboard_resources(params)
    return f"offboard {params['email']} ({', '.join(RESOURCE_LABELS[r] for r in only)})" if only \
        else f"offboard {params['email']} (all resources + Slack)"


OFFBOARD_RESOURCES = ('github', 'crowd', 'jetbrains', 'slack')


def _offboard_validate(params: dict, ctx: ExtendedContext | None = None) -> str | None:
    email = (extract_email(ctx, params['email']) if ctx else None) or params['email'].strip()
    params['email'] = email
    if '@' not in email:
        return f"{email} is not an email address."
    if not is_allowed_email(email):
        return f"Invalid Email Domain {email_domain(email)}."
    return None


def _offboard_resources(params: dict) -> list[str]:
    """The resources picked with the ``--only-*`` flags (empty means all)."""
    return [r for r in OFFBOARD_RESOURCES if params.get(f'only_{r}')]


@gyrobot.group('onboard')
@click.pass_context
def onboard(ctx: ExtendedContext):
    """Onboard a colleague for specific resources (queued for approval)"""
    ctx.ensure_object(dict)


@onboard.group('slack', cls=DefaultCommandGroup)
def slack_group():
    """Link Slack member IDs to a colleague's account, so offboarding finds every Slack account.

    Without a subcommand this is "add": bot onboard slack <email> <@mention or member ID> ...
    Slack itself onboards people when they sign in; this only records which Slack accounts are theirs.
    """


@slack_group.command('add', default_command=True)
@click.argument('email')
@click.argument('member_ids', nargs=-1, required=True)
@click.pass_context
@requires_approval(summarize=_slack_summary, validate=_slack_validate, request_notice=True, team_scope=person_teams())
def onboard_slack(ctx: ExtendedContext, email: str, member_ids: tuple):
    """Link Slack member IDs (or @mentions) to the account with this email.

    USAGE: bot onboard slack <email> <member_id|@mention> [...]

    Each Slack account's sign-in email is looked up and recorded too, and ids already linked are kept.
    """
    email = extract_email(ctx, email) or email.strip()
    ids = [parse_member_id(m) for m in member_ids]
    if not all(ids):
        message = _slack_validate({'member_ids': list(member_ids)})
        ctx.chat.send_text(message, is_error=True)
        return f"Error: {message}"

    outcome = slack_accounts.link(email, ids)
    message = f"linked {', '.join(ids)}"
    if outcome['emails']:
        message += f"; sign-in emails: {', '.join(sorted(set(outcome['emails'])))}"
    if outcome['unresolved']:
        message += f"; email not found for {', '.join(outcome['unresolved'])}"
    note_onboarding(ctx, 'slack', RESOURCE_LABELS['slack'], Outcome(message, DONE, 'linked', member_ids=ids),
                    email)
    result = [{'Resource': RESOURCE_LABELS['slack'], 'Result': message}]
    ctx.chat.send_table(title=f'Slack accounts of {email}', table=result)
    return f"{RESOURCE_LABELS['slack']}: {message}"


@slack_group.command('remove')
@click.argument('email')
@click.argument('member_ids', nargs=-1, required=True)
@click.pass_context
@requires_approval(summarize=lambda p: f"unlink Slack member IDs {', '.join(p['member_ids'])} from {p['email']}",
                   validate=_slack_validate)
def slack_remove(ctx: ExtendedContext, email: str, member_ids: tuple):
    """Unlink Slack member IDs from the account with this email (does not deactivate them).

    USAGE: bot onboard slack remove <email> <member_id|@mention> [...]
    """
    email = extract_email(ctx, email) or email.strip()
    ids = [parse_member_id(m) for m in member_ids]
    if not all(ids):
        message = _slack_validate({'member_ids': list(member_ids)})
        ctx.chat.send_text(message, is_error=True)
        return f"Error: {message}"
    removed = slack_accounts.unlink(email, ids)
    if removed is None:
        ctx.chat.send_text(f"{email} has no linked Slack accounts", is_error=True)
        return f"Error: {email} has no linked Slack accounts"
    message = f"unlinked {', '.join(removed) or 'nothing (not linked)'}"
    ctx.chat.send_text(f"{email}: {message}")
    return f"{RESOURCE_LABELS['slack']}: {message}"


@slack_group.command('pending')
@click.option('-x', '--excel', 'as_excel', is_flag=True, help='Send the table as an Excel file')
@click.pass_context
def slack_pending(ctx: ExtendedContext, as_excel: bool):
    """List offboarded people whose Slack accounts still have to be deactivated by an administrator.

    USAGE: bot onboard slack pending [-x]

    Slack is asked again each time; people whose accounts are all deactivated by now are closed and not listed.
    """
    rows = slack_accounts.pending_deactivations()
    if not rows:
        ctx.chat.send_text("No Slack accounts are waiting to be deactivated")
        return
    table = [{'Email': r['email'], 'Name': r['name'], 'Requested': r['requested_at'][:16].replace('T', ' '),
              'By': r['requested_by'], 'Accounts to deactivate': r['accounts'] + ('' if r['checked'] else ' (unchecked)')}
             for r in rows]
    ctx.chat.send_table(title='Slack accounts to deactivate', table=table, send_as_excel=as_excel)


@gyrobot.command('offboard')
@click.argument('email')
@click.option('--only-github', is_flag=True, help='Offboard only GitHub')
@click.option('--only-crowd', is_flag=True, help='Offboard only Crowd')
@click.option('--only-jetbrains', is_flag=True, help='Offboard only JetBrains')
@click.option('--only-slack', is_flag=True, help='Offboard only Slack')
@click.pass_context
@requires_approval(summarize=_offboard_summary, validate=_offboard_validate, team_scope=person_teams())
def offboard(ctx: ExtendedContext, email: str, only_github: bool = False, only_crowd: bool = False,
             only_jetbrains: bool = False, only_slack: bool = False):
    """Offboard a colleague: remove all licenses/entries and deactivate Slack.
    
    USAGE: bot offboard <email> [--only-github] [--only-crowd] [--only-jetbrains] [--only-slack]
    
    Reads all active provisions from storage and calls deprovision for each resource.
    The --only-* flags (combinable) limit it to the chosen resources; without them everything is offboarded.
    Only resources that were removed successfully are marked 'deprovisioned' (their stored data is kept);
    a failed one stays live, so the command can simply be run again after fixing the cause.
    """
    only = _offboard_resources({'only_github': only_github, 'only_crowd': only_crowd,
                                'only_jetbrains': only_jetbrains, 'only_slack': only_slack})
    wanted = set(only or OFFBOARD_RESOURCES)
    email = extract_email(ctx, email) or email.strip()
    account = get_account_by_email(email)
    if not account:
        ctx.chat.send_text(f"No account found for {email}", is_error=True)
        return f"Error: No account found for {email}"

    results = []
    outcomes = []
    done: list[Provision] = []
    provisions = [p for p in get_active_provisions(account.id) if p.resource in PROVIDERS]
    for unknown in {p.resource for p in get_active_provisions(account.id)} - set(PROVIDERS):
        ctx.logger.warning(f"Unknown resource type: {unknown}")
    if only:
        provisions = [p for p in provisions if p.resource in wanted]

    def record(resource: str, label: str, result, provision: Provision | None = None, chat: bool = True):
        if chat:
            results.append({'Resource': label, 'Result': str(result)})
        details = {k: v for k, v in (provision.data if provision else {}).items() if k in ('username', 'email')}
        outcomes.append({'resource': resource, 'label': label, 'message': str(result),
                         'status': getattr(result, 'status', DONE), 'kind': getattr(result, 'kind', ''),
                         'details': {**details, **getattr(result, 'details', {})}})

    for provision in provisions:
        if provision.resource == 'slack':
            continue  # handled below, together with Slack accounts that have no provision
        label = RESOURCE_LABELS[provision.resource]
        try:
            record(provision.resource, label, PROVIDERS[provision.resource].deprovision(ctx, provision), provision)
            done.append(provision)
        except Exception as e:
            ctx.logger.exception(f"Error deprovisioning {provision.resource} for {email}")
            record(provision.resource, label, Outcome(f"FAILED: {e}", FAILED, 'failed', error=str(e)), provision)

    for resource in ('github', 'crowd', 'jetbrains'):
        if resource in wanted and not any(p.resource == resource for p in provisions):
            record(resource, RESOURCE_LABELS[resource],
                   Outcome(f"No active {RESOURCE_LABELS[resource]} for {email}", NOTHING, 'no_provision'),
                   chat=False)  # the chat table lists what was found, not what was missing

    # Slack is attempted unless --only-* excludes it. A person can have several Slack accounts, so use every email
    # and member id known.
    slack_provisions = [p for p in provisions if p.resource == 'slack']
    emails = sorted({email, account.primary_email or email,
                     *account.metadata.get('additional_emails', []),
                     *(p.data['email'] for p in provisions if p.data.get('email')),
                     *(e for p in slack_provisions for e in p.data.get('emails', []))}, key=str.lower)
    member_ids = sorted({m for p in slack_provisions for m in p.data.get('member_ids', [])})
    try:
        if 'slack' in wanted:
            result = slack_provision.deactivate(ctx, emails, member_ids)
            record('slack', 'Slack account', result)
            if result.kind in ('already_deactivated', 'none_found'):
                done.extend(slack_provisions)  # an administrator finished it (or there is nothing left): close it
            elif result.kind == 'manual':
                if not slack_provisions:
                    # nothing links this person to Slack yet; record one so the pending list can follow it
                    slack_provisions = [set_provision_status(account.id, 'slack', 'active', {'emails': emails})]
                slack_accounts.mark_pending_deactivation(slack_provisions, ctx.chat.user_id)
    except Exception as e:
        ctx.logger.exception(f"Error deactivating Slack for {email}")
        record('slack', 'Slack account', Outcome(f"FAILED: {e}", FAILED, 'failed', error=str(e),
                                                 member_ids=member_ids, emails=emails))

    now = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
    for provision in done:
        data = {**provision.data, 'deprovisioned_at': now, 'deprovisioned_by': ctx.chat.user_id}
        set_provision_status(provision.account_id, provision.resource, 'deprovisioned', data)

    ctx.chat.send_table(title=f'Offboarded {email}', table=results)
    _notify_offboarding(ctx, account, email, outcomes)
    return '\n'.join(f"{row['Resource']}: {row['Result']}" for row in results)


def _notify_offboarding(ctx: ExtendedContext, account, email: str, outcomes: list[dict]) -> None:
    """Email the outcome to the configured recipients and the person's manager, copying the requester and the
    approver. Best effort."""
    try:
        context = email_context(outcomes, system_names(), email, account.name or email)
    except Exception as e:
        ctx.logger.warning(f"Could not build the offboarding notice for {email}: {e!r}")
        return
    send_outcome_notice(ctx, account, context)


def _find_by_login(ctx: ExtendedContext, login: str):
    """The account for a bare login: the part before the ``@`` of one of its emails, else a GitHub username.

    Returns the account, or None after telling the user why (nothing found, or several candidates).
    """
    login = login.strip().lstrip('@')
    accounts = find_accounts_by_login(login)
    source = 'email'
    if not accounts:
        by_id = {}
        for provision in find_provisions_by_username('github', [login], statuses=None):
            if account := get_account(provision.account_id):
                by_id[account.id] = account
        accounts, source = list(by_id.values()), 'GitHub username'
    if not accounts:
        ctx.chat.send_text(f"No account found for {login}", is_error=True)
        return None
    if len(accounts) > 1:
        ctx.chat.send_text(f"{login} matches several accounts by {source}; use the full email", is_error=True)
        ctx.chat.send_table(title=f'Accounts matching {login}', table=[
            {'Name': a.name or '', 'Primary email': a.primary_email, 'Canonical team': a.team or ''}
            for a in accounts])
        return None
    return accounts[0]


@onboard.command('whois')
@click.argument('email')
@click.pass_context
def onboard_whois(ctx: ExtendedContext, email: str):
    """Show everything stored about a person: account, every provision and the status history.

    EMAIL is the primary or an additional email address. Without an "@" it is taken as the part before the "@"
    of one of the emails, or else as a GitHub username. Read-only, not gated by approval.
    Aliases: info, show, lookup.

    USAGE: bot onboard whois <email|login>
    """
    full_email = extract_email(ctx, email)
    if full_email:
        email = full_email
        account = find_account_by_any_email(email)
        if not account:
            ctx.chat.send_text(f"No account found for {email}", is_error=True)
            return
    else:
        account = _find_by_login(ctx, email)
        if not account:
            return
        email = account.primary_email
    account = refresh_manager(account)
    metadata = dict(account.metadata)
    additional = metadata.pop('additional_emails', [])
    manager_name, manager_email = metadata.pop('manager_name', ''), metadata.pop('manager_email', '')
    fields = [
        {'Field': 'Name', 'Value': account.name or ''},
        {'Field': 'Primary email', 'Value': account.primary_email or ''},
        {'Field': 'Additional emails', 'Value': ', '.join(additional)},
        {'Field': 'Manager', 'Value': f"{manager_name} <{manager_email}>" if manager_email else ''},
        {'Field': 'Canonical team', 'Value': account.team or ''},
        {'Field': 'Created', 'Value': f"{account.created_at:%Y-%m-%d %H:%M}"},
        {'Field': 'Updated', 'Value': f"{account.updated_at:%Y-%m-%d %H:%M}"},
        {'Field': 'Account id', 'Value': str(account.id)},
    ]
    if metadata:
        fields.append({'Field': 'Other metadata', 'Value': json.dumps(metadata, ensure_ascii=False, default=str)})
    ctx.chat.send_table(title=f'Account of {email}', table=fields)

    provisions = get_account_provisions(account.id)
    if provisions:
        ctx.chat.send_table(title='Provisions', table=[
            {'Resource': RESOURCE_LABELS.get(p.resource, p.resource), 'Status': p.status,
             'Created': f"{p.created_at:%Y-%m-%d %H:%M}", 'Updated': f"{p.updated_at:%Y-%m-%d %H:%M}",
             'Provision id': str(p.id)}
            for p in provisions])
        # A table cannot hold a table, so each provision's data gets its own Field/Value table
        for p in provisions:
            if p.data:
                ctx.chat.send_table(title=f"{RESOURCE_LABELS.get(p.resource, p.resource)} data", table=[
                    {'Field': key, 'Value': value if isinstance(value, str)
                     else json.dumps(value, ensure_ascii=False, default=str)}
                    for key, value in p.data.items()])
    else:
        ctx.chat.send_text("No provisions.")

    history = get_provision_history(account.id)
    if history:
        ctx.chat.send_table(title='Status history', table=[
            {'When': f"{h['recorded_at']:%Y-%m-%d %H:%M}", 'Resource': RESOURCE_LABELS.get(h['resource'], h['resource']),
             'From': h['previous_status'] or '', 'To': h['status']}
            for h in history])


onboard.add_command(github.github_group)
for _alias_name in ('info', 'show', 'lookup'):
    _alias = copy.copy(onboard_whois)
    _alias.hidden = True
    onboard.add_command(_alias, _alias_name)
# Old top-level names, kept (hidden) for existing habits and scripts
for _old_name, _command in (('github_check', github.github_check), ('github_cancel', github.github_cancel)):
    _alias = copy.copy(_command)
    _alias.hidden = True
    onboard.add_command(_alias, _old_name)
if pathlib.Path('config/azdo.yml').exists():
    from commands.onboarding import azdo
    onboard.add_command(azdo.azdo)
    for _alias_name in ('devops', 'azuredevops'):
        _alias = copy.copy(azdo.azdo)
        _alias.hidden = True
        onboard.add_command(_alias, _alias_name)
    onboard.add_command(azdo.ado)
onboard.add_command(team.onboard_move)
onboard.add_command(roles.onboard_role)
onboard.add_command(roles.onboard_role_save)
onboard.add_command(crowd.crowd_group)
onboard.add_command(jetbrains.jetbrains_group)