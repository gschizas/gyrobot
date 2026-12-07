"""Sending the onboarding/offboarding notices: to the configured recipients and the person's manager, copying the
requester (kept with the approval request) and whoever approved it."""
from backend.messaging.email_logging import configured_recipients, notify_managers, send_email
from backend.accounts.manager import refresh_manager, stored_manager_email
from backend.accounts.requester import requester_email

TEMPLATE = 'outcome_notice'
ONBOARDING_KEY = '_onboarding'


def notice_contacts(ctx) -> dict:
    """The addresses to copy on later notices about a request, to store with the provision: the requester (kept
    with the approval request) and the approver (the user running the command now). Empty ones are left out."""
    requester = ((ctx.obj or {}).get('_approval_request') or {}).get('meta', {}).get('requester_email')
    approver = requester_email(ctx)
    return {key: value for key, value in (('requested_by_email', requester), ('approved_by_email', approver))
            if value}


def note_onboarding(ctx, resource: str, label: str, result, email: str, name: str | None = None) -> None:
    """Remember the outcome of an onboarding command, for the notice sent once the approved request has run
    (see ``approval.execute_approved``). ``result`` is an ``Outcome`` or any text."""
    if ctx.obj is None:
        return
    entry = ctx.obj.setdefault(ONBOARDING_KEY, {'email': email, 'name': name or email, 'outcomes': []})
    entry['outcomes'].append({
        'resource': resource, 'label': label, 'message': str(result), 'status': getattr(result, 'status', 'done'),
        'kind': getattr(result, 'kind', ''), 'details': dict(getattr(result, 'details', {}))})


def send_notice(account, context: dict, cc=(), template: str = TEMPLATE) -> None:
    """Email ``context`` (see ``offboard_text.email_context``) about ``account`` to the configured recipients and the
    person's manager (unless ``notify_managers`` is off in ``config/email.yml``), copying ``cc`` (those already
    addressed are dropped). Raises on failure."""
    managers = notify_managers()
    if managers:
        account = refresh_manager(account)
    recipients = [*configured_recipients(), stored_manager_email(account) if managers else None]
    recipients = list(dict.fromkeys(r for r in recipients if r))
    if recipients:
        send_email(template, to=recipients, cc=[a for a in dict.fromkeys(cc) if a and a not in recipients],
                   **context)


def send_digest(ctx, entries: list[tuple], template: str = 'outcome_digest') -> None:
    """One email for several people. ``entries`` are ``(account, context, requester)`` as for
    ``send_outcome_notice``, ``context`` coming from ``onboard_text.email_context``. The configured recipients get
    everybody, copying the requesters and the approver; each manager gets one email with only their own reports.
    Best effort: never raises."""
    from backend.messaging.onboard_text import digest_context
    try:
        managers = notify_managers()
        if managers:
            entries = [(refresh_manager(account), context, requester) for account, context, requester in entries]
        approver = requester_email(ctx)
        recipients = list(dict.fromkeys(configured_recipients()))
        cc = [a for a in dict.fromkeys([*(e[2] for e in entries), approver]) if a and a not in recipients]
        if recipients:
            send_email(template, to=recipients, cc=cc, **digest_context([e[1] for e in entries]))
        by_manager: dict[str, list] = {}
        for account, context, _ in entries if managers else ():
            manager = stored_manager_email(account)
            if manager and manager not in recipients:
                by_manager.setdefault(manager, []).append(context)
        for manager, contexts in by_manager.items():
            send_email(template, to=manager, **digest_context(contexts))
    except Exception as e:
        ctx.logger.warning(f"Could not send the onboarding digest: {e!r}")


def send_outcome_notice(ctx, account, context: dict, template: str = TEMPLATE, requester: str | None = None) -> None:
    """Email ``context`` about ``account``, copying the requester and the approver. Best effort: never raises.

    ``requester`` overrides the requester's email, which is otherwise read from the approval request being
    executed (``ctx.obj['_approval_request']``); ``ctx`` is the approver's context.
    """
    try:
        requester = requester or ((ctx.obj or {}).get('_approval_request') or {}).get('meta', {}).get('requester_email')
        send_notice(account, context, [requester, requester_email(ctx)], template)
    except Exception as e:
        ctx.logger.warning(f"Could not send the notice about {account.primary_email}: {e!r}")
