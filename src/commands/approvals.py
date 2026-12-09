"""Approval queue management commands.

The ``approvals`` group lets designated approvers review and act on requests queued
by approval-gated commands such as ``onboard`` and ``offboard``. Approving a request
executes the original command body. Approver permissions, the channels the group may
be used in, and the self-approval policy all come from the ``permission_rules`` table
(see ``backend.permissions`` / ``scripts/migrate_permissions.py``), resolved against
the ``backend.approval.GLOBAL_APPROVAL_FUNCTION`` sentinel row rather than any single
approval-gated command's own name, since these commands operate the whole shared
queue (see ``backend.approval`` / ``check_approval_security``).
"""
PLUGIN = {'requires': ['DATABASE_URL'], 'requires_tables': ['approval_requests']}

import logging
import os
import traceback
from typing import List, Optional

import click

from backend.approval import (ACCESS_APPROVE, DIGEST_KEY, check_approval_security, execute_approved,
                              get, list_pending, set_decision, set_result,
                              _allow_self_approval, _notify_channel)
from backend.accounts.identities import slack_aliases
from backend.approval_batch import Batch, ResultTables, compress_ids
from backend.messaging.email_logging import send_email_log
from backend.messaging.outcome_mail import send_digest
from chat.chat_wrapper import Message
from commands import gyrobot, ClickAliasedGroup
from commands.extended_context import ExtendedContext

if 'DATABASE_URL' not in os.environ:
    raise ImportError('DATABASE_URL not found in environment')

# Human-readable action labels per subcommand, consumed by check_approval_security
# (mirrors the ctx.obj['security_text'] convention used by check_security).
_SECURITY_TEXT = {
    'list': 'list approvals',
    'show': 'view an approval request',
    'approve': 'approve requests',
    'reject': 'reject requests',
}


def _parse_id_spec(spec: str) -> List[int]:
    """Parse a single id-spec token such as ``90``, ``92-95``, or a whole
    comma-separated combination such as ``90,92-95,99-100`` into a list of ints.
    Raises ``ValueError`` on anything that isn't a plain integer or an
    ascending ``start-end`` range."""
    ids = []
    for part in spec.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            start_text, _, end_text = part.partition('-')
            start, end = int(start_text), int(end_text)
            if end < start:
                raise ValueError(f"Invalid range {part!r}: end must not be before start.")
            ids.extend(range(start, end + 1))
        else:
            ids.append(int(part))
    return ids


def _resolve_ids(ids: tuple) -> Optional[List[int]]:
    if len(ids) == 1 and ids[0].lower() == 'all':
        return [row['id'] for row in list_pending()]
    try:
        # Each token may itself be a comma-separated list of ids/ranges (e.g. "90,92-95,99-100"),
        # and multiple such tokens may be passed as separate arguments (they're combined here).
        resolved = []
        for token in ids:
            resolved.extend(_parse_id_spec(token))
        # De-duplicate while preserving the requested order.
        seen = set()
        deduped = []
        for one_id in resolved:
            if one_id not in seen:
                seen.add(one_id)
                deduped.append(one_id)
        return deduped
    except ValueError:
        return None


@gyrobot.group('approvals', cls=ClickAliasedGroup, aliases=['approval'])
@click.pass_context
def approvals(ctx: ExtendedContext):
    """Review and act on queued command-approval requests"""
    ctx.ensure_object(dict)
    ctx.obj['security_text'] = _SECURITY_TEXT


@approvals.command('list')
@click.argument('ids', nargs=-1)
@click.pass_context
@check_approval_security(access=ACCESS_APPROVE)
def list_approvals(ctx: ExtendedContext, ids: tuple):
    """List pending approval requests, or the given ones (ids, ranges, comma lists) whatever their status"""
    if ids:
        request_ids = _resolve_ids(ids)
        if request_ids is None:
            ctx.chat.send_text("Invalid request id(s). Use numeric ids, ranges (e.g. `92-95`) or a "
                               "comma-separated combination.", is_error=True)
            return
        rows = [row for row in map(get, request_ids) if row]
        missing = sorted(set(request_ids) - {row['id'] for row in rows})
        if missing:
            ctx.chat.send_text(f"Not found: *#{compress_ids(missing)}*.", is_error=True)
        if not rows:
            return
        table = [{
            'ID': row['id'],
            'When': row['created_at'].strftime('%Y-%m-%d %H:%M'),
            'Status': row['status'],
            'Requested by': row['requested_by_name'],
            'Command': row['command'],
            'Summary': row['summary'],
        } for row in rows]
        ctx.chat.send_table(title='Approval requests', table=table)
        return
    pending = list_pending()
    if not pending:
        ctx.chat.send_text("No pending approval requests.")
        return
    table = [{
        'ID': row['id'],
        'When': row['created_at'].strftime('%Y-%m-%d %H:%M'),
        'Requested by': row['requested_by_name'],
        'Command': row['command'],
        'Summary': row['summary'],
    } for row in pending]
    ctx.chat.send_table(title='Pending approvals', table=table)


