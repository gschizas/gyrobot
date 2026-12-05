import logging
import types
import unittest
from unittest import mock

from backend.people import slack_accounts
from backend.providers import slack_provision
from backend.people.slack_directory import SlackUser

CTX = types.SimpleNamespace(logger=logging.getLogger('test'))


def user(member_id, email, deleted=False):
    return SlackUser(id=member_id, name=member_id, email=email, deleted=deleted)


class FakeDirectory:
    def __init__(self, by_id=(), by_email=()):
        self.by_id = {u.id: u for u in by_id}
        self.by_email = {u.email: u for u in by_email}

    def get_user(self, member_id):
        return self.by_id.get(member_id)

    def find_by_email(self, email):
        return self.by_email.get(email)

    def admin_url(self):
        return 'https://x.slack.com/admin'


class DeactivateTest(unittest.TestCase):
    def test_active_accounts_are_reported_for_manual_deactivation(self):
        a, b = user('U1AAAAAA', 'a@x.com'), user('U2BBBBBB', 'b@y.com')
        directory = FakeDirectory([a], [b])
        result = slack_provision.deactivate(CTX, ['b@y.com'], ['U1AAAAAA'], directory)
        self.assertEqual('manual', result.kind)
        self.assertIn('U1AAAAAA', result.details['accounts'])
        self.assertIn('U2BBBBBB', result.details['accounts'])
        self.assertEqual('https://x.slack.com/admin', result.details['admin_url'])

    def test_deactivated_and_missing(self):
        gone = user('U1AAAAAA', 'a@x.com', deleted=True)
        self.assertEqual('already_deactivated',
                         slack_provision.deactivate(CTX, [], ['U1AAAAAA'], FakeDirectory([gone])).kind)
        self.assertEqual('none_found', slack_provision.deactivate(CTX, ['q@x.com'], [], FakeDirectory()).kind)

    def test_lookup_failure_falls_back_to_manual(self):
        directory = mock.Mock()
        directory.get_user.side_effect = RuntimeError('boom')
        result = slack_provision.deactivate(CTX, ['q@x.com'], ['U1AAAAAA'], directory)
        self.assertEqual('manual', result.kind)
        self.assertIn('q@x.com', result.details['accounts'])


class PendingTest(unittest.TestCase):
    def provision(self, **data):
        return types.SimpleNamespace(account_id=1, status='active', data={
            'member_ids': ['U1AAAAAA'], 'emails': [], 'deactivation_requested_at': '2026-01-02T03:04:05+00:00',
            'deactivation_requested_by': 'U9', **data})

    def run_pending(self, directory, provision):
        account = types.SimpleNamespace(primary_email='a@x.com', name='A')
        with mock.patch.object(slack_accounts, 'get_provisions', return_value=[provision]), \
                mock.patch('backend.accounts.storage.get_account', return_value=account), \
                mock.patch.object(slack_accounts, 'set_provision_status') as set_status:
            return slack_accounts.pending_deactivations(directory), set_status

    def test_still_active_is_listed(self):
        rows, set_status = self.run_pending(FakeDirectory([user('U1AAAAAA', 'a@x.com')]), self.provision())
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0]['checked'])
        set_status.assert_not_called()

    def test_deactivated_is_closed(self):
        directory = FakeDirectory([user('U1AAAAAA', 'a@x.com', deleted=True)])
        rows, set_status = self.run_pending(directory, self.provision())
        self.assertEqual([], rows)
        self.assertEqual('deprovisioned', set_status.call_args.args[2])

    def test_provisions_not_requested_are_skipped(self):
        provision = self.provision()
        del provision.data['deactivation_requested_at']
        rows, _ = self.run_pending(FakeDirectory(), provision)
        self.assertEqual([], rows)

    def test_slack_failure_shows_stored_data(self):
        directory = mock.Mock()
        directory.get_user.side_effect = RuntimeError('boom')
        rows, _ = self.run_pending(directory, self.provision())
        self.assertFalse(rows[0]['checked'])


if __name__ == '__main__':
    unittest.main()
