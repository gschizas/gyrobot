import datetime
import pathlib
import unittest

import jinja2

from backend.email_texts import DEFAULT_NAMES, greeting
from backend.outcomes import DONE, FAILED, NOTHING, Outcome

TEMPLATES = pathlib.Path(__file__).parent.parent / 'email_templates'


def _outcome(resource, message, status, kind, **details):
    return {'resource': resource, 'label': resource, 'message': message, 'status': status, 'kind': kind,
            'details': details}


class OffboardEmailTest(unittest.TestCase):
    def render(self, outcomes):
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), autoescape=True)
        return env.get_template('offboard_notice.html').render(
            outcomes=outcomes, names=DEFAULT_NAMES, greeting=greeting(datetime.datetime(2025, 1, 1, 15)),
            name='Test User', email='t@example.com', bot_name='bot')

    def test_sections_and_emoji(self):
        html = self.render([
            _outcome('crowd', 'x', DONE, 'deactivated', username='tuser'),
            _outcome('jetbrains', 'x', NOTHING, 'no_provision'),
            _outcome('github', 'boom', FAILED, 'failed', error='timeout'),
        ])
        self.assertIn('Καλησπέρα.', html)
        self.assertIn('☑️', html)
        self.assertIn('✖️', html)
        self.assertIn('Απενεργοποιήθηκε ο χρήστης tuser', html)
        self.assertIn('Δεν είχε άδεια για IntelliJ IDEA', html)
        self.assertIn('timeout', html)

    def test_unknown_kind_falls_back_to_message(self):
        self.assertIn('something odd', self.render([_outcome('azdo', 'something odd', NOTHING, 'external')]))

    def test_outcome_is_a_string(self):
        outcome = Outcome('hello', DONE, 'k', a=1)
        self.assertEqual('hello', outcome)
        self.assertEqual(1, outcome.details['a'])

    def test_greeting_by_hour(self):
        self.assertEqual('Καλημέρα.', greeting(datetime.datetime(2025, 1, 1, 9))['el'])
        self.assertEqual('Καλησπέρα.', greeting(datetime.datetime(2025, 1, 1, 12))['el'])
