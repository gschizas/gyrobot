"""Web UI for onboarding, authenticated against LDAP.

Login sets a signed session cookie (``SessionMiddleware`` in ``webapp.main``)
holding the authenticated username; every onboarding form then drives the
same ``onboard``/``offboard`` Click commands used by chat, via
:func:`webapp.command_runner.run_bot_command`, using that username as the
requesting identity (see ``backend.approval``/``backend.configuration``
permission checks, matched against the ``$webui`` pseudo-channel).
"""
import functools
import logging
import re
import threading
import time
from typing import Optional

import requests
from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response

from backend.accounts.storage import LIVE_STATUSES, find_account_by_any_email, find_provisions_by_username, \
    get_account_by_email, get_provision, list_accounts_with_provisions, list_reinvitable_github, list_roles, \
    list_team_members, role_offered, search_accounts
from backend.integrations.crowd_api import CrowdApi
from backend.integrations.crowd_config import load_settings as load_crowd_settings
from backend.excel import rows_to_xlsx
from backend.people.crowd_accounts import unlinked_users as unlinked_crowd_users
from backend.people.jetbrains_accounts import account_license_ids
from backend.people.jetbrains_accounts import holders as jetbrains_holders
from backend.people.jetbrains_accounts import unlinked_holders as unlinked_jetbrains_holders
from backend.people.email_domains import allowed_email_domains, email_domain, is_allowed_email
from backend.integrations.github_api import GitHubApi
from backend.integrations.jetbrains_api import JetBrainsApi
from backend.people.ldap_directory import LdapDirectory, search_ready, verify_person
from backend.people.slack_accounts import pending_deactivations, unlinked_members
from backend.people.slack_directory import SlackDirectory
from backend.teams.team_mapping import normalize
from webapp import config
from webapp.auth import current_user, current_user_json, session_user
from webapp.auth_ldap import ldap_authenticate, login_placeholder
from webapp.cache import cached
from webapp.command_runner import CommandRunResult, run_bot_command  # noqa: F401 - the tests build results with it
from webapp.favicons import get_favicon
from webapp.link_pages import LinkPage, export_rows, link_row, page_context, submit_rows
from webapp.streaming import bulk_response, row_view
from webapp.templating import templates


logger = logging.getLogger('webapp.routers.web')

MAX_VALIDATE_USERNAMES = 100
SUGGEST_LIMIT = 10
# Alphanumerics or single hyphens, not starting/ending with a hyphen, max 39 chars
GITHUB_LOGIN_RE = re.compile(r'(?=.{1,39}$)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*')

# Every route on ``router`` requires a login (redirect to the login page); ``json_router`` answers 401 instead;
# only ``public_router`` is open.
router = APIRouter(tags=['web'], dependencies=[Depends(current_user)])
json_router = APIRouter(tags=['web'], dependencies=[Depends(current_user_json)])
public_router = APIRouter(tags=['web'])


def run_as_user(args: list[str], user: str) -> CommandRunResult:
    """Run a bot command as the logged-in web user, in the web UI's channel and team."""
    return run_bot_command(args, user_id=user, channel_name=config.web_channel_name(),
                           team_name=config.web_team_name())


# Simple declarative form definitions for each onboarding action. Keeping this
# data-driven avoids one template per action. The github 'team' field uses
# type 'team_tree' to render a selectable tree (see build_team_tree /
# form.html) instead of a plain text input.
FORMS = {
    'github': {
        'title': 'Onboard: GitHub Copilot',
        'fields': [
            {'name': 'username', 'label': 'GitHub username', 'required': True,
             'placeholder': 'GitHub Login, no @, no emails'},
            {'name': 'email', 'label': 'Email address', 'required': True},
            {'name': 'team', 'label': 'Team', 'required': True, 'type': 'team_tree',
             'placeholder': 'team-slug'},
            {'name': 'role', 'label': 'Role (optional)', 'required': False, 'type': 'role'},
        ],
    },
    'crowd': {
        'title': 'Onboard: Crowd',
        'fields': [
            {'name': 'username', 'label': 'Email address (or login)', 'required': True, 'email': True},
            {'name': 'team', 'label': 'Crowd group (or canonical team)', 'required': True, 'type': 'team_tree'},
            {'name': 'groups', 'label': 'Extra Crowd groups (optional, comma separated)', 'required': False},
        ],
    },
    'jetbrains': {
        'title': 'Onboard: JetBrains IntelliJ IDEA',
        'fields': [
            {'name': 'email', 'label': 'Email address', 'required': True},
            {'name': 'team_name', 'label': 'JetBrains team', 'required': True, 'type': 'jetbrains_team'},
        ],
    },
    'slack': {
        'title': 'Onboard: Slack',
        'fields': [
            {'name': 'email', 'label': 'Account (name or email address)', 'required': True, 'type': 'slack_account'},
            {'name': 'member_ids', 'label': 'Slack members', 'required': True, 'type': 'slack_members'},
        ],
    },
    'offboard': {
        'title': 'Offboard',
        'fields': [
            {'name': 'email', 'label': 'Email address', 'required': True},
            {'name': 'only', 'label': 'Only offboard from (leave all unticked for everything)', 'required': False,
             'type': 'checkboxes', 'options': [('github', 'GitHub'), ('crowd', 'Crowd'),
                                              ('jetbrains', 'JetBrains'), ('slack', 'Slack')]},
        ],
    },
}

OFFBOARD_RESOURCES = ('github', 'crowd', 'jetbrains', 'slack')

_current_user = session_user


def _github_team_tree() -> tuple[Optional[dict], Optional[str]]:
    """Fetch the GitHub Enterprise team hierarchy for the tree widget.

    Returns ``(tree, error)``: on failure (missing config, GitHub API/network
    error, etc.) ``tree`` is None and ``error`` holds a message to display,
    letting the form gracefully fall back to a plain text field.
    """
    try:
        return GitHubApi().build_team_tree(), None
    except Exception as ex:
        logger.warning(f"Failed to build GitHub team tree: {ex!r}")
        return None, f"Could not load the GitHub team list ({ex}); enter the team slug manually."


def _crowd_group_tree() -> tuple[Optional[dict], Optional[str]]:
    """The Crowd group hierarchy for the tree widget, as ``(tree, error)`` like :func:`_github_team_tree`."""
    try:
        return CrowdApi().build_group_tree(), None
    except Exception as ex:
        logger.warning(f"Failed to build the Crowd group tree: {ex!r}")
        return None, f"Could not load the Crowd group list ({ex}); enter the group name manually."


