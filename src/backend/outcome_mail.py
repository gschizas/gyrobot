"""Sending the onboarding/offboarding notices: to the configured recipients and the person's manager, copying the
requester (kept with the approval request) and whoever approved it."""
from backend.email_logging import configured_recipients, send_email
from backend.manager import refresh_manager, stored_manager_email
from backend.requester import requester_email

TEMPLATE = 'outcome_notice'


def send_outcome_notice(ctx, account, context: dict, template: str = TEMPLATE, requester: str | None = None) -> None:
    """Email ``context`` (see ``offboard_text.email_context``) about ``account``. Best effort: never raises.

    ``requester`` overrides the requester's email, which is otherwise read from the approval request being
    executed (``ctx.obj['_approval_request']``); ``ctx`` is the approver's context.
    """
    try:
        account = refresh_manager(account)
        recipients = [*configured_recipients(), stored_manager_email(account)]
        recipients = list(dict.fromkeys(r for r in recipients if r))
        requester = requester or ((ctx.obj or {}).get('_approval_request') or {}).get('meta', {}).get('requester_email')
        cc = [a for a in dict.fromkeys([requester, requester_email(ctx)]) if a and a not in recipients]
        if recipients:
            send_email(template, to=recipients, cc=cc, **context)
    except Exception as e:
        ctx.logger.warning(f"Could not send the notice about {account.primary_email}: {e!r}")
