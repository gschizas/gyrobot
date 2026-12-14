"""Generic command-approval queue.

Commands decorated with :func:`requires_approval` do not run immediately. Instead,
the invocation (command name + click parameters) is serialized into the
``approval_requests`` table and a notification is sent. Designated approvers later
run the ``approvals`` command group to approve/reject pending requests; on approval
the original command body is executed via :func:`execute_approved`.

Storage is PostgreSQL (SQLAlchemy model ``backend/models/approval.py``), configured through ``DATABASE_URL``.
Permissions (who may request/approve, allowed channels, ``notify_channel``,
``allow_self``) come from the ``permission_rules`` table via
``backend.permissions`` (see ``scripts/migrate_permissions.py``), not from YAML.
Only commands whose click parameters are JSON-serializable can be gated.
"""
import functools
import logging
import os
from typing import Callable, List, Optional

import click
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend import permissions, team_admin
from backend.approval_batch import QueuedRequest, QueueBatch, active_queue_batch
from backend.messaging import notifications
from backend.messaging.onboard_text import request_batch_context
from backend.accounts.storage import get_account_by_email
from backend.configuration import user_allowed
from backend.database import get_engine
from backend.messaging.email_logging import configured_recipients, send_email
from backend.messaging.email_texts import system_names
from backend.models.approval import ApprovalRequest
from backend.messaging.onboard_text import email_context, request_context
from backend.messaging.outcome_mail import ONBOARDING_KEY, send_outcome_notice
from backend.accounts.requester import requester_email
from commands.extended_context import ExtendedContext

if 'DATABASE_URL' not in os.environ:
    raise ImportError('DATABASE_URL not found in environment')

# Access levels distinguished within the approval queue: who may request approval-gated
# commands vs. who may approve them. These match the `access` column values
# written by scripts/migrate_permissions.py.
ACCESS_REQUEST = permissions.ACCESS_RUN
TEAM_SCOPED: set[tuple[str, str]] = set()  # (function, access) of commands that team admins may request
ACCESS_APPROVE = permissions.ACCESS_APPROVE

# Sentinel function name for the approval queue's *own* commands
# (commands/approvals.py: list/show/approve/reject) - these gate access to the
# whole queue, not any single approval-gated command, so they resolve against
# a fixed row rather than their own module:function name. requires_approval's
# per-command requester checks still resolve against the actual gated
# function's own name (see `wrapper` below).
GLOBAL_APPROVAL_FUNCTION = 'backend.approval:_global'


# Registry of approval-gated click commands, keyed by command name. Populated by the
# requires_approval decorator at import time so requests can be re-invoked by name.
APPROVAL_COMMANDS: dict = {}

# ctx.obj key holding a list while several requests are approved at once: the outcomes are collected there and
# sent as one digest (see backend.messaging.outcome_mail.send_digest) instead of one email per person.
DIGEST_KEY = '_outcome_digest'

def _session() -> Session:
    return Session(get_engine())


def _as_dict(row: ApprovalRequest) -> dict:
    return {c.key: getattr(row, c.key) for c in ApprovalRequest.__table__.columns}


def enqueue(*, command: str, params: dict, summary: str,
            requested_by_user_id: str, requested_by_name: str,
            team_id: str, team_name: str, channel_id: str, meta: dict | None = None) -> int:
    with _session() as session, session.begin():
        row = ApprovalRequest(command=command, params=params, summary=summary,
                              requested_by_user_id=requested_by_user_id, requested_by_name=requested_by_name,
                              team_id=team_id, team_name=team_name, channel_id=channel_id, meta=meta or {})
        session.add(row)
        session.flush()
        return row.id


def get(request_id: int) -> Optional[dict]:
    with _session() as session:
        row = session.get(ApprovalRequest, request_id)
        return _as_dict(row) if row else None


def list_pending() -> List[dict]:
    with _session() as session:
        return [_as_dict(r) for r in session.scalars(
            select(ApprovalRequest).where(ApprovalRequest.status == 'pending').order_by(ApprovalRequest.id))]


