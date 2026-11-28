"""``onboard whois`` with a bare login instead of a full email."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from backend.accounts import Account
from commands import onboarding


def account(email, **metadata):
    return Account(id=uuid4(), name=email.split('@')[0], primary_email=email, team='t', metadata=metadata)


class SlackValidateTest(unittest.TestCase):
    def test_approval_calls_validate_with_the_context(self):
        self.assertIsNone(onboarding._slack_validate({'member_ids': ['U1AAAAA']}, object()))
        self.assertIn('Not a Slack member ID', onboarding._slack_validate({'member_ids': ['nope']}, object()))


class FindByLoginTest(unittest.TestCase):
    def setUp(self):
        self.ctx = mock.Mock()

    def run_lookup(self, accounts, github=(), login='alice'):
        with mock.patch.object(onboarding, 'find_accounts_by_login', return_value=accounts), \
                mock.patch.object(onboarding, 'find_provisions_by_username',
                                  return_value=[SimpleNamespace(account_id=a.id) for a in github]), \
                mock.patch.object(onboarding, 'get_account', side_effect=lambda i: next(a for a in github if a.id == i)):
            return onboarding._find_by_login(self.ctx, login)

    def test_email_login_wins(self):
        found = account('alice@x.test')
        self.assertIs(self.run_lookup([found], github=[account('other@x.test')]), found)

    def test_falls_back_to_github_username(self):
        found = account('someone@x.test')
        self.assertIs(self.run_lookup([], github=[found]), found)

    def test_several_matches_are_refused(self):
        self.assertIsNone(self.run_lookup([account('alice@x.test'), account('alice@y.test')]))
        self.assertTrue(self.ctx.chat.send_text.call_args.kwargs['is_error'])

    def test_nothing_found(self):
        self.assertIsNone(self.run_lookup([]))
        self.assertIn('No account found', self.ctx.chat.send_text.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
