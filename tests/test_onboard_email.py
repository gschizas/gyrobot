import datetime
import unittest

from backend.messaging.email_texts import DEFAULT_NAMES
from backend.messaging.onboard_text import email_context, request_context
from backend.messaging.outcomes import DONE, FAILED

AFTERNOON = datetime.datetime(2025, 1, 1, 15)


def _outcome(resource, status, kind, **details):
    return {'resource': resource, 'label': resource, 'message': 'x', 'status': status, 'kind': kind,
            'details': details}


class OnboardEmailTest(unittest.TestCase):
    def test_outcomes_split_and_translated(self):
        outcomes = [
            _outcome('github', DONE, 'invited', username='tuser', team='team-a'),
            _outcome('crowd', FAILED, 'failed', error='boom'),
        ]
        context = email_context(outcomes, DEFAULT_NAMES, 't@example.com', 'Test User', 'el', AFTERNOON)
        self.assertEqual(len(context['done']), 1)
        self.assertIn('Στάλθηκε πρόσκληση στο email t@example.com', context['done'][0])
        self.assertIn('tuser', context['done'][0])
        self.assertEqual(len(context['not_done']), 1)
        self.assertIn('boom', context['not_done'][0])

    def test_english_fallback(self):
        context = email_context([_outcome('github', DONE, 'assigned', username='u', team='t')], DEFAULT_NAMES,
                                't@example.com', 'Test User', 'en', AFTERNOON)
        self.assertIn('was added to team t', context['done'][0])

    def test_request_with_and_without_team(self):
        with_team = request_context('t@example.com', 'team-a', 'Req Uester', 'el', AFTERNOON)
        self.assertIn('(ομάδα team-a)', with_team['request'])
        self.assertEqual(with_team['submitted_by'], 'Υποβλήθηκε από: Req Uester')
        without = request_context('t@example.com', None, 'Req Uester', 'el', AFTERNOON)
        self.assertNotIn('ομάδα', without['request'])
