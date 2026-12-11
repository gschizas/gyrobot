"""Web UI page for managing the ``permission_rules`` table.

Access is itself governed by a permission rule (function name :data:`MANAGE_FUNCTION`, global
environment, access ``run``), matched against the web UI pseudo-channel like every other
web action. Denies by default when the rule is missing. Every change is audited in
``permission_rules_history`` and invalidates this process's permission cache.
"""
import json
import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse

from backend import permissions
from backend.permissions import admin
from backend.people.ldap_directory import LdapDirectory
from backend.people.slack_directory import SlackDirectory
from webapp import config
from webapp.auth import current_user
from webapp.capabilities import MANAGE_FUNCTION, can_user, rule_allows, user_rules
from webapp.templating import templates

logger = logging.getLogger('webapp.routers.permissions')

FUNCTION_NAME_RE = re.compile(r'[\w.]+:\w+|[\w.]*\*')
ACCESS_RE = re.compile(r'run|approve')
GROUP_NAME_RE = re.compile(r'[\w.-]+')


def manager(user: str = Depends(current_user)) -> str:
    """The logged-in user, if allowed to manage rules (HTTP 403/503 otherwise)."""
    try:
        allowed = can_user(user, MANAGE_FUNCTION, strict=True)
    except RuntimeError as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))
    if not allowed:
        logger.warning(f"{user} tried to manage permission rules without being allowed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="You don't have permission to manage permission rules.")
    return user


router = APIRouter(prefix='/admin/permissions', tags=['web'], dependencies=[Depends(manager)])


def _flash(request: Request, text: str, is_error: bool = False) -> None:
    request.session['flash'] = {'text': text, 'is_error': is_error}


def _lines(value: str) -> list[str]:
    return list(dict.fromkeys(line.strip() for line in value.splitlines() if line.strip()))


def _parse_form(function_name: str, environment: str, access: str, users: str, channels: str,
                extra: str) -> tuple[dict, list[str]]:
    errors = []
    function_name, environment, access = function_name.strip(), environment.strip(), access.strip()
    if not FUNCTION_NAME_RE.fullmatch(function_name):
        errors.append("Function name must look like 'package.module:function', or end in * for a wildcard "
                      "(e.g. 'commands.onboarding.*').")
    if not ACCESS_RE.fullmatch(access):
        errors.append("Access must be run or approve.")
    extra_value = {}
    if extra.strip():
        try:
            extra_value = json.loads(extra)
            if not isinstance(extra_value, dict):
                raise ValueError
        except ValueError:
            errors.append("Extra must be a JSON object, e.g. {} .")
    return {'function_name': function_name,     'environment': environment, 'access': access,
            'users': _lines(users), 'channels': _lines(channels), 'extra': extra_value}, errors


def _is_manage_rule(rule: dict) -> bool:
    return (rule['function_name'],     rule['environment'], rule['access']) == (
            MANAGE_FUNCTION, permissions.GLOBAL_ENVIRONMENT, permissions.DEFAULT_ACCESS)


def _lockout(rule: dict, user: str) -> bool:
    """True if saving ``rule`` would remove the acting user's own access to this page."""
    return _is_manage_rule(rule) and not rule_allows(rule, user)


def _known_rules() -> set[tuple[str, str]]:
    """Every (function, access) that looks up a rule, as registered by the decorators."""
    return set(permissions.KNOWN_RULES)


@router.get('', include_in_schema=False)
def list_rules(request: Request, user: str = Depends(manager)):
    flash = request.session.pop('flash', None)
    rules = admin.list_rules()
    return templates.TemplateResponse(request, 'permissions.html', {
        'user': user, 'rules': rules, 'missing': admin.missing_rules(rules, _known_rules()),
        'flash': flash, 'manage_function': MANAGE_FUNCTION})


def _pseudo_channels() -> list[dict]:
    return [{'value': config.web_channel_name(), 'label': 'web UI'},
            {'value': config.api_channel_name(), 'label': 'REST API'}]


def _channel_options() -> list[dict]:
    return _pseudo_channels() + [{'value': name, 'label': 'Slack'} for name in SlackDirectory().list_channels()]


def _slack_user_options() -> list[dict]:
    from webapp.routers.web import _load_slack_members
    return [{'value': m['id'], 'label': f"{m['name']} {m['email']}".strip() + (' (deactivated)' if m['deleted'] else '')}
            for m in _load_slack_members(False)]


def _api_client_options() -> list[dict]:
    return [{'value': client_id, 'label': str((client or {}).get('description') or '')}
            for client_id, client in sorted(config.load_oauth2_clients().items())]


def _ldap_user_options(query: str) -> list[dict]:
    directory = LdapDirectory()
    try:
        return [{'value': p.login.lower(), 'label': f"{p.display_name} {p.mail}".strip()}
                for p in directory.search_people(query) if p.login]
    finally:
        directory.close()


@router.get('/options/{kind}', include_in_schema=False)
async def picker_options(kind: str, q: str = ''):
    """Values for the user/channel pickers of the rule form: ``slack-users``, ``ldap-users`` (needs ``q``),
    ``api-clients`` and ``channels``. A source that cannot be reached answers 502 with a message."""
    loaders = {'slack-users': _slack_user_options, 'api-clients': _api_client_options, 'channels': _channel_options,
               'ldap-users': lambda: _ldap_user_options(q) if len(q.strip()) >= 2 else []}
    loader = loaders.get(kind)
    if loader is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        return {'options': await run_in_threadpool(loader)}
    except Exception as ex:
        logger.warning(f"Failed to load the {kind} picker options: {ex!r}")
        if kind == 'channels':  # the web UI and API pseudo-channels do not need Slack
            return {'options': _pseudo_channels(), 'warning': f"Could not list the Slack channels ({ex})."}
        return JSONResponse({'error': f"Could not load the {kind} ({ex}); type the values instead."},
                            status_code=status.HTTP_502_BAD_GATEWAY)


@router.get('/groups', include_in_schema=False)
def list_groups(request: Request, user: str = Depends(manager)):
    flash = request.session.pop('flash', None)
    return templates.TemplateResponse(request, 'permission_groups.html', {
        'user': user, 'groups': admin.list_groups(), 'flash': flash})


@router.post('/groups', include_in_schema=False)
def save_group(request: Request, name: str = Form(''), members: str = Form(''), user: str = Depends(manager)):
    name = name.strip().lstrip('@')
    if not GROUP_NAME_RE.fullmatch(name):
        _flash(request, "Group name must be letters, digits, '.', '-' or '_'.", is_error=True)
    else:
        admin.save_group(name, [m.lower() for m in _lines(members)])
        logger.info(f"{user} saved the permission group {name}")
        _flash(request, f"Saved group @{name}.")
    return RedirectResponse(request.url_for('list_groups'), status_code=status.HTTP_303_SEE_OTHER)


@router.post('/groups/{group_id}/delete', include_in_schema=False)
def delete_group(request: Request, group_id: int, user: str = Depends(manager)):
    try:
        name = admin.delete_group(group_id)
        logger.info(f"{user} deleted the permission group {name}")
        _flash(request, f"Deleted group @{name}.")
    except admin.RuleError as ex:
        _flash(request, str(ex), is_error=True)
    return RedirectResponse(request.url_for('list_groups'), status_code=status.HTTP_303_SEE_OTHER)


@router.get('/history', include_in_schema=False)
def history(request: Request, function_name: Optional[str] = None, user: str = Depends(manager)):
    return templates.TemplateResponse(request, 'permissions_history.html', {
        'user': user, 'entries': admin.list_history(function_name or None),
        'function_name': function_name})


@router.get('/as', include_in_schema=False)
def view_as_page(request: Request, who: str = '', user: str = Depends(manager)):
    """What ``who`` may do and see: groups, the rules that let them in, and their team admin teams."""
    who = who.strip().lower()
    context = {'user': user, 'who': who, 'flash': request.session.pop('flash', None),
               'viewing': request.session.get('view_as')}
    if who:
        context.update(_user_report(who))
    return templates.TemplateResponse(request, 'permission_as.html', context)


def _user_report(who: str) -> dict:
    from types import SimpleNamespace
    from backend import team_admin
    from backend.accounts import storage
    from backend.accounts.requester import WEB_CHANNEL, requester_email
    ctx = SimpleNamespace(chat=SimpleNamespace(user_id=who, channel_name=WEB_CHANNEL))
    groups = sorted(name for name in (admin_group['name'] for admin_group in admin.list_groups())
                    if permissions.user_in_groups(who, [name]))
    rules = user_rules(who)
    email = requester_email(ctx)
    account = storage.find_account_by_any_email(email) if email else None
    admin_teams = team_admin.admin_teams(ctx)
    return {'groups': groups, 'rules': rules, 'email': email, 'account': account, 'admin_teams': admin_teams,
            'peer_teams': team_admin.peer_teams(admin_teams) if admin_teams else [],
            'person_teams': storage.get_person_teams(account.id) if account else []}


@router.post('/as/start', include_in_schema=False)
def view_as_start(request: Request, who: str = Form(''), user: str = Depends(manager)):
    who = who.strip().lower()
    if not who:
        _flash(request, "Give a user.", is_error=True)
        return RedirectResponse(request.url_for('view_as_page'), status_code=status.HTTP_303_SEE_OTHER)
    request.session['view_as'] = who
    logger.info(f"{user} is viewing the web UI as {who}")
    return RedirectResponse(request.url_for('dashboard'), status_code=status.HTTP_303_SEE_OTHER)


@router.post('/as/stop', include_in_schema=False)
def view_as_stop(request: Request, user: str = Depends(manager)):
    if who := request.session.pop('view_as', None):
        logger.info(f"{user} stopped viewing the web UI as {who}")
    return RedirectResponse(request.url_for('view_as_page'), status_code=status.HTTP_303_SEE_OTHER)


@router.get('/new', include_in_schema=False)
def new_form(request: Request, function_name: str = '', access: str = permissions.DEFAULT_ACCESS,
             user: str = Depends(manager)):
    return templates.TemplateResponse(request, 'permission_form.html', {
        'user': user, 'rule': {'function_name': function_name, 'environment': '', 'access': access,
                               'users': [], 'channels': [], 'extra': {}},
        'rule_id': None, 'errors': [], 'known_functions': sorted({name for name, _ in _known_rules()})})


@router.post('/new', include_in_schema=False)
def create(request: Request, function_name: str = Form(''), environment: str = Form(''), access: str = Form(''),
           users: str = Form(''), channels: str = Form(''), extra: str = Form(''), user: str = Depends(manager)):
    rule, errors = _parse_form(function_name, environment, access, users, channels, extra)
    if not errors and _lockout(rule, user):
        errors.append("This would remove your own access to this page.")
    if not errors:
        try:
            admin.create_rule(**rule, changed_by=user)
        except admin.RuleError as ex:
            errors.append(str(ex))
    if errors:
        return templates.TemplateResponse(request, 'permission_form.html', {
            'user': user, 'rule': {**rule, 'extra': rule['extra']}, 'rule_id': None, 'errors': errors,
            'raw_extra': extra}, status_code=status.HTTP_400_BAD_REQUEST)
    _flash(request, f"Created rule for {rule['function_name']}.")
    return RedirectResponse(request.url_for('list_rules'), status_code=status.HTTP_303_SEE_OTHER)


@router.get('/{rule_id}/edit', include_in_schema=False)
def edit_form(request: Request, rule_id: int, user: str = Depends(manager)):
    rule = admin.get_rule_by_id(rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return templates.TemplateResponse(request, 'permission_form.html', {
        'user': user, 'rule': rule, 'rule_id': rule_id, 'errors': []})


@router.post('/{rule_id}/edit', include_in_schema=False)
def update(request: Request, rule_id: int, function_name: str = Form(''), environment: str = Form(''),
           access: str = Form(''), users: str = Form(''), channels: str = Form(''), extra: str = Form(''),
           user: str = Depends(manager)):
    current = admin.get_rule_by_id(rule_id)
    if current is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    rule, errors = _parse_form(function_name, environment, access, users, channels, extra)
    if not errors:
        # Renaming the page's own rule away would also lock everybody out
        if _is_manage_rule(current) and not _is_manage_rule(rule):
            errors.append("The key of this page's own rule cannot be changed.")
        elif _lockout(rule, user):
            errors.append("This would remove your own access to this page.")
    if not errors:
        try:
            changed = admin.update_rule(rule_id, **rule, changed_by=user)
        except admin.RuleError as ex:
            errors.append(str(ex))
    if errors:
        return templates.TemplateResponse(request, 'permission_form.html', {
            'user': user, 'rule': rule, 'rule_id': rule_id, 'errors': errors, 'raw_extra': extra},
            status_code=status.HTTP_400_BAD_REQUEST)
    _flash(request, f"Updated rule for {rule['function_name']}." if changed else "No changes to save.")
    return RedirectResponse(request.url_for('list_rules'), status_code=status.HTTP_303_SEE_OTHER)


@router.post('/{rule_id}/delete', include_in_schema=False)
def delete(request: Request, rule_id: int, user: str = Depends(manager)):
    rule = admin.get_rule_by_id(rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if _is_manage_rule(rule):
        _flash(request, "The rule that governs this page cannot be deleted here.", is_error=True)
    else:
        try:
            admin.delete_rule(rule_id, changed_by=user)
            _flash(request, f"Deleted rule for {rule['function_name']}.")
        except admin.RuleError as ex:
            _flash(request, str(ex), is_error=True)
    return RedirectResponse(request.url_for('list_rules'), status_code=status.HTTP_303_SEE_OTHER)