def _jetbrains_teams() -> tuple[Optional[list], Optional[str]]:
    """The JetBrains teams with their free licenses for the dropdown, as ``(teams, error)`` like
    :func:`_github_team_tree` (on failure the form falls back to a text field)."""
    try:
        return JetBrainsApi().get_teams(), None
    except Exception as ex:
        logger.warning(f"Failed to list the JetBrains teams: {ex!r}")
        return None, f"Could not load the JetBrains teams ({ex}); enter the team name manually."


def _jetbrains_options(user: str, teams: list) -> list[dict] | None:
    """For a team admin the rule does not list: one option per team they may request for (their own and the sibling
    peers), with the canonical team as the value (so the request stays within their scope) and the JetBrains team
    that holds its licenses in the label. ``None`` (the full list) for anyone the rule lists, or without admin teams."""
    from backend import team_admin
    from backend.teams.team_mapping import resolve_team
    from webapp import capabilities
    if capabilities.can_user(user, 'onboard_jetbrains'):
        return None
    admin = capabilities.web_admin_teams(user)
    if not admin:
        return None
    by_name = {t.name.lower(): t for t in teams}
    options = []
    for canonical in dict.fromkeys([*admin, *team_admin.peer_teams(admin)]):
        mapped = resolve_team('jetbrains', canonical)
        team = by_name.get((mapped or '').lower())
        if team:
            options.append({'value': canonical, 'team': team, 'label': f"{canonical} → {team.name}"})
    return options


def _github_email_placeholder() -> str:
    """Example email address for the bulk onboarding form, derived from the
    ``allowed_email_domains`` configured in ``config/organization.yml`` (falls back
    to a generic example if unset/unavailable)."""
    try:
        domains = allowed_email_domains()
    except Exception:
        domains = None
    domain = domains[0] if domains else 'example.com'
    return f'your-email-here@{domain}'


@public_router.get('/', include_in_schema=False)
def index(request: Request):
    return RedirectResponse(url=request.url_for('dashboard') if _current_user(request) else request.url_for('login_form'))


def _client_host(request: Request) -> str:
    return request.client.host if request.client else 'unknown'


def _login_page(request: Request, error: str | None, status_code: int = status.HTTP_200_OK):
    try:
        domains = allowed_email_domains()
    except Exception:
        domains = []
    return templates.TemplateResponse(
        request, 'login.html', {'error': error, 'placeholder': login_placeholder(domains)}, status_code=status_code)


@public_router.get('/login', include_in_schema=False)
def login_form(request: Request):
    if _current_user(request):
        return RedirectResponse(url=request.url_for('dashboard'), status_code=status.HTTP_302_FOUND)
    return _login_page(request, None)


@public_router.post('/login', include_in_schema=False)
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    if user := ldap_authenticate(username, password):
        logger.info(f"Login of {user} from {_client_host(request)}")
        request.session['user'] = user
        return RedirectResponse(url=request.url_for('dashboard'), status_code=status.HTTP_302_FOUND)
    logger.warning(f"Failed login for {username[:100]!r} from {_client_host(request)}")
    return _login_page(request, 'Invalid username or password', status.HTTP_401_UNAUTHORIZED)


@public_router.get('/logout', include_in_schema=False)
def logout(request: Request):
    if user := _current_user(request):
        logger.info(f"Logout of {user}")
    request.session.clear()
    return RedirectResponse(url=request.url_for('login_form'), status_code=status.HTTP_302_FOUND)


@router.get('/onboarding', include_in_schema=False)
def dashboard(request: Request):
    return templates.TemplateResponse(request, 'dashboard.html', {'user': _current_user(request), 'forms': FORMS})


@router.post('/admin/reload-permissions', include_in_schema=False)
def reload_permissions(request: Request):
    """Invalidate this web process's permission cache (the chat bot has its own, in another process)."""
    user = _current_user(request)
    result = run_as_user(['permissions', 'reload'], user)
    text = 'Permissions reloaded.' if result.success else (result.error or result.output or 'Reload failed.')
    request.session['flash'] = {'text': text, 'is_error': not result.success}
    return RedirectResponse(request.url_for('list_rules'), status_code=status.HTTP_303_SEE_OTHER)


@router.get('/onboarding/users', include_in_schema=False)
def users_page(request: Request):
    people = _people()
    return templates.TemplateResponse(request, 'users.html', {
        'user': _current_user(request), 'people': people, 'slack_url': _slack_workspace_url(),
        'crowd_url': _crowd_url()})


@router.get('/onboarding/users/export', include_in_schema=False)
def users_export(q: str = '', resource: str = '', status: str = ''):
    """The accounts as an Excel file, with the filters the page had (the same for the search text, resource and
    status; the page's per-column filters are not applied)."""
    rows = []
    for p in _people():
        account = p['account']
        provisions = [pr for pr in p['provisions']
                      if (not resource or pr.resource == resource) and (not status or pr.status == status)]
        if (resource or status) and not provisions:
            continue
        row = {'Name': account.name or '', 'Email': account.primary_email,
               'Additional emails': ', '.join(account.metadata.get('additional_emails', [])),
               'Team': account.team or '',
               'Roles': ', '.join(f'{team}: {role}' for team, role in p['roles']),
               'Provisions': '; '.join(
                   f"{pr.resource}: {pr.status}" + (f" ({pr.data['username']})" if pr.data.get('username') else '')
                   for pr in p['provisions'])}
        if q.strip().lower() in ' '.join(str(v) for v in row.values()).lower():
            rows.append(row)
    return _xlsx_response(rows, 'Users', 'Users', 'users.xlsx')


