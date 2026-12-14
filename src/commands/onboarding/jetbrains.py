import logging
import os

import click

from backend.accounts.storage import LIVE_STATUSES, find_account_by_any_email, get_account_by_email, \
    get_or_create_account, get_provision, get_provisions, set_provision_status
from backend.approval import requires_approval
from backend.team_admin import person_teams, teams_of
from backend.messaging.outcome_mail import note_onboarding
from backend.messaging.outcomes import DONE, Outcome
from backend.arguments import extract_email
from backend.integrations.crowd_config import load_settings
from backend.integrations.jetbrains_api import JetBrainsApi
from backend.people import jetbrains_accounts
from backend.people.ldap_directory import LdapDirectory
from backend.providers import ProvisionRequest, PROVIDERS, RESOURCE_LABELS
from backend.teams.team_mapping import resolve_team
from commands import DefaultCommandGroup
from commands.extended_context import ExtendedContext

if 'DATABASE_URL' not in os.environ:
    raise ImportError('DATABASE_URL not found in environment')


def _jetbrains_summary(params: dict) -> str:
    return f"onboard {params['email']} to JetBrains team {params['team_name']}"


def _jetbrains_validate(params: dict, ctx: ExtendedContext) -> str | None:
    email = extract_email(ctx, params['email'])
    if not email:
        return f"'{params['email']}' is not a valid email address."
    params['email'] = email

    account = get_account_by_email(email)
    existing = get_provision(account.id, 'jetbrains') if account else None
    if existing and existing.status in LIVE_STATUSES:
        return f"{email} already has a JetBrains license (team: {existing.data.get('team_name', 'unknown')})."

    # The argument is a canonical team (via config/team_mapping.yml) or else a JetBrains team name/slug/id
    requested = params['team_name']
    api = JetBrainsApi()
    mapped = resolve_team('jetbrains', requested)
    try:
        team = api.find_team(mapped or requested)
    except ValueError as first_error:
        if not mapped:
            return str(first_error)
        try:
            team = api.find_team(requested)
        except ValueError:
            return str(first_error)
    if team.unassigned_licenses < 1:
        return f"JetBrains team {team.name} has no free licenses left."
    params['team_name'] = team.name  # stored in the request, so the approver sees the real team
    _fill_names(params)
    return None


def _fill_names(params: dict) -> None:
    """Set the first and last name from the directory unless given; the license needs them, but a directory
    problem must not block the onboarding (JetBrains accepts empty names)."""
    given = (params.get('given_name') or '').strip()
    surname = (params.get('surname') or '').strip()
    if given and surname:
        params.update(given_name=given, surname=surname)
        return
    person = None
    directory = None
    try:
        directory = LdapDirectory(load_settings())
        person = directory.find_person(params['email'])
    except Exception as ex:
        logging.getLogger(__name__).warning(f"Could not look up the name of {params['email']}: {ex!r}")
    finally:
        if directory:
            directory.close()
    params['given_name'] = given or (person.first_name if person else '')
    params['surname'] = surname or (person.last_name if person else '')


@click.group('jetbrains', cls=DefaultCommandGroup)
def jetbrains_group():
    """JetBrains licenses: add (default), link"""


@jetbrains_group.command('add', default_command=True)
@click.argument('email')
@click.argument('team_name')
@click.option('--given-name', default=None, help='Given name, if the directory has it wrong')
@click.option('--surname', default=None, help='Surname, if the directory has it wrong')
@click.pass_context
@requires_approval(summarize=_jetbrains_summary, validate=_jetbrains_validate, request_notice=True,
                   team_scope=teams_of('team_name'))
def onboard_jetbrains(ctx: ExtendedContext, email: str, team_name: str, given_name: str | None = None,
                      surname: str | None = None):
    """Onboard a colleague for JetBrains IntelliJ IDEA.

    TEAM_NAME is a canonical team (mapped through config/team_mapping.yml) or a JetBrains team name, slug or id.
    The name for the license comes from the directory; the options override it.

    USAGE: bot onboard jetbrains <email> <team_name> [--given-name <name>] [--surname <name>]
    """
    display_name = f"{given_name} {surname}" if given_name and surname else email
    account_obj = ProvisionRequest(name=display_name, email=email, userid=email, team=team_name,
                                   provision_data={'given_name': given_name or '', 'surname': surname or ''})
    message = PROVIDERS['jetbrains'].provision(ctx, account_obj)

    provision_data = {'email': email, 'team_name': team_name, **account_obj.provision_data}
    account = get_or_create_account(primary_email=email, name=display_name)
    set_provision_status(account.id, 'jetbrains', 'active', provision_data)
    note_onboarding(ctx, 'jetbrains', RESOURCE_LABELS['jetbrains'], message, email, account.name)

    result = [{'Resource': RESOURCE_LABELS['jetbrains'], 'Result': message}]
    ctx.chat.send_table(title=f'Onboarded {email}', table=result)
    return f"{RESOURCE_LABELS['jetbrains']}: {message}"


def _link_summary(params: dict) -> str:
    holder = params.get('holder') or params['email']
    return f"link the JetBrains license of {holder} to {params['email']}"


def _holder_of(holder: str) -> dict | None:
    return next(iter(jetbrains_accounts.holders(JetBrainsApi().get_assigned_licenses(holder))), None)


def _link_validate(params: dict, ctx: ExtendedContext) -> str | None:
    email = extract_email(ctx, params['email'])
    if not email:
        return f"'{params['email']}' is not a valid email address."
    holder = (params.get('holder') or '').strip().lower() or email
    params['email'], params['holder'] = email, holder
    if _holder_of(holder) is None:
        return f"JetBrains has no license assigned to {holder}."
    if any((p.data.get('email') or '').lower() == holder for p in get_provisions('jetbrains')):
        return f"The license of {holder} is already linked to an account."
    account = find_account_by_any_email(email)
    existing = get_provision(account.id, 'jetbrains') if account else None
    if existing and existing.status in LIVE_STATUSES:
        return f"{email} already has a JetBrains license ({existing.data.get('email', 'unknown')})."
    return None


@jetbrains_group.command('link')
@click.argument('email')
@click.argument('holder', required=False)
@click.pass_context
@requires_approval(summarize=_link_summary, validate=_link_validate, request_notice=True, team_scope=person_teams())
def jetbrains_link(ctx: ExtendedContext, email: str, holder: str | None = None):
    """Record that a JetBrains license holder is the person with this account email. Assigns nothing in JetBrains.

    USAGE: bot onboard jetbrains link <email> [<holder>]

    HOLDER is the email the license is assigned to; it defaults to EMAIL. It is kept as another address of the
    account when it differs. Without an account, one is created.
    """
    email = extract_email(ctx, email) or email
    holder = (holder or email).strip().lower()
    license_holder = _holder_of(holder)
    if license_holder is None:
        message = f"JetBrains has no license assigned to {holder}."
        ctx.chat.send_text(message, is_error=True)
        return f"Error: {message}"
    account = jetbrains_accounts.link(email, license_holder, by=ctx.chat.user_id)
    message = f"linked the license of {holder} (team {license_holder['team_name']}) to {account.primary_email}"
    note_onboarding(ctx, 'jetbrains', RESOURCE_LABELS['jetbrains'], Outcome(message, DONE, 'linked'),
                    account.primary_email, account.name)
    ctx.chat.send_table(title=f'JetBrains license of {account.primary_email}',
                        table=[{'Resource': RESOURCE_LABELS['jetbrains'], 'Result': message}])
    return f"{RESOURCE_LABELS['jetbrains']}: {message}"