@approvals.command('show')
@click.argument('request_id', type=int)
@click.pass_context
@check_approval_security(access=ACCESS_APPROVE)
def show_approval(ctx: ExtendedContext, request_id: int):
    """Show full detail of a single approval request"""
    row = get(request_id)
    if row is None:
        ctx.chat.send_text(f"Request #{request_id} not found.", is_error=True)
        return
    params = ', '.join(f"{k}={v}" for k, v in row['params'].items())
    lines = [
        f"*Request #{row['id']}* — `{row['status']}`",
        f"Command: `{row['command']}`",
        f"Summary: {row['summary']}",
        f"Parameters: {params}",
        f"Requested by: {row['requested_by_name']} at {row['created_at']:%Y-%m-%d %H:%M}",
    ]
    if row['decided_at']:
        lines.append(f"Decided by: {row['decided_by_name']} at {row['decided_at']:%Y-%m-%d %H:%M}")
    if row['result']:
        lines.append(f"Result:\n```\n{row['result']}\n```")
    ctx.chat.send_text('\n'.join(lines))


@approvals.command('approve')
@click.argument('ids', nargs=-1, required=True)
@click.pass_context
@check_approval_security(access=ACCESS_APPROVE)
def approve(ctx: ExtendedContext, ids: tuple):
    """Approve and execute one or more requests.

    IDS accepts numeric ids, ranges (``92-95``), and comma-separated
    combinations of both (e.g. ``90,92-95,99-100``); use `all` for every
    pending request.
    """
    request_ids = _resolve_ids(ids)
    if request_ids is None:
        ctx.chat.send_text(
            "Invalid request id(s). Use numeric ids, ranges (e.g. `92-95`), a "
            "comma-separated combination (e.g. `90,92-95,99-100`), or `all`.", is_error=True)
        return
    if not request_ids:
        ctx.chat.send_text("No pending requests to approve.")
        return
    batch = Batch(approver=_approver_name(ctx))
    message = ctx.obj['message']
    tables = ResultTables(message.conversation) if len(request_ids) > 1 else None
    if tables:
        ctx.obj['message'] = Message(tables, message.timestamp, message.permalink, message.text)
        ctx.obj[DIGEST_KEY] = []
    try:
        for request_id in request_ids:
            if tables:
                tables.label = f"#{request_id}"
            _approve_one(ctx, request_id, batch)
    finally:
        if tables:
            ctx.obj['message'] = message
            tables.flush()
            digest = ctx.obj.pop(DIGEST_KEY)
            if digest:
                send_digest(ctx, digest)
    _flush(ctx, batch)


def _approve_one(ctx: ExtendedContext, request_id: int, batch: Batch) -> None:
    row = get(request_id)
    if row is None:
        batch.problems.append(f"Request #{request_id} not found.")
        return
    if row['status'] != 'pending':
        batch.problems.append(f"Request #{request_id} is already `{row['status']}`.")
        return
    if row['requested_by_user_id'] == ctx.chat.user_id and not _allow_self_approval():
        batch.problems.append(f"You can't approve your own request #{request_id}.")
        return

    set_decision(request_id, 'approved', ctx.chat.user_id, batch.approver)
    try:
        result = execute_approved(ctx, row) or 'Done.'
        set_result(request_id, 'executed', str(result))
        row = get(request_id)
        batch.approved.append(row)
    except Exception as ex:
        error_text = ''.join(traceback.format_exception(type(ex), ex, ex.__traceback__))
        set_result(request_id, 'failed', error_text)
        ctx.logger.error(f"Approval execution failed for #{request_id}: {ex!r}")
        batch.failed.append((row, repr(ex)))


@approvals.command('reject')
@click.argument('ids', nargs=-1, required=True)
@click.option('-r', '--reason', default='', help='Reason for rejection')
@click.pass_context
@check_approval_security(access=ACCESS_APPROVE)
def reject(ctx: ExtendedContext, ids: tuple, reason: str):
    """Reject one or more pending requests.

    IDS accepts numeric ids, ranges (``92-95``), and comma-separated
    combinations of both (e.g. ``90,92-95,99-100``); use `all` for every
    pending request.
    """
    request_ids = _resolve_ids(ids)
    if request_ids is None:
        ctx.chat.send_text(
            "Invalid request id(s). Use numeric ids, ranges (e.g. `92-95`), a "
            "comma-separated combination (e.g. `90,92-95,99-100`), or `all`.", is_error=True)
        return
    if not request_ids:
        ctx.chat.send_text("No pending requests to reject.")
        return
    batch = Batch(approver=_approver_name(ctx), reason=reason)
    for request_id in request_ids:
        row = get(request_id)
        if row is None:
            batch.problems.append(f"Request #{request_id} not found.")
            continue
        if row['status'] != 'pending':
            batch.problems.append(f"Request #{request_id} is already `{row['status']}`.")
            continue
        set_decision(request_id, 'rejected', ctx.chat.user_id, batch.approver)
        if reason:
            set_result(request_id, 'rejected', f"Rejected: {reason}")
        row = get(request_id)
        batch.rejected.append(row)
    _flush(ctx, batch)