def set_decision(request_id: int, status: str, decided_by_user_id: str,
                 decided_by_name: str) -> None:
    with _session() as session, session.begin():
        session.execute(update(ApprovalRequest).where(ApprovalRequest.id == request_id).values(
            status=status, decided_by_user_id=decided_by_user_id, decided_by_name=decided_by_name,
            decided_at=func.now()))


def set_result(request_id: int, status: str, result: str) -> None:
    with _session() as session, session.begin():
        session.execute(update(ApprovalRequest).where(ApprovalRequest.id == request_id).values(
            status=status, result=result))


def _allow_self_approval() -> bool:
    rule = permissions.get_rule(GLOBAL_APPROVAL_FUNCTION, permissions.GLOBAL_ENVIRONMENT, ACCESS_APPROVE)
    return bool(((rule or {}).get('extra') or {}).get('meta', {}).get('allow_self', False))


def _notify_channel() -> Optional[str]:
    rule = permissions.get_rule(GLOBAL_APPROVAL_FUNCTION, permissions.GLOBAL_ENVIRONMENT, ACCESS_APPROVE)
    return ((rule or {}).get('extra') or {}).get('notify_channel') or None


def security_check(ctx: ExtendedContext, access: str, function_name: str, action_name: str,
                   team_scope: Optional[Callable] = None) -> bool:
    """Validate the calling user and channel for ``access`` against the
    ``permission_rules`` table (see ``backend.permissions``).

    Resembles :func:`backend.configuration.check_security`: checks the user with
    :func:`user_allowed` and verifies the channel is permitted (``*`` allows any).
    ``access`` selects requester vs. approver rules for ``function_name``. Denies by
    default (fails closed) when no rule is configured. On success, records the
    matched access on ``ctx.obj['security_access']`` (see ``ExtendedContext.security_access``).

    With ``team_scope`` (see :mod:`backend.team_admin`) a user the rule does not list still passes when they are a
    team admin; the caller must then check ``ctx.obj['team_admin_teams']`` against the request's teams.
    """
    rule = permissions.get_rule(function_name, permissions.GLOBAL_ENVIRONMENT, access)
    if rule is None:
        ctx.logger.warning(
            f"No permission_rules row for {function_name!r} "
            f"environment={permissions.GLOBAL_ENVIRONMENT!r} access={access!r} - denying by default.")
        ctx.chat.send_text(
            f"No permission rule configured for `{function_name}` (access `{access}`); "
            f"denying by default. Ask an administrator to add one.", is_error=True)
        return False
    action_proper = action_name.capitalize()
    ctx.obj.pop('team_admin_teams', None)
    if not user_allowed(ctx.chat.team_name, ctx.chat.user_id, rule['users']):
        admin = team_admin.admin_teams(ctx) if team_scope else []
        if not admin:
            ctx.chat.send_text(f"You don't have permission to {action_name}.", is_error=True)
            return False
        ctx.obj['team_admin_teams'] = admin
    allowed_channels = rule['channels']
    channel_name = ctx.chat.channel_name
    if not permissions.channel_allowed(allowed_channels, channel_name):
        ctx.chat.send_text(f"{action_proper} commands are not allowed in {channel_name}", is_error=True)
        return False
    ctx.obj['security_access'] = access
    return True


def check_approval_security(func: Callable = None, *, access: str = None):
    """``check_security``-style decorator for approval-queue-management commands
    (``commands/approvals.py``: list/show/approve/reject).

    Reads the human-readable action label from ``ctx.obj['security_text'][command]``
    and gates execution on :func:`security_check` against ``GLOBAL_APPROVAL_FUNCTION``
    for the given ``access`` (these commands operate the shared queue as a whole, not
    any single approval-gated command). Place it *below* ``@click.pass_context``.
    """
    if func is None:
        return functools.partial(check_approval_security, access=access)

    permissions.register_known(GLOBAL_APPROVAL_FUNCTION, access)

    @functools.wraps(func)
    def wrapper(ctx: ExtendedContext, *args, **kwargs):
        action_name = ctx.obj['security_text'][ctx.command.name]
        if not security_check(ctx, access, GLOBAL_APPROVAL_FUNCTION, action_name):
            return
        return ctx.invoke(func, ctx, *args, **kwargs)

    return wrapper


