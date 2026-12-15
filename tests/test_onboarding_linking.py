"""The helpers shared by the ``onboard crowd link`` and ``onboard jetbrains link`` commands."""
import os
import unittest
from unittest import mock

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from commands.onboarding import linking


class ReportLinkedTest(unittest.TestCase):
    def test_notes_the_outcome_sends_the_table_and_returns_the_line(self):
        ctx = mock.Mock()
        account = mock.Mock(primary_email='a@x.test')
        account.name = 'Alice'
        with mock.patch.object(linking, 'note_onboarding') as note:
            line = linking.report_linked(ctx, 'crowd', 'Crowd user of a@x.test', 'linked it', account)
        self.assertTrue(line.endswith(': linked it'))
        self.assertEqual(note.call_args.args[1], 'crowd')
        self.assertEqual(note.call_args.args[4:], ('a@x.test', 'Alice'))
        table = ctx.chat.send_table.call_args.kwargs
        self.assertEqual(table['title'], 'Crowd user of a@x.test')
        self.assertEqual(table['table'][0]['Result'], 'linked it')

    def test_check_email_rejects_a_non_address(self):
        params = {'email': 'nonsense'}
        with mock.patch.object(linking, 'extract_email', return_value=None):
            self.assertIn('not a valid email', linking.check_email(mock.Mock(), params))
        with mock.patch.object(linking, 'extract_email', return_value='a@x.test'):
            self.assertIsNone(linking.check_email(mock.Mock(), params))
        self.assertEqual(params['email'], 'a@x.test')


if __name__ == '__main__':
    unittest.main()