def _identities(user_id: str | None) -> set[str]:
    """The ids a person is known by: the id itself plus the email and login of their linked account."""
    if not user_id:
        return set()
    return {user_id.lower(), *slack_aliases(user_id)}


def is_own_request(ctx: ExtendedContext, row: dict) -> bool:
    """Whether the caller made the request: same Slack member id or web/API user id, or the same linked account
    (a Slack member and a web login of the same person share the account's email and login)."""
    mine = _identities(ctx.chat.user_id)
    owner = _identities(row['requested_by_user_id'])
    if email := (row.get('meta') or {}).get('requester_email'):
        owner.add(email.lower())
    return bool(mine & owner)


@approvals.command('cancel')
@click.argument('ids', nargs=-1, required=True)
@click.pass_context
def cancel(ctx: ExtendedContext, ids: tuple):
    """Cancel your own pending requests.

    IDS accepts numeric ids, ranges (``92-95``), and comma-separated combinations of both. Only requests made by
    you (by your Slack member id or your linked web user) can be cancelled, and only while they are pending.
    """
    request_ids = None if ids and ids[0].lower() == 'all' else _resolve_ids(ids)
    if not request_ids:
        ctx.chat.send_text("Invalid request id(s). Use numeric ids, ranges (e.g. `92-95`) or a comma-separated "
                           "combination.", is_error=True)
        return
    name = _approver_name(ctx)
    cancelled, problems = [], []
    for request_id in request_ids:
        row = get(request_id)
        if row is None or not is_own_request(ctx, row):
            problems.append(f"Request #{request_id} not found among your requests.")
        elif row['status'] != 'pending':
            problems.append(f"Request #{request_id} is already `{row['status']}`.")
        else:
            set_decision(request_id, 'cancelled', ctx.chat.user_id, name)
            cancelled.append(row)
    if problems:
        ctx.chat.send_text('\n'.join(problems), is_error=True)
    if cancelled:
        noun = 'request' if len(cancelled) == 1 else 'requests'
        ids_text = compress_ids(row['id'] for row in cancelled)
        ctx.chat.send_text(f":wastebasket: Cancelled {len(cancelled)} {noun}: *#{ids_text}*.")
        notify = _notify_channel()
        if notify and notify != ctx.chat.channel_id:
            ctx.chat.send_text(f":wastebasket: {name} cancelled {len(cancelled)} {noun}: *#{ids_text}*.",
                               channel=notify)


def _approver_name(ctx: ExtendedContext) -> str:
    try:
        return ctx.chat.get_user_info(ctx.chat.user_id).get('real_name', ctx.chat.user_id)
    except Exception:
        return ctx.chat.user_id


def _requester_channel(ctx: ExtendedContext, row: dict) -> str | None:
    """The channel the requester is told in: where the request came from, or the approval notifications channel
    for a request made through the web UI or the API (``$webui``, ``$api``). None when that is this channel."""
    channel = row.get('channel_id')
    if channel and channel.startswith('$'):
        channel = _notify_channel()
    return channel if channel and channel != ctx.chat.channel_id else None


def _send_decision_email(batch: Batch) -> None:
    """The ``approval`` log email: one digest per run, even for a single request."""
    try:
        rows = batch.digest_rows()
        if rows:
            send_email_log('approval_batch', subject=f"Approval decisions: {len(rows)}",
                           approver=batch.approver, rows=rows)
    except Exception as e:
        logging.getLogger(__name__).warning(f"Could not send the approval email: {e!r}")


def _flush(ctx: ExtendedContext, batch: Batch) -> None:
    """Send what a batch did: one message to the approver, one per requester channel and one to the approvals
    notification channel (instead of several per request), and the decision email."""
    _send_decision_email(batch)
    for text, is_error in batch.approver_messages():
        ctx.chat.send_text(text, is_error=is_error)
    notify = _notify_channel()
    channel_messages = batch.channel_messages() if notify and notify != ctx.chat.channel_id else []
    for channel, text in batch.requester_messages(lambda row: _requester_channel(ctx, row)).items():
        if not (channel == notify and channel_messages):  # the channel message already tells the approvals team
            ctx.chat.send_text(text, channel=channel)
    for text in channel_messages:
        ctx.chat.send_text(text, channel=notify)