def _xlsx_response(rows: list[dict], sheet: str, table: str, filename: str) -> Response:
    return Response(rows_to_xlsx(rows, sheet, table),
                    media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'})


def _people() -> list[dict]:
    role_names = {r.key: r.display_name for r in list_roles(active_only=False)}
    roles: dict = {}
    for member in list_team_members():
        if member['role_key']:
            roles.setdefault(member['account_id'], []).append((member['team'], role_names.get(member['role_key'],
                                                                                              member['role_key'])))
    accounts = list_accounts_with_provisions()
    holder_rows = None
    if any(pr.resource == 'jetbrains' for _, provisions in accounts for pr in provisions):
        try:
            holder_rows = _load_jetbrains_holders(False)
        except Exception as ex:
            logger.info(f"No live JetBrains licenses for the users page: {ex!r}")
    people = []
    for account, provisions in accounts:
        licenses = account_license_ids(account, provisions, holder_rows) if holder_rows is not None else None
        if not licenses:  # no live data (or none under the account's addresses): the id stored in the provision
            licenses = [pr.data['license_id'] for pr in provisions if pr.resource == 'jetbrains'
                        and pr.data.get('license_id')]
        people.append({'account': account, 'provisions': provisions, 'roles': roles.get(account.id, []),
                       'jetbrains_licenses': licenses})
    return people


def _crowd_url() -> str | None:
    """The Crowd address for admin console links (``None`` when Crowd is not configured)."""
    try:
        return load_crowd_settings().crowd_url
    except Exception as ex:
        logger.info(f"No Crowd address for the users page: {ex!r}")
        return None


@functools.lru_cache(maxsize=1)
def _slack_workspace_url_cached(bucket: int) -> str | None:
    try:
        return SlackDirectory().workspace_url()
    except Exception as ex:
        logger.warning(f"Could not get the Slack workspace address: {ex!r}")
        return None


def _slack_workspace_url() -> str | None:
    """The Slack workspace address for profile links, looked up at most once an hour (``None`` if unavailable)."""
    return _slack_workspace_url_cached(int(time.time() // 3600))


ROLES_PAGE_SIZE = 100


def _team_picker_context() -> dict:
    team_tree, team_tree_error = _github_team_tree()
    return {'team_tree': team_tree, 'team_tree_error': team_tree_error,
            'team_options': GitHubApi.flatten_team_tree(team_tree) if team_tree else None}


@router.get('/onboarding/roles', include_in_schema=False)
def roles_page(request: Request, team: str = '', no_role: bool = False, page: int = 1):
    """People and their role per team, filtered by a canonical team (and the teams below it)."""
    team = normalize(team)
    roles = list_roles(active_only=False)
    members = [m for m in list_team_members(team) if not (no_role and m['role_key'])]
    pages = max(1, -(-len(members) // ROLES_PAGE_SIZE))
    page = max(1, min(page, pages))
    shown = members[(page - 1) * ROLES_PAGE_SIZE:page * ROLES_PAGE_SIZE]
    for m in shown:
        m['options'] = [(r.key, r.display_name + ('' if r.active else ' (retired)')) for r in roles
                        if role_offered(r, m['team']) and (r.active or r.key == m['role_key'])]
    return templates.TemplateResponse(request, 'roles.html', {
        'user': _current_user(request), 'members': shown, 'total': len(members), 'team': team, 'no_role': no_role,
        'page': page, 'pages': pages, 'first_index': (page - 1) * ROLES_PAGE_SIZE + 1,
        **_team_picker_context()})


@router.post('/onboarding/roles', include_in_schema=False)
async def roles_submit(request: Request):
    form_data = await request.form()
    user = _current_user(request)

    def rows():
        for email, team, old, role in zip(form_data.getlist('email'), form_data.getlist('team'),
                                          form_data.getlist('old'), form_data.getlist('role')):
            if role == old:
                continue  # unchanged rows are submitted too, only the changed ones are acted on
            result = run_as_user(['onboard', 'role', email, team, role or 'none'], user)
            yield row_view(email, f"{team}: {old or 'no role'} \u2192 {role or 'no role'}", result)
    return await bulk_response(request, user, rows, title='Roles', count_label='change(s) submitted',
                               back=request.url_for('roles_page'), back_label='Back to the roles')


@router.get('/onboarding/roles/definitions', include_in_schema=False)
def role_definitions_page(request: Request, team: str = ''):
    """The role definitions; with a team, only the roles that may be given in it."""
    team = normalize(team)
    roles = [r for r in list_roles(active_only=False) if not team or role_offered(r, team)]
    return templates.TemplateResponse(request, 'role_definitions.html', {
        'user': _current_user(request), 'roles': roles, 'team': team, **_team_picker_context()})


@router.post('/onboarding/roles/definitions', include_in_schema=False)
async def role_definitions_submit(request: Request):
    form_data = await request.form()
    user = _current_user(request)
    existing = {r.key: r for r in list_roles(active_only=False)}

    def rows():
        for i in form_data.getlist('row'):
            key, name = str(form_data.get(f'key_{i}', '')).strip().lower(), str(form_data.get(f'name_{i}', '')).strip()
            admin, active = f'admin_{i}' in form_data, f'active_{i}' in form_data
            prefix = normalize(str(form_data.get(f'prefix_{i}', '')))
            if not (key or name):
                continue  # blank new row
            old = existing.get(key)
            if old and (old.display_name, old.is_team_admin, old.active, old.team_prefix or '') == \
                    (name, admin, active, prefix):
                continue
            args = ['onboard', 'role-save', key, name, '--team-admin' if admin else '--no-team-admin',
                    '--active' if active else '--retired']
            if prefix:
                args += ['--prefix', prefix]
            result = run_as_user(args, user)
            yield row_view(key or '(no key)', name, result)
    return await bulk_response(request, user, rows, title='Roles', count_label='change(s) submitted',
                               back=request.url_for('role_definitions_page'),
                               back_label='Back to the role definitions')


@router.get('/onboarding/{action}', include_in_schema=False)
def onboarding_form(request: Request, action: str):
    form = FORMS.get(action)
    if not form:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    context = {'user': _current_user(request), 'action': action, **form}
    placeholder = _github_email_placeholder()
    context['fields'] = [{**f, 'placeholder': placeholder} if f.get('email') or f.get('type') is None
                         and f['name'] == 'email' else f for f in form['fields']]
    if action == 'github':
        context['team_tree'], context['team_tree_error'] = _github_team_tree()
        context['roles'] = [(r.key, r.display_name) for r in list_roles()]
    if action == 'crowd':
        context['team_tree'], context['team_tree_error'] = _crowd_group_tree()
    if action == 'jetbrains':
        context['jetbrains_teams'], context['jetbrains_teams_error'] = _jetbrains_teams()
        if context['jetbrains_teams']:
            context['jetbrains_options'] = _jetbrains_options(_current_user(request), context['jetbrains_teams'])
    return templates.TemplateResponse(request, 'form.html', context)


@router.post('/onboarding/{action}', include_in_schema=False)
async def onboarding_submit(request: Request, action: str):
    form_def = FORMS.get(action)
    if not form_def:
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    form_data = await request.form()
    args = _build_args(action, form_data)
    if args is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail='Invalid form data')

    user = _current_user(request)
    result = run_as_user(args, user)
    return templates.TemplateResponse(
        request, 'result.html', {'user': user, 'title': form_def['title'], 'result': result})


@json_router.post('/onboarding/github/validate-users', include_in_schema=False)
async def github_validate_users(request: Request):
    """Server-side check that GitHub usernames exist, for the onboarding forms' JS validation.

    Body: ``{"usernames": [...]}``. Returns ``{"results": {<input>: {"status": "ok"|"not_found"|"invalid"|"error",
    "login": <canonical login>, "message": ...}}}``. ``error`` means the lookup itself failed (e.g. rate limit),
    so the form shouldn't treat the username as wrong.
    """
    try:
        usernames = (await request.json())['usernames']
        if not isinstance(usernames, list) or not all(isinstance(u, str) for u in usernames):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JSONResponse({'error': 'Expected {"usernames": [...]}'}, status_code=status.HTTP_400_BAD_REQUEST)
    unique = list(dict.fromkeys(u.strip() for u in usernames if u.strip()))
    if len(unique) > MAX_VALIDATE_USERNAMES:
        return JSONResponse({'error': f'At most {MAX_VALIDATE_USERNAMES} usernames per request'},
                            status_code=status.HTTP_400_BAD_REQUEST)
    results = await run_in_threadpool(_check_github_usernames, unique)
    return {'results': results}


def _check_github_usernames(usernames: list[str]) -> dict[str, dict]:
    results: dict[str, dict] = {}
    github = GitHubApi()
    for username in usernames:
        # Also guards the URL built from the username in GitHubApi.get_user_details
        if not GITHUB_LOGIN_RE.fullmatch(username):
            results[username] = {'status': 'invalid', 'message': 'Not a valid GitHub username (no @, no email)'}
            continue
        try:
            results[username] = {'status': 'ok', 'login': github.get_user_details(username).get('login', username)}
        except requests.HTTPError as ex:
            if ex.response is not None and ex.response.status_code == 404:
                results[username] = {'status': 'not_found', 'message': 'GitHub user not found'}
            else:
                logger.warning(f"GitHub lookup failed for {username}: {ex}")
                results[username] = {'status': 'error', 'message': f'Could not check: {ex}'}
        except Exception as ex:
            logger.warning(f"GitHub lookup failed for {username}: {ex!r}")
            results[username] = {'status': 'error', 'message': f'Could not check: {ex}'}

    # Accounts that exist on GitHub but are already onboarded (per our database)
    found = [u for u, r in results.items() if r['status'] == 'ok']
    try:
        existing = {p.data.get('username', '').lower(): p for p in find_provisions_by_username('github', found)}
    except Exception as ex:
        logger.warning(f"Database lookup of existing provisions failed: {ex!r}")
        existing = {}
    for username in found:
        if provision := existing.get(results[username]['login'].lower()) or existing.get(username.lower()):
            results[username] = {
                'status': 'already_onboarded', 'login': results[username]['login'],
                'message': f"Already onboarded ({provision.status}, {provision.data.get('email', 'unknown email')})"}
    return results


@json_router.post('/onboarding/ldap/verify', include_in_schema=False)
async def ldap_verify_emails(request: Request, resource: str = 'crowd'):
    """Check email addresses (or logins) in the LDAP directory, for the onboarding forms.

    Body: ``{"emails": [...]}``. ``resource`` (``crowd`` or ``jetbrains``) is the provision that makes a person
    "already onboarded"; ``github`` and ``any`` only check the directory. Returns ``{"results": {<input>: {"status": "ok"|"not_found"|"already_onboarded"|
    "error", "mail", "given_name", "surname", "expected_given_name", "expected_surname", "mismatch", "message"}}}``.
    The expected names are the romanized Greek name; ``mismatch`` tells the form to offer editing the name.
    """
    if resource not in VERIFY_RESOURCES:
        return JSONResponse({'error': f"Unknown resource '{resource}'"}, status_code=status.HTTP_400_BAD_REQUEST)
    try:
        emails = (await request.json())['emails']
        if not isinstance(emails, list) or not all(isinstance(e, str) for e in emails):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JSONResponse({'error': 'Expected {"emails": [...]}'}, status_code=status.HTTP_400_BAD_REQUEST)
    unique = list(dict.fromkeys(e.strip() for e in emails if e.strip()))
    if len(unique) > MAX_VALIDATE_USERNAMES:
        return JSONResponse({'error': f'At most {MAX_VALIDATE_USERNAMES} addresses per request'},
                            status_code=status.HTTP_400_BAD_REQUEST)
    return {'results': await run_in_threadpool(_check_directory_emails, unique, resource)}


_suggest_lock = threading.Lock()
_suggest_directory: LdapDirectory | None = None


def _suggest_people(q: str):
    """The matches for ``q``, or ``None`` while too little is typed. One bound connection is kept for the process
    (an NTLM bind per keystroke is slow) and used by one request at a time; a stale one is replaced once."""
    global _suggest_directory
    with _suggest_lock:
        for attempt in (1, 2):
            if _suggest_directory is None:
                _suggest_directory = LdapDirectory()
            if not search_ready(q, _suggest_directory.settings.ldap):
                return None
            try:
                return _suggest_directory.suggest_people(q, SUGGEST_LIMIT)
            except Exception:
                _suggest_directory.close()
                _suggest_directory = None
                if attempt == 2:
                    raise


@json_router.get('/onboarding/ldap/suggest', include_in_schema=False)
async def ldap_suggest(q: str = ''):
    """Directory matches for the email typeahead: ``{"wait": bool, "people": [{mail, login, given_name, surname,
    greek_name, expected_name, mismatch}]}``. ``wait`` is true while too little was typed (see ``search_ready``)."""
    q = q.strip()[:100]
    try:
        people = await run_in_threadpool(_suggest_people, q)
    except Exception as ex:
        logger.warning(f"Directory suggestion failed: {ex!r}")
        return JSONResponse({'error': f'Could not search: {ex}'}, status_code=status.HTTP_502_BAD_GATEWAY)
    if people is None:
        return {'wait': True, 'people': []}
    return {'wait': False, 'people': [
        {'mail': p.mail, 'login': p.login, 'given_name': p.first_name, 'surname': p.last_name,
         'greek_name': f'{p.greek_first_name} {p.greek_last_name}'.strip(),
         'expected_name': f'{p.expected_first_name} {p.expected_last_name}'.strip(),
         'mismatch': p.name_mismatch} for p in people]}


VERIFY_RESOURCES = {  # resource -> (what the person already has, key of the provision data shown with it)
    'crowd': ('a Crowd user', 'username'),
    'jetbrains': ('a JetBrains license', 'team_name'),
    'github': None,  # directory check only: never "already onboarded" (non-blocking forms)
    'any': None,
}


def _check_directory_emails(emails: list[str], resource: str = 'crowd') -> dict[str, dict]:
    already, data_key = VERIFY_RESOURCES[resource] or (None, None)
    results: dict[str, dict] = {}
    try:
        directory = LdapDirectory()
    except Exception as ex:
        logger.warning(f"Directory is not available: {ex!r}")
        return {e: {'status': 'error', 'message': f'Could not check: {ex}'} for e in emails}
    try:
        for email in emails:
            try:
                person, error = verify_person(email, directory=directory)
            except Exception as ex:
                logger.warning(f"Directory lookup failed for {email}: {ex!r}")
                results[email] = {'status': 'error', 'message': f'Could not check: {ex}'}
                continue
            if error:
                results[email] = {'status': 'not_found', 'message': error}
                continue
            result = {'status': 'ok', 'mail': person.mail, 'given_name': person.first_name,
                      'surname': person.last_name, 'expected_given_name': person.expected_first_name,
                      'expected_surname': person.expected_last_name, 'mismatch': person.name_mismatch}
            try:
                account = get_account_by_email(person.mail) if already else None
                existing = get_provision(account.id, resource) if account else None
                if existing and existing.status in LIVE_STATUSES:
                    result.update(status='already_onboarded',
                                  message=f"Already has {already} ({existing.data.get(data_key, 'unknown')})")
            except Exception as ex:
                logger.warning(f"Database lookup of the {resource} provision of {email} failed: {ex!r}")
            results[email] = result
    finally:
        directory.close()
    return results


@json_router.get('/onboarding/slack/accounts', include_in_schema=False)
async def slack_find_accounts(q: str = ''):
    """Accounts whose name or email contains ``q`` (at least 2 characters), for the Slack form's autocomplete."""
    if len(q.strip()) < 2:
        return {'accounts': []}
    accounts = await run_in_threadpool(search_accounts, q)
    return {'accounts': [{'name': a.name, 'email': a.primary_email, 'team': a.team} for a in accounts]}


@json_router.get('/onboarding/slack/account', include_in_schema=False)
async def slack_account(email: str):
    """What the bot knows about the account of ``email`` (primary or additional address), for the Slack form."""
    return await run_in_threadpool(_slack_account_details, email)


def _slack_account_details(email: str) -> dict:
    account = find_account_by_any_email(email.strip())
    if account is None:
        return {'found': False}
    provision = get_provision(account.id, 'slack')
    data = provision.data if provision else {}
    return {
        'found': True, 'name': account.name, 'email': account.primary_email, 'team': account.team,
        'additional_emails': list(account.metadata.get('additional_emails', [])),
        'member_ids': list(data.get('member_ids', [])), 'slack_status': provision.status if provision else None}


@cached('slack_members', timeout=1800)
def _load_slack_members() -> list[dict]:
    """Workspace members, cached for 30 minutes per process (listing them takes several API calls)."""
    users = SlackDirectory().list_users()
    return sorted(({'id': u.id, 'name': u.name, 'email': u.email, 'deleted': u.deleted}
                   for u in users if not u.is_bot and u.id != 'USLACKBOT'),
                  key=lambda m: (m['deleted'], m['name'].lower()))


@json_router.get('/onboarding/slack/members', include_in_schema=False)
async def slack_members(refresh: bool = False):
    """The Slack workspace members (id, name, sign-in email, deactivated flag) for the member picker."""
    try:
        return {'members': await run_in_threadpool(_load_slack_members, refresh)}
    except Exception as ex:
        logger.warning(f"Failed to list the Slack members: {ex!r}")
        return JSONResponse({'error': f'Could not load the Slack members ({ex}); enter the ids manually.'},
                            status_code=status.HTTP_502_BAD_GATEWAY)


@router.get('/onboarding/favicon/{domain}', include_in_schema=False)
def favicon(domain: str):
    """The icon of an email domain (see ``webapp.favicons``), cached by the browser for a day."""
    icon = get_favicon(domain)
    if icon is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return Response(icon[0], media_type=icon[1], headers={'Cache-Control': 'private, max-age=86400'})


@router.get('/onboarding/slack/pending', include_in_schema=False)
async def slack_pending_page(request: Request):
    rows, error = [], None
    try:
        rows = await run_in_threadpool(pending_deactivations)
    except Exception as ex:
        logger.warning(f"Failed to list the pending Slack deactivations: {ex!r}")
        error = f'Could not load the list ({ex}).'
    workspace_url = await run_in_threadpool(_slack_workspace_url)
    return templates.TemplateResponse(request, 'slack_pending.html', {
        'user': _current_user(request), 'rows': rows, 'error': error,
        'slack_admin_url': workspace_url + '/admin' if workspace_url else None})


@router.get('/onboarding/slack/pending/export', include_in_schema=False)
async def slack_pending_export():
    try:
        pending = await run_in_threadpool(pending_deactivations)
    except Exception as ex:
        logger.warning(f"Failed to list the pending Slack deactivations: {ex!r}")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f'Could not load the list ({ex}).')
    rows = [{'Email': r['email'], 'Name': r['name'], 'Requested': r['requested_at'][:16].replace('T', ' '),
             'By': r['requested_by'], 'Accounts to deactivate': r['accounts'],
             'Checked against Slack': 'yes' if r['checked'] else 'no'} for r in pending]
    return _xlsx_response(rows, 'Slack to deactivate', 'SlackToDeactivate', 'slack-accounts-to-deactivate.xlsx')


def _unlinked_members_view(refresh: bool = False) -> tuple[list[dict], str | None]:
    """The unlinked Slack members with their domain flags, and an error text when Slack could not be read."""
    members, error = [], None
    try:
        members = [dict(m) for m in unlinked_members(_load_slack_members(refresh))]
    except Exception as ex:
        logger.warning(f"Failed to list the Slack members: {ex!r}")
        error = f'Could not load the Slack members ({ex}).'
    domains = allowed_email_domains()
    for m in members:
        m['own_domain'] = bool(m['email']) and is_allowed_email(m['email'], domains)
        m['domain'] = email_domain(m['email']) if '@' in m['email'] else ''
    return members, error


def filter_unlinked(members: list[dict], q: str = '', domain: str = '', deleted: bool = False) -> list[dict]:
    """The same filters as the page: text in the name, id or email; part of the email domain (or ``(no email)``);
    deactivated members only when asked for."""
    q, domain = q.strip().lower(), domain.strip().lower()

    def keep(m: dict) -> bool:
        if m['deleted'] and not deleted:
            return False
        if domain and not (m['domain'] == '' if domain == '(no email)' else domain in m['domain']):
            return False
        return not q or q in f"{m['name']} {m['id']} {m['email']}".lower()
    return [m for m in members if keep(m)]


@router.get('/onboarding/slack/unlinked', include_in_schema=False)
def slack_unlinked_form(request: Request, refresh: bool = False):
    members, error = _unlinked_members_view(refresh)
    return templates.TemplateResponse(request, 'slack_unlinked.html', {
        'user': _current_user(request), 'members': members, 'error': error, 'domains': allowed_email_domains()})


@router.get('/onboarding/slack/unlinked/export', include_in_schema=False)
def slack_unlinked_export(q: str = '', domain: str = '', deleted: bool = False):
    """The unlinked members as an Excel file, with the filters the page had."""
    members, error = _unlinked_members_view()
    if error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)
    rows = [{'Name': m['name'], 'Slack id': m['id'], 'Email': m['email'], 'Email domain': m['domain'],
             'Company email': 'yes' if m['own_domain'] else 'no', 'Deactivated': 'yes' if m['deleted'] else 'no'}
            for m in filter_unlinked(members, q, domain, deleted)]
    return _xlsx_response(rows, 'Slack members', 'SlackMembers', 'slack-members-without-account.xlsx')


@router.post('/onboarding/slack/unlinked', include_in_schema=False)
async def slack_unlinked_submit(request: Request):
    form_data = await request.form()
    user = _current_user(request)
    by_id = {m['id']: m for m in await run_in_threadpool(_load_slack_members, False)}
    domains = allowed_email_domains()

    def rows():
        for member_id in dict.fromkeys(form_data.getlist('member')):
            member = by_id.get(member_id)
            target = (form_data.get(f'account_{member_id}') or '').strip()
            if not target and member and member['email'] and is_allowed_email(member['email'], domains):
                target = member['email']  # no account chosen: a new account with the company email
            label = f"{member['name']} ({member_id})" if member else member_id
            if member is None or not target:
                yield row_view(label, error='Pick the account to add this Slack member to.')
            else:
                yield row_view(label, f"\u2192 {target}", run_as_user(
                    ['onboard', 'slack', 'add', target, member_id], user))
    return await bulk_response(request, user, rows, title='Slack members without an account',
                               back=request.url_for('slack_unlinked_form'))


@cached('crowd_users')
def _load_crowd_users() -> list[dict]:
    """All Crowd users, cached for 10 minutes per process (listing them takes one request per 1000 users)."""
    return sorted(CrowdApi().list_users(), key=lambda u: (not u.get('active', True), u.get('name', '').lower()))


CROWD_LINK_PAGE = LinkPage(
    source='Crowd', heading='Crowd users without an account',
    intro="""These Crowd users are not linked to any gyrobot account. The account is suggested when it has the user's
email, or an email whose part before the <code>@</code> is the username. Tick the ones to link and check the account of
each (an email, or search by name); an unknown email creates a new account. Nothing is created in Crowd. Each is queued
for approval like <code>onboard crowd link</code> in chat.""",
    filter_placeholder='Filter by username, name or email', columns=('Username', 'Name', 'Email'),
    field='crowd_user', table_id='crowd-users', form_route='crowd_unlinked_form',
    submit_route='crowd_unlinked_submit', command=('onboard', 'crowd', 'link'),
    items_label='users', empty_message='Every Crowd user is already linked to an account.',
    pick_error='Pick the account to link this Crowd user to.', show_inactive=True,
    export_route='crowd_unlinked_export')


def _crowd_link_rows(users: list[dict]) -> list[dict]:
    return [link_row(
        u['name'],
        [(u['name'], '' if u.get('active', True) else 'inactive'),
         u.get('display-name') or f"{u.get('first-name') or ''} {u.get('last-name') or ''}".strip(),
         u.get('email') or ''],
        u.get('suggestion'), u.get('matched_by'), inactive=not u.get('active', True)) for u in users]


@router.get('/onboarding/crowd/unlinked', include_in_schema=False)
def crowd_unlinked_form(request: Request, refresh: bool = False):
    context = page_context(CROWD_LINK_PAGE, _current_user(request),
                           lambda: unlinked_crowd_users(_load_crowd_users(refresh)), _crowd_link_rows, logger)
    return templates.TemplateResponse(request, 'unlinked_link.html', context)


@router.post('/onboarding/crowd/unlinked', include_in_schema=False)
async def crowd_unlinked_submit(request: Request):
    form_data = await request.form()
    user = _current_user(request)
    return await bulk_response(request, user, lambda: submit_rows(CROWD_LINK_PAGE, form_data, user, run_as_user),
                               title=CROWD_LINK_PAGE.heading, back=request.url_for('crowd_unlinked_form'))


@cached('jetbrains_holders')
def _load_jetbrains_holders() -> list[dict]:
    """The people holding a JetBrains license, cached for 10 minutes per process (every license is listed)."""
    return jetbrains_holders(JetBrainsApi().get_licenses(assigned=True))


JETBRAINS_LINK_PAGE = LinkPage(
    source='JetBrains', heading='JetBrains licenses without an account',
    intro="""These people hold a JetBrains license that no gyrobot account records. The account is suggested when it has
the holder's email, the same name, or an email whose part before the <code>@</code> is the holder's. Tick the ones to
link and check the account of each (an email, or search by name); the holder's email becomes another address of the
account, and an unknown email creates a new account. Nothing is assigned or changed in JetBrains. Each is queued for
approval like <code>onboard jetbrains link</code> in chat.""",
    filter_placeholder='Filter by email, name or team', columns=('Holder email', 'Name', 'JetBrains team'),
    field='holder', table_id='jetbrains-holders', form_route='jetbrains_unlinked_form',
    submit_route='jetbrains_unlinked_submit', command=('onboard', 'jetbrains', 'link'),
    items_label='licenses', empty_message='Every JetBrains license holder is already linked to an account.',
    pick_error='Pick the account to link this license to.', export_route='jetbrains_unlinked_export')


def _jetbrains_link_rows(holders: list[dict]) -> list[dict]:
    return [link_row(
        h['email'],
        [(h['email'], f"{h['licenses']} licenses" if h['licenses'] > 1 else ''), h['name'], h['team_name']],
        h.get('suggestion'), h.get('matched_by')) for h in holders]


@router.get('/onboarding/jetbrains/unlinked', include_in_schema=False)
def jetbrains_unlinked_form(request: Request, refresh: bool = False):
    context = page_context(JETBRAINS_LINK_PAGE, _current_user(request),
                           lambda: unlinked_jetbrains_holders(_load_jetbrains_holders(refresh)),
                           _jetbrains_link_rows, logger)
    return templates.TemplateResponse(request, 'unlinked_link.html', context)


@router.get('/onboarding/jetbrains/unlinked/export', include_in_schema=False)
async def jetbrains_unlinked_export(q: str = '', suggestion: str = '', inactive: bool = False):
    try:
        holders = await run_in_threadpool(lambda: unlinked_jetbrains_holders(_load_jetbrains_holders(False)))
    except Exception as ex:
        logger.warning(f"Failed to list the JetBrains licenses: {ex!r}")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f'Could not load the JetBrains licenses ({ex}).')
    rows = export_rows(JETBRAINS_LINK_PAGE, _jetbrains_link_rows(holders), q, suggestion, inactive)
    return _xlsx_response(rows, 'JetBrains licenses', 'JetBrainsLicenses', 'jetbrains-licenses-without-account.xlsx')


def _crowd_users_or_502() -> list[dict]:
    try:
        return unlinked_crowd_users(_load_crowd_users(False))
    except Exception as ex:
        logger.warning(f"Failed to list the Crowd users: {ex!r}")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f'Could not load the Crowd users ({ex}).')