def _requester_name(ctx) -> str:
    try:
        return ctx.chat.get_user_info(ctx.chat.user_id).get('real_name', ctx.chat.user_id)
    except Exception:
        return ctx.chat.user_id


def requires_approval(func: Callable = None, *, summarize: Callable = None,
                      validate: Callable = None, request_notice: bool = False, team_scope: Callable = None):
    """Decorator gating a click command behind the approval queue.

    Place *below* ``@click.pass_context`` so the wrapped callback receives ``ctx``.
    When invoked by a requester the command body is skipped and a pending request is
    enqueued; when re-invoked by an approver (``ctx.obj['_approved_execution']``) the
    real body runs.

    The command's click parameters must be JSON-serializable. Pass ``summarize`` to
    build a human-readable one-line summary from the params dict, and ``validate`` to
    reject bad requests before they are queued (return an error string to abort);
    ``validate(params, ctx)`` may also normalise ``params`` in place (e.g. strip chat markup).
    ``request_notice`` also emails the configured recipients (copying the requester) that an onboarding was requested.
    ``team_scope(params)`` lists the teams a request concerns (see :mod:`backend.team_admin`); it lets the team
    admins of those teams request the command even when its permission rule does not list them.
    """
    if func is None:
        return functools.partial(requires_approval, summarize=summarize, validate=validate,
                                 request_notice=request_notice, team_scope=team_scope)

    permissions.register_known(permissions.function_full_name(func), ACCESS_REQUEST)
    if team_scope is not None:
        TEAM_SCOPED.add((permissions.function_full_name(func), ACCESS_REQUEST))

    @functools.wraps(func)
    def wrapper(ctx: ExtendedContext, *args, **kwargs):
        if ctx.obj.get('_approved_execution'):
            return ctx.invoke(func, ctx, *args, **kwargs)

        command_name = permissions.function_full_name(func)
        if not security_check(ctx, ACCESS_REQUEST, command_name, f"request {command_name}", team_scope):
            return

        params = dict(ctx.params)
        # Taken before validation, which may replace a team with its resource's own name (e.g. the JetBrains team
        # holding the licenses of a canonical team and its siblings)
        requested_teams = team_scope(params) if team_scope else None

        if validate is not None and (error := validate(params, ctx)):
            ctx.chat.send_text(error, is_error=True)
            return

        if admin := ctx.obj.pop('team_admin_teams', None):
            if not team_admin.covers(admin, requested_teams):
                ctx.chat.send_text(f"You don't have permission to request {command_name}: team admins may only "
                                   f"request it for their own teams ({', '.join(admin)}) and the teams below.",
                                   is_error=True)
                return

        summary = summarize(params) if summarize else _default_summary(command_name, params)
        requester = requester_email(ctx)
        request_id = enqueue(
            command=command_name, params=params, summary=summary,
            requested_by_user_id=ctx.chat.user_id, requested_by_name=_requester_name(ctx),
            team_id=ctx.chat.team_id, team_name=ctx.chat.team_name,
            channel_id=ctx.chat.channel_id, meta={'requester_email': requester} if requester else {})

        ctx.chat.send_text(
            f":hourglass_flowing_sand: Request *#{request_id}* queued for approval: {summary}")
        notify_channel = _notify_channel()
        collector = active_queue_batch()
        if notify_channel and collector is not None:
            collector.requests.append(QueuedRequest(
                request_id, summary, params, requester, _requester_name(ctx) or requester or ctx.chat.user_id,
                ctx.chat.bot_name, request_notice, command_name))
        elif notify_channel:
            announce_requests(notify_channel, QueueBatch([QueuedRequest(
                request_id, summary, params, requester, _requester_name(ctx) or requester or ctx.chat.user_id,
                ctx.chat.bot_name, request_notice, command_name)]))
            if request_notice:
                _send_request_notice(ctx, params, requester)
        return None

    APPROVAL_COMMANDS[permissions.function_full_name(func)] = wrapper
    wrapper._approval_callback = func
    return wrapper


