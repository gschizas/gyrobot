"""Linking existing Crowd users to accounts: the suggestions, the link itself, the command checks and the web page."""
import os
import unittest
from unittest import mock
from uuid import uuid4

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from fastapi.testclient import TestClient

from backend.accounts import Account, Provision
from backend.people import crowd_accounts
from commands.onboarding import crowd, linking
from webapp import main
from webapp.routers import web


def account(email, **metadata):
    return Account(id=uuid4(), name=email, primary_email=email, team=None, metadata=metadata)


class UnlinkedUsersTest(unittest.TestCase):
    def suggestions(self, users, accounts, provisions=()):
        with mock.patch.object(crowd_accounts, 'get_all_accounts', return_value=accounts), \
                mock.patch.object(crowd_accounts, 'get_provisions', return_value=list(provisions)):
            return {u['name']: (u['suggestion'], u['matched_by']) for u in crowd_accounts.unlinked_users(users)}

    def test_matches_by_email_then_by_username(self):
        accounts = [account('alice@x.test'), account('bob.smith@x.test', additional_emails=['bsmith@out.test']),
                    account('carol@x.test')]
        users = [{'name': 'a-user', 'email': 'ALICE@x.test'}, {'name': 'bob.smith', 'email': 'other@y.test'},
                 {'name': 'bsmith', 'email': ''}, {'name': 'nobody', 'email': 'n@y.test'}]
        self.assertEqual(self.suggestions(users, accounts), {
            'a-user': ('alice@x.test', 'email'), 'bob.smith': ('bob.smith@x.test', 'username'),
            'bsmith': ('bob.smith@x.test', 'username'), 'nobody': (None, None)})

    def test_ambiguous_username_has_no_suggestion(self):
        accounts = [account('dan@x.test'), account('dan@y.test')]
        self.assertEqual(self.suggestions([{'name': 'dan', 'email': ''}], accounts), {'dan': (None, None)})

    def test_linked_users_are_skipped(self):
        held = Provision(account_id=uuid4(), resource='crowd', status='deprovisioned', data={'username': 'Alice'})
        self.assertEqual(self.suggestions([{'name': 'alice', 'email': ''}], [account('alice@x.test')], [held]), {})


class LinkTest(unittest.TestCase):
    def test_records_the_provision_and_the_crowd_email(self):
        acc = account('alice@x.test')
        with mock.patch.object(crowd_accounts, 'find_account_by_any_email', return_value=acc), \
                mock.patch.object(crowd_accounts, 'add_additional_email') as add, \
                mock.patch.object(crowd_accounts, 'set_provision_status') as record:
            crowd_accounts.link('alice@x.test', 'a-user', {'name': 'a-user', 'email': 'Alice@Other.test'}, by='bob')
        add.assert_called_once_with(acc.id, 'alice@other.test')
        _, resource, status, data = record.call_args.args
        self.assertEqual((resource, status, data['username'], data['linked_by']), ('crowd', 'active', 'a-user', 'bob'))


class LinkValidateTest(unittest.TestCase):
    def validate(self, params, crowd_user, held=(), acc=None, existing=None):
        api = mock.Mock(get_user=mock.Mock(return_value=crowd_user))
        with mock.patch.object(crowd, 'CrowdApi', return_value=api), mock.patch.object(crowd, 'load_settings'), \
                mock.patch.object(linking, 'extract_email', side_effect=lambda ctx, text: text), \
                mock.patch.object(crowd, 'find_provisions_by_username', return_value=list(held)), \
                mock.patch.object(linking, 'find_account_by_any_email', return_value=acc), \
                mock.patch.object(linking, 'get_provision', return_value=existing):
            return crowd._link_validate(params, mock.Mock())

    def test_username_defaults_to_the_email_login(self):
        params = {'email': 'alice@x.test', 'username': None}
        self.assertIsNone(self.validate(params, {'name': 'Alice'}))
        self.assertEqual(params['username'], 'Alice')

    def test_unknown_crowd_user(self):
        self.assertIn('no user', self.validate({'email': 'alice@x.test', 'username': None}, None))

    def test_already_linked_user_or_account(self):
        held = [Provision(account_id=uuid4(), resource='crowd', status='active', data={})]
        self.assertIn('already linked', self.validate({'email': 'a@x.test', 'username': 'a'}, {'name': 'a'}, held))
        existing = Provision(account_id=uuid4(), resource='crowd', status='active', data={'username': 'other'})
        self.assertIn('already has', self.validate({'email': 'a@x.test', 'username': 'a'}, {'name': 'a'},
                                                   acc=account('a@x.test'), existing=existing))


class WebTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})

    def test_page_lists_users_with_the_suggestion(self):
        users = [{'name': 'alice', 'email': 'alice@x.test', 'active': True, 'suggestion': 'alice@x.test',
                  'matched_by': 'email'}]
        with mock.patch.object(web, '_load_crowd_users', return_value=[]), \
                mock.patch.object(web, 'unlinked_crowd_users', return_value=users):
            text = self.client.get('/onboarding/crowd/unlinked').text
        self.assertIn('name="account_alice"', text)
        self.assertIn('value="alice@x.test"', text)

    def test_submit_queues_a_link_per_ticked_user(self):
        calls = []
        form = {'crowd_user': ['alice', 'bob'], 'account_alice': 'alice@x.test', 'account_bob': ''}
        with mock.patch.object(web, 'run_bot_command', side_effect=lambda args, **kw: calls.append(args) or
                               web.CommandRunResult(True, 0, 'ok', [], None)):
            self.client.post('/onboarding/crowd/unlinked', data=form)
        self.assertEqual(calls, [['onboard', 'crowd', 'link', 'alice@x.test', 'alice']])


if __name__ == '__main__':
    unittest.main()