@router.get('/onboarding/crowd/unlinked/export', include_in_schema=False)
async def crowd_unlinked_export(q: str = '', suggestion: str = '', inactive: bool = False):
    users = await run_in_threadpool(_crowd_users_or_502)
    rows = export_rows(CROWD_LINK_PAGE, _crowd_link_rows(users), q, suggestion, inactive)
    return _xlsx_response(rows, 'Crowd users', 'CrowdUsers', 'crowd-users-without-account.xlsx')


@router.post('/onboarding/jetbrains/unlinked', include_in_schema=False)
async def jetbrains_unlinked_submit(request: Request):
    form_data = await request.form()
    user = _current_user(request)
    return await bulk_response(request, user, lambda: submit_rows(JETBRAINS_LINK_PAGE, form_data, user, run_as_user),
                               title=JETBRAINS_LINK_PAGE.heading, back=request.url_for('jetbrains_unlinked_form'))


@router.get('/onboarding/crowd/bulk', include_in_schema=False)
def crowd_bulk_form(request: Request):
    team_tree, team_tree_error = _crowd_group_tree()
    return templates.TemplateResponse(request, 'bulk/crowd.html', {
        'user': _current_user(request), 'team_tree': team_tree, 'team_tree_error': team_tree_error,
        'email_placeholder': _github_email_placeholder()})


