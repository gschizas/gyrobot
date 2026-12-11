"""Web UI page for the canonical teams: what each one maps to in Crowd, JetBrains etc.

Anyone logged in may look; changing the mapping needs the permission rule :data:`MANAGE_FUNCTION` (global
environment, access ``run``, web UI channel), like the permission rules page. Every change is audited in
``team_mappings_history``.
"""
import logging
import threading
import time

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse

from backend import permissions
from backend.teams import sibling_groups, team_mapping_admin
from backend.integrations.crowd_api import CrowdApi
from backend.integrations.jetbrains_api import JetBrainsApi
from webapp.auth import current_user
from webapp.capabilities import can_user
from webapp.routers.web import _crowd_group_tree, _github_team_tree, _team_picker_context
from webapp.templating import templates

logger = logging.getLogger('webapp.routers.teams')

MANAGE_FUNCTION = 'webapp.routers.teams:manage'
permissions.register_known(MANAGE_FUNCTION)

# Resources offered as radio buttons; GitHub is left out because its team is the canonical team itself
RESOURCES = ('crowd', 'jetbrains')
JETBRAINS_TTL_SECONDS = 600  # the JetBrains API has no cheap team list, and the bot's own API object does not cache

_jetbrains_cache: tuple[float, list[dict]] | None = None
_jetbrains_lock = threading.Lock()


