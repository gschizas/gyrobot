"""Web UI page for the canonical teams: what each one maps to in Crowd, JetBrains etc.

Anyone logged in may look; changing the mapping needs the permission rule :data:`MANAGE_FUNCTION` (global
environment, access ``run``, web UI channel), like the permission rules page. Every change is audited in
``team_mappings_history``.
"""
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from backend import permissions, team_mapping_admin
from backend.github_api import GitHubApi
from webapp.auth import current_user
from webapp.capabilities import can_user
from webapp.routers.web import _github_team_tree
from webapp.templating import templates

logger = logging.getLogger('webapp.routers.teams')

MANAGE_FUNCTION = 'webapp.routers.teams:manage'
permissions.register_known(MANAGE_FUNCTION)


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
    return list(dict.fromkeys(line.strip() for line in value.splitlines() if line.strip()))


@router.get('', include_in_schema=False)
async def teams_overview(request: Request, user: str = Depends(current_user)):
    flash = request.session.pop('flash', None)
    tree, tree_error = await run_in_threadpool(_github_team_tree)
    teams = GitHubApi.flatten_team_tree(tree) if tree else []
    entries = await run_in_threadpool(team_mapping_admin.list_entries)
    return templates.TemplateResponse(request, 'teams.html', {
        'user': user, 'flash': flash, 'team_tree_error': tree_error, 'entries': entries,
        'overview': team_mapping_admin.build_overview(teams, entries),
        'can_edit': can_user(user, MANAGE_FUNCTION)})


@router.get('/edit', include_in_schema=False)
async def teams_edit_form(request: Request, resource: str = '', team: str = '', user: str = Depends(manager)):
    existing = next((e for e in await run_in_threadpool(team_mapping_admin.list_entries)
                     if e['resource'] == resource and e['canonical_team'] == team), None)
    return templates.TemplateResponse(request, 'team_form.html', {
        'user': user, 'flash': request.session.pop('flash', None), 'resource': resource, 'team': team,
        'teams': '\n'.join(existing['teams']) if existing else '', 'is_new': existing is None})


@router.post('/edit', include_in_schema=False)
async def teams_edit_submit(request: Request, resource: str = Form(''), team: str = Form(''),
                            teams: str = Form(''), user: str = Depends(manager)):
    try:
        action = await run_in_threadpool(team_mapping_admin.save_entry, resource, team, _lines(teams), user)
    except team_mapping_admin.MappingError as ex:
        return templates.TemplateResponse(request, 'team_form.html', {
            'user': user, 'flash': {'text': str(ex), 'is_error': True}, 'resource': resource, 'team': team,
            'teams': teams, 'is_new': True}, status_code=status.HTTP_400_BAD_REQUEST)
    logger.info(f"{user} saved the {resource} mapping of {team} ({action or 'unchanged'})")
    _flash(request, {'create': 'Mapping added.', 'update': 'Mapping updated.'}.get(action, 'Nothing changed.'))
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


@router.get('/history', include_in_schema=False)
async def teams_history(request: Request, user: str = Depends(current_user)):
    return templates.TemplateResponse(request, 'teams_history.html', {
        'user': user, 'entries': await run_in_threadpool(team_mapping_admin.list_history)})