@router.post('/onboarding/crowd/bulk', include_in_schema=False)
async def crowd_bulk_submit(request: Request):
    form_data = await request.form()
    user = _current_user(request)

    def rows():
        for email, team, given_name, surname in zip(*(form_data.getlist(k) for k in (
                'email', 'team', 'given_name', 'surname'))):
            email, team, given_name, surname = email.strip(), team.strip(), given_name.strip(), surname.strip()
            if not (email or team):
                continue  # fully blank row - silently skipped
            if not (email and team):
                yield row_view(email or '(no email)', f'Team: {team}', error='Missing email or team.')
                continue
            args = ['onboard', 'crowd', email, team]
            for option, value in (('--given-name', given_name), ('--surname', surname)):
                if value:
                    args += [option, value]
            result = run_as_user(args, user)
            name = f'{given_name} {surname}'.strip()
            yield row_view(email, f"Team: {team}" + (f" \u00b7 Name: {name}" if name else ''), result)
    return await bulk_response(request, user, rows, title='Bulk onboard: Crowd', count_label='row(s) processed',
                               back=request.url_for('crowd_bulk_form'), back_label='Add more')


@router.get('/onboarding/github/bulk', include_in_schema=False)
def github_bulk_form(request: Request):
    team_tree, team_tree_error = _github_team_tree()
    team_options = GitHubApi.flatten_team_tree(team_tree) if team_tree else None
    return templates.TemplateResponse(request, 'bulk/github.html', {
        'user': _current_user(request), 'team_tree': team_tree, 'team_tree_error': team_tree_error,
        'team_options': team_options, 'email_placeholder': _github_email_placeholder(),
        'roles': [(r.key, r.display_name) for r in list_roles()],
    })


