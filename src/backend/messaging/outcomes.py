"""The result of removing a person from one resource, for the chat table and the notification email.

``Outcome`` is a ``str`` (the English message the chat has always shown), so code that only joins or prints the
messages keeps working; the status and details let the email say precisely what happened.
"""

DONE = 'done'        # something was changed
NOTHING = 'nothing'  # nothing to do (already gone, never existed, not supported)
FAILED = 'failed'    # tried and failed; still live, to be retried


class Outcome(str):
    status: str
    kind: str
    details: dict

    def __new__(cls, message: str, status: str = DONE, kind: str = '', **details):
        outcome = super().__new__(cls, message)
        outcome.status = status
        outcome.kind = kind
        outcome.details = details
        return outcome
