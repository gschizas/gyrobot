"""Slack account deactivation (semi-automatic).

A free Slack workspace has no supported API to deactivate a member (SCIM and ``admin.users.*`` need a paid plan),
so this finds every Slack account of the person (by member id and by each known email) and reports them with the
link to the workspace's admin page, for an administrator to finish by hand. The provision stays active until a
later ``offboard`` finds every account deactivated, so the same command confirms the manual step.
"""
from backend.messaging.outcomes import NOTHING, Outcome
from backend.people.slack_directory import SlackDirectory, SlackUser


def find_accounts(directory: SlackDirectory, emails: list[str], member_ids: list[str]) -> list[SlackUser]:
    found: dict[str, SlackUser] = {}
    for member_id in member_ids:
        if user := directory.get_user(member_id):
            found[user.id] = user
    for email in emails:
        if user := directory.find_by_email(email):
            found.setdefault(user.id, user)
    return list(found.values())


def describe_accounts(users: list[SlackUser]) -> str:
    return ', '.join(f"{u.id} ({u.email})" if u.email else u.id for u in users)


def deactivate(ctx, emails: list[str], member_ids: list[str], directory: SlackDirectory | None = None) -> Outcome:
    """Find every Slack account of one person; it cannot deactivate them, see the module docstring.

    A person may have several Slack accounts (signed up with different emails), so this takes all the known member
    ids plus every email the person is known by.
    """
    try:
        directory = directory or SlackDirectory()
        users = find_accounts(directory, emails, member_ids)
        admin_url = directory.admin_url()
    except Exception as e:
        ctx.logger.warning(f"Could not look up the Slack accounts of {emails}: {e!r}")
        accounts = ', '.join([*member_ids, *emails])
        return Outcome(f"Could not look the Slack accounts up ({e}); deactivate by hand: {accounts}",
                       NOTHING, 'manual', accounts=accounts, admin_url='')
    active = [u for u in users if not u.deleted]
    if not users:
        return Outcome("No Slack account found", NOTHING, 'none_found')
    if not active:
        return Outcome(f"The Slack accounts are already deactivated: {describe_accounts(users)}", NOTHING,
                       'already_deactivated', accounts=describe_accounts(users))
    ctx.logger.info(f"Slack accounts to deactivate by hand: {describe_accounts(active)}")
    return Outcome(f"Slack accounts to deactivate by hand in {admin_url or 'the workspace admin page'}: "
                   f"{describe_accounts(active)}", NOTHING, 'manual', accounts=describe_accounts(active), admin_url=admin_url or '')