@router.post('/onboarding/github/bulk', include_in_schema=False)
async def github_bulk_submit(request: Request):

    form_data = await request.form()
    usernames = form_data.getlist('username')
    emails = form_data.getlist('email')
    teams = form_data.getlist('team')
    roles = form_data.getlist('role')

    user = _current_user(request)

    def rows():
        for username, email, team, role in zip(usernames, emails, teams, roles):
            username, email, team, role = username.strip(), email.strip(), team.strip(), role.strip()
            if not (username or email or team):
                continue  # fully blank row - silently skipped

            detail = f"Email: {email} \u00b7 Team: {team}" + (f" \u00b7 Role: {role}" if role else '')
            if not (username and email and team):
                yield row_view(username or '(no username)', detail,
                               error='Missing GitHub username, email, or team.')
                continue

            args = ['onboard', 'github', username, email, team]
            if role:
                args += ['--role', role]
            yield row_view(username, detail, run_as_user(args, user))
    return await bulk_response(request, user, rows, title='Bulk onboard: GitHub Copilot',
                               count_label='row(s) processed', back=request.url_for('github_bulk_form'),
                               back_label='Add more')


MISSING_EMAILS_TTL = 30 * 60  # seconds a finished scan stays cached
# One scan shared by all users; state is per process, so this assumes a single uvicorn worker.
_missing_job: dict = {}
_missing_lock = threading.Lock()


