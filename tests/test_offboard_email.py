import datetime
import pathlib
import unittest

import jinja2

from backend.messaging.email_texts import DEFAULT_NAMES, greeting
from backend.messaging.i18n import translator
from backend.messaging.offboard_text import email_context
from backend.messaging.outcomes import DONE, FAILED, NOTHING, Outcome

TEMPLATES = pathlib.Path(__file__).parent.parent / 'email_templates'
AFTERNOON = datetime.datetime(2025, 1, 1, 15)


def _outcome(resource, message, status, kind, **details):
    return {'resource': resource, 'label': resource, 'message': message, 'status': status, 'kind': kind,
            'details': details}


class OffboardEmailTest(unittest.TestCase):
    OUTCOMES = [
        _outcome('crowd', 'x', DONE, 'deactivated', username='tuser'),
        _outcome('jetbrains', 'x', NOTHING, 'no_provision'),
        _outcome('github', 'boom', FAILED, 'failed', error='timeout'),
    ]

    def render(self, outcomes, language):
        context = email_context(outcomes, DEFAULT_NAMES, 't@example.com', 'Test User', language, AFTERNOON)
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), autoescape=True)
        return env.get_template('outcome_notice.html').render(bot_name='bot', **context)

    def test_greek(self):
        html = self.render(self.OUTCOMES, 'el')
        for text in ('Καλησπέρα.', '☑️', '✖️', 'Απενεργοποιήθηκε ο χρήστης tuser από το Crowd',
                     'Δεν είχε άδεια για IntelliJ IDEA', 'timeout'):
            self.assertIn(text, html)
        self.assertNotIn('Good afternoon', html)

    def test_english(self):
        html = self.render(self.OUTCOMES, 'en')
        self.assertIn('Good afternoon.', html)
        self.assertIn('User tuser was deactivated in Crowd.', html)
        self.assertNotIn('Καλησπέρα', html)

    def test_unknown_kind_falls_back_to_message(self):
        self.assertIn('something odd', self.render([_outcome('azdo', 'something odd', NOTHING, 'external')], 'el'))

    def test_unknown_language_falls_back_to_english(self):
        self.assertEqual('Good morning.', translator('xx')('Good morning.'))

    def test_outcome_is_a_string(self):
        outcome = Outcome('hello', DONE, 'k', a=1)
        self.assertEqual('hello', outcome)
        self.assertEqual(1, outcome.details['a'])

    def test_greeting_by_hour(self):
        gettext = translator('el')
        self.assertEqual('Καλημέρα.', greeting(gettext, datetime.datetime(2025, 1, 1, 9)))
        self.assertEqual('Καλησπέρα.', greeting(gettext, datetime.datetime(2025, 1, 1, 12)))
