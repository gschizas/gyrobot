"""The sentences of the onboarding emails: the request notice and the outcome of each resource (see
``backend.messaging.outcomes``). Same mechanism as ``offboard_text``."""
from backend.messaging.i18n import N_
from backend.messaging.offboard_text import describe

MESSAGES = {
    'github/invited': N_("An invitation to %(github)s, with the GitHub Copilot Business license, was sent to "
                         "%(email)s. Once it is accepted, user %(username)s will be added to team %(team)s "
                         "automatically."),
    'github/assigned': N_("User %(username)s accepted the invitation to %(github)s and was added to team %(team)s."),
    'github/assign_failed': N_("User %(username)s accepted the invitation to %(github)s but could not be added to "
                               "team %(team)s: %(error)s"),
    'crowd/created': N_("User %(username)s was created in %(crowd)s and added to %(team)s."),
    'crowd/updated': N_("The existing user %(username)s in %(crowd)s was updated and added to %(team)s."),
    'jetbrains/assigned': N_("IntelliJ IDEA license %(license_id)s was assigned to %(email)s in %(jetbrains)s "
                             "(team %(team)s)."),
    'slack/linked': N_("Slack account %(member_ids)s with email %(email)s was recorded for the user. No action is "
                       "needed in %(slack)s: the user signs in with their email."),
    'failed': N_("Failed: %(label)s. %(error)s"),
}


def _base(language, now):
    from backend.messaging.email_texts import greeting
    from backend.messaging.i18n import translator
    gettext = translator(language)
    return gettext, greeting(gettext, now)


def email_context(outcomes: list[dict], names: dict[str, str], email: str, person: str,
                  language: str | None = None, now=None) -> dict:
    """Everything ``outcome_notice.html`` and the subject need for the outcome of an onboarding."""
    gettext, greeting = _base(language, now)
    sentences = [(o['status'] == 'done', describe(o, names, email, gettext, MESSAGES)) for o in outcomes]
    return {
        'subject': gettext("Onboarding %(person)s") % {'person': person},
        'title': gettext("Onboarding"),
        'greeting': greeting,
        'person': person,
        'email': email,
        'done_heading': gettext("The following actions were taken:"),
        'not_done_heading': gettext("No action was taken for the following:"),
        'done': [text for ok, text in sentences if ok],
        'not_done': [text for ok, text in sentences if not ok],
    }


def digest_context(contexts: list[dict], language: str | None = None, now=None) -> dict:
    """Everything ``outcome_digest.html`` needs: the outcomes of several onboardings (each from ``email_context``)
    in one table."""
    gettext, greeting = _base(language, now)
    return {
        'subject': gettext("Onboarding: %(count)d people") % {'count': len(contexts)},
        'title': gettext("Onboarding"),
        'greeting': greeting,
        'people': [{'person': c['person'], 'email': c['email'], 'done': c['done'], 'not_done': c['not_done']}
                   for c in contexts],
        'person_heading': gettext("Person"),
        'action_heading': gettext("Outcome"),
    }


def request_context(email: str, team: str | None, requester: str, language: str | None = None, now=None) -> dict:
    """Everything ``onboard_request.html`` needs: the notice that an onboarding was requested.

    The requester is shown as a name or address after a label, so the text needs no gendered wording.
    """
    gettext, greeting = _base(language, now)
    subject = gettext("Onboarding request for %(email)s") % {'email': email}
    if team:
        request = gettext("Onboarding request for %(email)s (team %(team)s).") % {'email': email, 'team': team}
    else:
        request = gettext("Onboarding request for %(email)s.") % {'email': email}
    return {
        'subject': subject,
        'title': gettext("Onboarding request"),
        'greeting': greeting,
        'request': request,
        'submitted_by': gettext("Submitted by: %(requester)s") % {'requester': requester},
    }


def request_batch_context(items: list[tuple[str, str | None]], requesters: list[str],
                          language: str | None = None, now=None) -> dict:
    """Everything ``onboard_request_batch.html`` needs: one notice for several onboarding requests.

    ``items`` are ``(email, team)`` pairs.
    """
    gettext, greeting = _base(language, now)
    rows = [gettext("%(email)s (team %(team)s)") % {'email': email, 'team': team} if team else email
            for email, team in items]
    return {
        'subject': gettext("Onboarding requests: %(count)d") % {'count': len(items)},
        'title': gettext("Onboarding requests"),
        'greeting': greeting,
        'request': gettext("Onboarding requests submitted: %(count)d") % {'count': len(items)},
        'rows': rows,
        'submitted_by': gettext("Submitted by: %(requester)s") % {'requester': ', '.join(requesters)},
        'follow_up': gettext("You will be notified once they are approved and carried out."),
    }
