"""What the ``onboard <resource> link`` commands (Crowd, JetBrains) have in common."""
from backend.accounts.storage import LIVE_STATUSES, find_account_by_any_email, get_provision
from backend.arguments import extract_email
from backend.messaging.outcome_mail import note_onboarding
from backend.messaging.outcomes import DONE, Outcome
from backend.providers import RESOURCE_LABELS
from commands.extended_context import ExtendedContext


def check_email(ctx: ExtendedContext, params: dict) -> str | None:
    """Replace ``params['email']`` by the bare address; the error message if it is not one."""
    email = extract_email(ctx, params['email'])
    if not email:
        return f"'{params['email']}' is not a valid email address."
    params['email'] = email
    return None


def already_has(email: str, resource: str, what: str, detail_key: str) -> str | None:
    """The error message when the account with ``email`` already has a live ``resource`` provision.

    ``what`` is how the message names it ("a Crowd user"); ``detail_key`` is the provision data shown in brackets."""
    account = find_account_by_any_email(email)
    existing = get_provision(account.id, resource) if account else None
    if existing and existing.status in LIVE_STATUSES:
        return f"{email} already has {what} ({existing.data.get(detail_key, 'unknown')})."
    return None


def report_linked(ctx: ExtendedContext, resource: str, title: str, message: str, account) -> str:
    """Tell the person, the chat and the caller that ``resource`` was linked to ``account``."""
    label = RESOURCE_LABELS[resource]
    note_onboarding(ctx, resource, label, Outcome(message, DONE, 'linked'), account.primary_email, account.name)
    ctx.chat.send_table(title=title, table=[{'Resource': label, 'Result': message}])
    return f"{label}: {message}"
