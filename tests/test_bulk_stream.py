"""Bulk results: streamed row by row (NDJSON) when asked, a plain list page otherwise; one notice per batch."""
import json
import os
import unittest
from unittest import mock

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from fastapi.testclient import TestClient

from webapp import main, streaming
from webapp.command_runner import CommandRunResult
from webapp.routers import web


def fake_run(args, **kwargs):
    if args[-1] == 'bad@x.test':
        return CommandRunResult(False, 1, '', [{'type': 'text', 'text': 'No such person', 'is_error': True}], 'x')
    return CommandRunResult(True, 0, '', [{'type': 'text', 'text': f'Queued {args[-1]}', 'is_error': False}])


class MrkdwnTest(unittest.TestCase):
    def test_converts_and_escapes(self):
        html = streaming.mrkdwn_to_html('*#1234* `x` <https://a.test/?q=1&b=2|link> _it_ <script> snake_case_name')
        self.assertEqual(
            '<strong>#1234</strong> <code>x</code> <a href="https://a.test/?q=1&amp;b=2" target="_blank" '
            'rel="noopener">link</a> <em>it</em> &lt;script&gt; snake_case_name', html)


class BulkStreamTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})
        self.form = {'email': ['a@x.test', 'bad@x.test']}

    def post(self, **kwargs):
        with mock.patch.object(web, 'run_bot_command', side_effect=fake_run), \
                mock.patch.object(streaming, 'flush_queue_batch') as flush:
            return self.client.post('/onboarding/github/reinvite', data=self.form, **kwargs), flush

    def test_streams_one_json_line_per_row_then_done(self):
        response, flush = self.post(headers={'X-Stream': '1'})
        rows = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual([r.get('title') for r in rows], ['a@x.test', 'bad@x.test', None])
        self.assertEqual([r.get('ok') for r in rows[:2]], [True, False])
        self.assertEqual(rows[0]['lines'], [{'text': 'Queued a@x.test', 'html': 'Queued a@x.test', 'error': False}])
        self.assertEqual(rows[2], {'done': True, 'count': 2})
        flush.assert_not_called()  # nothing was really queued by the fake command

    def test_without_the_header_the_list_is_a_page(self):
        response, _ = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="bulk-results"', response.text)
        self.assertIn('No such person', response.text)
        self.assertNotIn('<table', response.text)

    def test_a_failure_ends_the_stream_with_a_message(self):
        with mock.patch.object(web, 'run_bot_command', side_effect=[fake_run(['a@x.test']), RuntimeError('boom')]):
            response = self.client.post('/onboarding/github/reinvite', data=self.form, headers={'X-Stream': '1'})
        last = json.loads(response.text.splitlines()[-1])
        self.assertIn('boom', last['fatal'])


if __name__ == '__main__':
    unittest.main()