def _send_request_notice(ctx: ExtendedContext, params: dict, requester: str | None) -> None:
    """Email the configured recipients that an onboarding was requested, copying the requester. Best effort."""
    try:
        email = params.get('email') or params.get('user') or params.get('username') or '?'
        team = params.get('team') or params.get('team_name')
        context = request_context(email, team, _requester_name(ctx) or requester or ctx.chat.user_id)
        recipients = configured_recipients()
        if recipients:
            send_email('onboard_request', to=recipients, cc=requester, **context)
    except Exception as e:
        ctx.logger.warning(f"Could not send the request notice: {e!r}")


def announce_requests(channel: str, batch: QueueBatch) -> None:
    """Tell the notify channel about newly queued requests: a header line and a table, or text if no table can be
    sent."""
    header = batch.channel_header()
    if not header:
        return
    if notifications.send_table(channel, 'New approval requests', batch.channel_rows()):
        notifications.send(channel, header)
    else:
        notifications.send(channel, batch.channel_message())


def flush_queue_batch(batch: QueueBatch) -> None:
    """Send the notify-channel message and the request-notice email for a batch of queued requests."""
    channel = _notify_channel()
    if channel:
        announce_requests(channel, batch)
    noticed = [r for r in batch.requests if r.notice]
    if not noticed:
        return
    try:
        recipients = configured_recipients()
        if not recipients:
            return
        requesters = sorted({r.requester for r in noticed if r.requester})
        if len(noticed) == 1:
            one = noticed[0]
            email = one.params.get('email') or one.params.get('user') or one.params.get('username') or '?'
            context = request_context(email, one.params.get('team') or one.params.get('team_name'),
                                      one.requester_name)
            template = 'onboard_request'
        else:
            items = [(r.params.get('email') or r.params.get('user') or r.params.get('username') or '?',
                      r.params.get('team') or r.params.get('team_name')) for r in noticed]
            names = sorted({r.requester_name for r in noticed})
            context = request_batch_context(items, names)
            template = 'onboard_request_batch'
        send_email(template, to=recipients, cc=', '.join(requesters) or None, **context)
    except Exception as e:
        logging.getLogger(__name__).warning(f"Could not send the request notice: {e!r}")


def _default_summary(command_name: str, params: dict) -> str:
    parts = ' '.join(f"{k}={v}" for k, v in params.items())
    return f"{command_name} {parts}".strip()


def execute_approved(approver_ctx, row: dict) -> str:
    """Re-invoke a stored request's command body and return its result string."""
    command_name = row['command']
    cmd = _find_command(command_name)
    if cmd is None:
        raise click.ClickException(f"Unknown approval command {command_name!r}")

    obj = dict(approver_ctx.obj)
    obj['_approved_execution'] = True
    obj['_approval_request'] = row

    sub_ctx = click.Context(cmd, info_name=command_name, obj=obj)
    sub_ctx.params = dict(row['params'])
    result = cmd.invoke(sub_ctx)
    _send_onboarding_notice(approver_ctx, obj.get(ONBOARDING_KEY), (row.get('meta') or {}).get('requester_email'))
    return result


def _send_onboarding_notice(approver_ctx, entry: dict | None, requester: str | None) -> None:
    """Email what an approved onboarding did, if the command recorded it. Best effort."""
    if not entry:
        return
    try:
        context = email_context(entry['outcomes'], system_names(), entry['email'], entry['name'])
        account = get_account_by_email(entry['email'])
        if account is not None:
            digest = approver_ctx.obj.get(DIGEST_KEY)
            if digest is not None:
                digest.append((account, context, requester))
            else:
                send_outcome_notice(approver_ctx, account, context, requester=requester)
    except Exception as e:
        approver_ctx.logger.warning(f"Could not send the onboarding notice for {entry['email']}: {e!r}")


def _find_command(command_name: str):
    from commands import gyrobot
    cmd = gyrobot.commands.get(command_name)
    if cmd is not None:
        return cmd
    if command_name in APPROVAL_COMMANDS:
        # Fall back to a synthetic command wrapping the registered callback.
        return click.Command(command_name, callback=click.pass_context(
            APPROVAL_COMMANDS[command_name]._approval_callback))
    return None
