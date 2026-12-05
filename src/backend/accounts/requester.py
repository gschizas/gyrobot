"""The email address of the person behind a chat, web or API request (to copy them on notification emails)."""
import logging

from backend.accounts.identities import slack_aliases

logger = logging.getLogger(__name__)

WEB_CHANNEL = '$webui'


def requester_email(ctx) -> str | None:
    """The email of ``ctx.chat.user_id``, or ``None`` when it cannot be told (never raises).

    Slack members are looked up through the ``slack`` provision of their account (the Slack profile email is not
    reliable), then through their Slack profile; web users through the directory (the login is the directory login).
    API clients have no email.
    """
    user_id = ctx.chat.user_id
    try:
        if emails := sorted(a for a in slack_aliases(user_id) if '@' in a):
            return emails[0]
        if getattr(ctx.chat, 'channel_name', None) == WEB_CHANNEL:
            return _directory_email(user_id)
        if channel := getattr(ctx.chat, 'get_user_info', None):
            return ((channel(user_id).get('profile') or {}).get('email') or '').strip().lower() or None
    except Exception as e:
        logger.warning(f"Could not find the email of {user_id}: {e!r}")
    return None


def _directory_email(login: str) -> str | None:
    from backend.integrations.crowd_config import load_settings
    from backend.people.ldap_directory import LdapDirectory
    directory = LdapDirectory(load_settings())
    try:
        person = directory.find_person(login)
    finally:
        directory.close()
    return (person.mail or '').lower() or None if person else None