def manager(user: str = Depends(current_user)) -> str:
    """The logged-in user, if allowed to change the mapping (HTTP 403/503 otherwise)."""
    try:
        allowed = can_user(user, MANAGE_FUNCTION, strict=True)
    except RuntimeError as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))
    if not allowed:
        logger.warning(f"{user} tried to change the team mapping without being allowed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="You don't have permission to change the team mapping.")
    return user


router = APIRouter(prefix='/onboarding/teams', tags=['web'])


def _flash(request: Request, text: str, is_error: bool = False) -> None:
    request.session['flash'] = {'text': text, 'is_error': is_error}


def _lines(value: str) -> list[str]:
    """The names of a field: one per line and/or comma separated, without duplicates."""
    return list(dict.fromkeys(part.strip() for part in value.replace(',', '\n').splitlines() if part.strip()))


@router.get('', include_in_schema=False)
async def teams_overview(request: Request, user: str = Depends(current_user)):
    flash = request.session.pop('flash', None)
    tree, tree_error = await run_in_threadpool(_github_team_tree)
    teams = team_mapping_admin.flatten_tree(tree) if tree else []
    entries = await run_in_threadpool(team_mapping_admin.list_entries)
    return templates.TemplateResponse(request, 'teams.html', {
        'user': user, 'flash': flash, 'team_tree_error': tree_error, 'entries': entries,
        'overview': team_mapping_admin.build_overview(teams, entries),
        'can_edit': can_user(user, MANAGE_FUNCTION)})


def _resource_options(resource: str) -> list[dict]:
    """The existing teams of ``resource`` as ``{'value', 'label'}`` dicts for the picker (cached by the APIs)."""
    global _jetbrains_cache
    if resource == 'crowd':
        return [{'value': name, 'label': description} for name, description in CrowdApi().get_groups().items()]
    if resource == 'jetbrains':
        with _jetbrains_lock:
            if _jetbrains_cache is None or time.monotonic() - _jetbrains_cache[0] > JETBRAINS_TTL_SECONDS:
                _jetbrains_cache = (time.monotonic(), [
                    {'value': t.name, 'label': f"{t.unassigned_licenses} of {t.total_licenses} licenses free"}
                    for t in JetBrainsApi().get_teams()])
            return _jetbrains_cache[1]
    return []


@router.get('/options/{resource}', include_in_schema=False)
async def teams_options(resource: str, user: str = Depends(manager)):
    """The existing teams of a resource, for the picker of the edit form. A source that cannot be reached
    answers 502 with a message."""
    try:
        return {'options': await run_in_threadpool(_resource_options, resource)}
    except Exception as ex:
        logger.warning(f"Failed to list the {resource} teams: {ex!r}")
        return JSONResponse({'error': f"Could not load the {resource} teams ({ex}); type the names instead."},
                            status_code=status.HTTP_502_BAD_GATEWAY)


def _form_trees() -> dict:
    """The canonical team picker data plus the Crowd group tree (None when Crowd cannot be reached; the form
    then still offers the flat list and typing)."""
    return {**_team_picker_context(), 'crowd_tree': _crowd_group_tree()[0]}


def _form_resources(current: str) -> list[str]:
    """The radio buttons: the known resources, plus the one being edited if it is something else."""
    return [*RESOURCES, current] if current and current not in RESOURCES else list(RESOURCES)


@router.get('/edit', include_in_schema=False)
async def teams_edit_form(request: Request, resource: str = '', team: str = '', user: str = Depends(manager)):
    existing = next((e for e in await run_in_threadpool(team_mapping_admin.list_entries)
                     if e['resource'] == resource and e['canonical_team'] == team), None)
    return templates.TemplateResponse(request, 'team_form.html', {
        **await run_in_threadpool(_form_trees),
        'user': user, 'flash': request.session.pop('flash', None), 'resource': resource, 'team': team,
        'resources': _form_resources(resource),
        'teams': ', '.join(existing['teams']) if existing else '', 'is_new': existing is None})


@router.post('/edit', include_in_schema=False)
async def teams_edit_submit(request: Request, resource: str = Form(''), team: str = Form(''),
                            teams: str = Form(''), user: str = Depends(manager)):
    """Saves the same mapping for every canonical team listed in ``team``."""
    actions = []
    try:
        for canonical in _lines(team) or ['']:
            actions.append(await run_in_threadpool(team_mapping_admin.save_entry, resource, canonical,
                                                   _lines(teams), user))
    except team_mapping_admin.MappingError as ex:
        done = f" ({len(actions)} saved before it)" if actions else ''
        return templates.TemplateResponse(request, 'team_form.html', {
            **await run_in_threadpool(_form_trees),
            'user': user, 'flash': {'text': f"{ex}{done}", 'is_error': True}, 'resource': resource, 'team': team,
            'resources': _form_resources(resource), 'teams': teams, 'is_new': True},
            status_code=status.HTTP_400_BAD_REQUEST)
    logger.info(f"{user} saved the {resource} mapping of {team} ({actions})")
    changed = len([a for a in actions if a])
    if len(actions) == 1:
        _flash(request, {'create': 'Mapping added.', 'update': 'Mapping updated.'}.get(actions[0], 'Nothing changed.'))
    else:
        _flash(request, f"{changed} of {len(actions)} mappings added or updated.")
    return RedirectResponse(request.url_for('teams_overview'), status_code=status.HTTP_303_SEE_OTHER)


@router.post('/delete', include_in_schema=False)
async def teams_delete(request: Request, resource: str = Form(''), team: str = Form(''),
                       user: str = Depends(manager)):
    try:
        await run_in_threadpool(team_mapping_admin.delete_entry, resource, team, user)
        _flash(request, 'Mapping deleted.')
        logger.info(f"{user} deleted the {resource} mapping of {team}")
    except team_mapping_admin.MappingError as ex:
        _flash(request, str(ex), is_error=True)
    return RedirectResponse(request.url_for('teams_overview'), status_code=status.HTTP_303_SEE_OTHER)


@router.get('/siblings', include_in_schema=False)
async def siblings_page(request: Request, user: str = Depends(current_user)):
    return templates.TemplateResponse(request, 'team_siblings.html', {
        **await run_in_threadpool(_team_picker_context),
        'user': user, 'flash': request.session.pop('flash', None), 'can_edit': can_user(user, MANAGE_FUNCTION),
        'groups': await run_in_threadpool(sibling_groups.list_groups)})


@router.post('/siblings/add', include_in_schema=False)
async def siblings_add(request: Request, team: str = Form(''), user: str = Depends(manager)):
    try:
        added = await run_in_threadpool(sibling_groups.add_groups, _lines(team), user)
        _flash(request, f"{added} sibling group(s) added.")
        logger.info(f"{user} marked {team} as sibling group(s)")
    except sibling_groups.SiblingGroupError as ex:
        _flash(request, str(ex), is_error=True)
    return RedirectResponse(request.url_for('siblings_page'), status_code=status.HTTP_303_SEE_OTHER)


@router.post('/siblings/delete', include_in_schema=False)
async def siblings_delete(request: Request, team: str = Form(''), user: str = Depends(manager)):
    removed = await run_in_threadpool(sibling_groups.remove_group, team)
    _flash(request, 'Sibling group removed.' if removed else 'No such sibling group.', is_error=not removed)
    logger.info(f"{user} unmarked {team} as a sibling group")
    return RedirectResponse(request.url_for('siblings_page'), status_code=status.HTTP_303_SEE_OTHER)


@router.get('/history', include_in_schema=False)
async def teams_history(request: Request, user: str = Depends(current_user)):
    return templates.TemplateResponse(request, 'teams_history.html', {
        'user': user, 'entries': await run_in_threadpool(team_mapping_admin.list_history)})
