"""Web UI page that compares the names of the accounts with the directory (LDAP) and renames the ones picked.

Needs the permission rule :data:`MANAGE_FUNCTION` (global environment, access ``run``, web UI channel).
The final name of each ticked account comes from the (editable) name field, validated by ``clean_name``. The browser
sends only the changed rows, as one JSON field (``changes``), so long tables stay under the form field limit.
"""
import json
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from backend import permissions
from backend.people import account_names
from webapp.auth import current_user
from webapp.capabilities import can_user
from webapp.templating import templates

logger = logging.getLogger('webapp.routers.account_names')

MANAGE_FUNCTION = 'webapp.routers.account_names:manage'
permissions.register_known(MANAGE_FUNCTION)


def manager(user: str = Depends(current_user)) -> str:
    """The logged-in user, if allowed to rename accounts (HTTP 403/503 otherwise)."""
    try:
        allowed = can_user(user, MANAGE_FUNCTION, strict=True)
    except RuntimeError as ex:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))
    if not allowed:
        logger.warning(f"{user} tried to rename accounts without being allowed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="You don't have permission to rename accounts.")
    return user


router = APIRouter(prefix='/admin/account-names', tags=['web'], dependencies=[Depends(manager)])


@router.get('', include_in_schema=False)
async def names_page(request: Request, show: str = account_names.DEFAULT_SHOW, user: str = Depends(manager)):
    flash = request.session.pop('flash', None)
    if show not in account_names.SHOWS:
        show = account_names.DEFAULT_SHOW
    try:
        report, error = await run_in_threadpool(account_names.build_report, None, show), None
    except Exception as ex:
        logger.warning(f"Could not compare the account names with the directory: {ex!r}")
        report, error = {'differs': [], 'missing': [], 'ambiguous': [], 'same': 0}, f"Directory lookup failed: {ex}"
    options = {key: label for key, (label, _unspaced, _select) in account_names.SHOWS.items()}
    return templates.TemplateResponse(request, 'account_names.html', {
        'user': user, 'flash': flash, 'report': report, 'error': error, 'show': show, 'options': options})


@router.post('', include_in_schema=False)
async def names_apply(request: Request, user: str = Depends(manager)):
    ids = {}
    try:
        changes = json.loads(str((await request.form()).get('changes') or '{}'))
    except ValueError:
        changes = None
    if isinstance(changes, dict):
        for key, value in changes.items():
            try:
                ids[UUID(str(key))] = str(value or '')
            except ValueError:
                continue
    if not ids:
        request.session['flash'] = {'text': 'Nothing selected.', 'is_error': True}
    else:
        try:
            renamed, skipped = await run_in_threadpool(account_names.apply_names, ids)
        except Exception as ex:
            logger.warning(f"Renaming accounts failed: {ex!r}")
            request.session['flash'] = {'text': f"Renaming failed: {ex}", 'is_error': True}
            return RedirectResponse(request.url_for('names_page'), status_code=status.HTTP_303_SEE_OTHER)
        for row in renamed:
            logger.info(f"{user} renamed account {row['email']} from {row['old']!r} to {row['new']!r}")
        text = f"Renamed {len(renamed)} account(s)."
        if skipped:
            text += f" Skipped {len(skipped)}: " + '; '.join(skipped)
        request.session['flash'] = {'text': text, 'is_error': bool(skipped and not renamed)}
    return RedirectResponse(request.url_for('names_page'), status_code=status.HTTP_303_SEE_OTHER)