def _run_missing_job(job: dict):
    def progress(message, done, total):
        job.update(message=message, done=done, total=total)

    try:
        job['members'] = GitHubApi().get_members_without_email(progress)
        job['status'] = 'done'
    except Exception as ex:
        logger.warning(f"Failed to list GitHub members without an email: {ex!r}", exc_info=True)
        job.update(status='error', error=f"Could not load the GitHub members ({ex}).")
    job['finished'] = time.time()


def _missing_job_get(restart: bool = False) -> dict:
    """The current scan, starting a new one if there is none, it is stale, or ``restart`` is set."""
    global _missing_job
    with _missing_lock:
        job = _missing_job
        stale = job.get('status') != 'running' and time.time() - job.get('finished', 0) > MISSING_EMAILS_TTL
        if not job or stale or (restart and job.get('status') != 'running'):
            job = _missing_job = {'status': 'running', 'message': 'Starting', 'done': 0, 'total': 0,
                                  'members': [], 'error': None}
            threading.Thread(target=_run_missing_job, args=(job,), daemon=True).start()
        return job


@json_router.get('/onboarding/github/missing-emails/status', include_in_schema=False)
def missing_emails_status():
    job = _missing_job_get()
    return {k: job.get(k) for k in ('status', 'message', 'done', 'total', 'error')}


