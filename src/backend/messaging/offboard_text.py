"""The sentences of the offboarding email, one per resource and outcome kind (see ``backend.messaging.outcomes``)."""
from collections.abc import Callable

from backend.messaging.i18n import N_

MESSAGES = {
    'github/removed': N_("User %(username)s was removed from %(github)s, so the GitHub Copilot license was revoked "
                         "too."),
    'github/cancelled_invitation': N_("The pending GitHub Copilot invitation of %(username)s was cancelled."),
    'github/no_invitation': N_("There was no pending GitHub Copilot invitation for %(username)s."),
    'github/not_member': N_("User %(username)s was not a member of %(github)s."),
    'github/no_provision': N_("No GitHub user was found for %(email)s."),
    'crowd/deactivated': N_("User %(username)s was deactivated in %(crowd)s."),
    'crowd/no_user': N_("User %(username)s was not found in %(crowd)s."),
    'crowd/no_provision': N_("There was no account in %(crowd)s."),
    'jetbrains/revoked': N_("IntelliJ IDEA license %(license_ids)s assigned to %(email)s was revoked in "
                            "%(jetbrains)s."),
    'jetbrains/no_license': N_("There was no IntelliJ IDEA license."),
    'jetbrains/no_provision': N_("There was no IntelliJ IDEA license."),
    'slack/manual': N_("Slack accounts to deactivate by hand in %(admin_url)s: %(accounts)s."),
    'slack/already_deactivated': N_("The Slack accounts are already deactivated: %(accounts)s."),
    'slack/none_found': N_("No Slack account was found."),
    'failed': N_("Failed: %(label)s (will be retried). %(error)s"),
}


def email_context(outcomes: list[dict], names: dict[str, str], email: str, person: str,
                  language: str | None = None, now=None) -> dict:
    """Everything ``outcome_notice.html`` and the subject need, in one language."""
    from backend.messaging.email_texts import greeting
    from backend.messaging.i18n import translator
    gettext = translator(language)
    sentences = [(o['status'] == 'done', describe(o, names, email, gettext)) for o in outcomes]
    return {
        'subject': gettext("Offboarding %(person)s") % {'person': person},
        'title': gettext("Offboarding"),
        'greeting': greeting(gettext, now),
        'person': person,
        'email': email,
        'done_heading': gettext("The following actions were taken:"),
        'not_done_heading': gettext("No action was taken for the following:"),
        'done': [text for ok, text in sentences if ok],
        'not_done': [text for ok, text in sentences if not ok],
    }


def describe(outcome: dict, names: dict[str, str], email: str, gettext: Callable[[str], str],
             messages: dict[str, str] | None = None) -> str:
    """The translated sentence for one outcome; unknown kinds keep the English message.

    ``messages`` maps ``resource/kind`` to the sentence (default: the offboarding ones).
    """
    messages = MESSAGES if messages is None else messages
    details = outcome['details']
    key = f"{outcome['resource']}/{outcome['kind']}"
    if key == 'slack/manual' and not details.get('admin_url'):
        details = {**details, 'admin_url': names['slack']}
    if outcome['status'] == 'failed':
        key = 'failed'
    if key not in messages:
        return outcome['message']
    params = {'email': email, 'error': '', 'label': outcome['label'], **names}
    for name, value in details.items():
        params[name] = ', '.join(map(str, value)) if isinstance(value, (list, tuple)) else value
    return gettext(messages[key]) % params