@router.get('/onboarding/github/missing-emails', include_in_schema=False)
def missing_emails_form(request: Request, refresh: bool = False):
    job = _missing_job_get(restart=refresh)
    context = {'user': _current_user(request), 'job': job, 'error': job.get('error'),
               'email_placeholder': _github_email_placeholder(), 'members': [], 'total_members': 0}
    if job['status'] == 'done':
        # All rows go to the page; filtering, sorting and paging happen in the browser so one submit covers them all
        context.update(members=job['members'], total_members=len(job['members']))
    return templates.TemplateResponse(request, 'missing_emails.html', context)


@router.post('/onboarding/github/missing-emails', include_in_schema=False)
async def missing_emails_submit(request: Request):

    form_data = await request.form()
    user = _current_user(request)
    submitted = set()

    def rows():
        for username, email in zip(form_data.getlist('username'), form_data.getlist('email')):
            username, email = username.strip(), email.strip()
            if not (username and email):
                continue  # nothing filled in for this user
            result = run_as_user(['onboard', 'github', 'set-email', username, email], user)
            submitted.add(username.lower())
            yield row_view(username, f"Email: {email}", result)
        with _missing_lock:
            if _missing_job.get('status') == 'done':
                _missing_job['members'] = [m for m in _missing_job['members']
                                           if m['login'].lower() not in submitted]
    return await bulk_response(request, user, rows, title='Missing emails', back=request.url_for('missing_emails_form'))


@router.get('/onboarding/github/reinvite', include_in_schema=False)
def reinvite_form(request: Request):
    people = list_reinvitable_github()
    return templates.TemplateResponse(request, 'reinvite.html', {'user': _current_user(request), 'people': people})


@router.post('/onboarding/github/reinvite', include_in_schema=False)
async def reinvite_submit(request: Request):

    form_data = await request.form()
    user = _current_user(request)

    def rows():
        for email in dict.fromkeys(e.strip() for e in form_data.getlist('email')):
            if not email:
                continue
            yield row_view(email, '', run_as_user(['onboard', 'github', 'reinvite', email], user))
    return await bulk_response(request, user, rows, title='Reinvite GitHub users',
                               back=request.url_for('reinvite_form'))


@router.get('/onboarding/move/bulk', include_in_schema=False)
def move_bulk_form(request: Request):
    team_tree, team_tree_error = _github_team_tree()
    team_options = GitHubApi.flatten_team_tree(team_tree) if team_tree else None
    return templates.TemplateResponse(request, 'bulk/move.html', {
        'user': _current_user(request), 'team_tree': team_tree, 'team_tree_error': team_tree_error,
        'team_options': team_options, 'email_placeholder': _github_email_placeholder(),
    })


@router.post('/onboarding/move/bulk', include_in_schema=False)
async def move_bulk_submit(request: Request):

    form_data = await request.form()
    user = _current_user(request)

    def rows():
        for email, team in zip(form_data.getlist('email'), form_data.getlist('team')):
            email, team = email.strip(), team.strip()
            if not (email or team):
                continue  # fully blank row - silently skipped

            if not (email and team):
                yield row_view(email or '(no email)', f'New team: {team}', error='Missing email or team.')
                continue

            yield row_view(email, f'New team: {team}', run_as_user(['onboard', 'move', email, team], user))
    return await bulk_response(request, user, rows, title='Bulk move to another team',
                               count_label='row(s) processed', back=request.url_for('move_bulk_form'),
                               back_label='Move more')


def _build_args(action: str, form_data) -> list[str] | None:
    if action == 'github':
        args = ['onboard', 'github', form_data['username'], form_data['email'], form_data['team']]
        if role := str(form_data.get('role') or '').strip():
            args += ['--role', role]
        return args
    if action == 'crowd':
        args = ['onboard', 'crowd', form_data['username'], form_data['team']]
        for group in str(form_data.get('groups') or '').split(','):
            if group.strip():
                args += ['--group', group.strip()]
        for field, option in (('given_name', '--given-name'), ('surname', '--surname')):
            if value := str(form_data.get(field) or '').strip():
                args += [option, value]
        return args
    if action == 'jetbrains':
        args = ['onboard', 'jetbrains', form_data['email'], form_data['team_name']]
        for field, option in (('given_name', '--given-name'), ('surname', '--surname')):
            if value := str(form_data.get(field) or '').strip():
                args += [option, value]
        return args
    if action == 'slack':
        member_ids = [m.strip() for value in form_data.getlist('member_ids') for m in str(value).split(',')
                      if m.strip()]
        if not member_ids:
            return None
        return ['onboard', 'slack', form_data['email'], *dict.fromkeys(member_ids)]
    if action == 'offboard':
        only = [r for r in OFFBOARD_RESOURCES if r in form_data.getlist('only')]
        return ['offboard', form_data['email'], *(f'--only-{r}' for r in only)]
    return None
