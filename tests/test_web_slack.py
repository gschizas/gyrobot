"""Slack onboarding web page: account details, member list and the form arguments."""
import io
import os
import pathlib
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from unittest import mock
from uuid import uuid4

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from backend.accounts import Account, Provision
from backend.people.slack_directory import SlackUser
from webapp import cache, favicons, main
from webapp.routers import web

ACCOUNT = Account(name='Alice Smith', primary_email='alice@x.test', team='team-a',
                  metadata={'additional_emails': ['alice@out.test']})


class SlackFormTest(unittest.TestCase):
    def setUp(self):
        cache.clear()
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})

    def test_page_renders_the_pickers(self):
        text = self.client.get('/onboarding/slack').text
        self.assertIn('attachSlackPicker', text)
        self.assertIn('slack-members', text)

    def test_account_details_by_any_email(self):
        provision = Provision(account_id=uuid4(), resource='slack', status='active', data={'member_ids': ['U1AAAAA']},
                              created_at=datetime.now(timezone.utc))
        with mock.patch.object(web, 'find_account_by_any_email', return_value=ACCOUNT), \
                mock.patch.object(web, 'get_provision', return_value=provision):
            data = self.client.get('/onboarding/slack/account', params={'email': 'alice@out.test'}).json()
        self.assertEqual((data['found'], data['name'], data['team']), (True, 'Alice Smith', 'team-a'))
        self.assertEqual(data['additional_emails'], ['alice@out.test'])
        self.assertEqual(data['member_ids'], ['U1AAAAA'])

    def test_unknown_account(self):
        with mock.patch.object(web, 'find_account_by_any_email', return_value=None):
            self.assertEqual(self.client.get('/onboarding/slack/account', params={'email': 'x@y.test'}).json(),
                             {'found': False})

    def test_members_skip_bots_and_are_sorted(self):
        users = [SlackUser('U2BBBBB', 'Zoe', 'zoe@x.test'), SlackUser('UBOT111', 'Bot', '', is_bot=True),
                 SlackUser('U3CCCCC', 'Old', 'old@x.test', deleted=True), SlackUser('U1AAAAA', 'Alice', 'a@x.test')]
        with mock.patch.object(web, 'SlackDirectory') as directory:
            directory.return_value.list_users.return_value = users
            members = self.client.get('/onboarding/slack/members').json()['members']
        self.assertEqual([m['id'] for m in members], ['U1AAAAA', 'U2BBBBB', 'U3CCCCC'])

    def test_members_error_is_reported(self):
        with mock.patch.object(web, 'SlackDirectory', side_effect=RuntimeError('no token')):
            response = self.client.get('/onboarding/slack/members')
        self.assertEqual(response.status_code, 502)
        self.assertIn('no token', response.json()['error'])

    def test_users_page_lists_provisions(self):
        provision = Provision(account_id=uuid4(), resource='github', status='active', data={'username': 'alice-gh'})
        with mock.patch.object(web, 'list_accounts_with_provisions', return_value=[(ACCOUNT, [provision])]), \
                mock.patch.object(web, 'list_team_members', return_value=[]), \
                mock.patch.object(web, 'list_roles', return_value=[]), \
                mock.patch.object(web, '_slack_workspace_url', return_value=None):
            text = self.client.get('/onboarding/users').text
        self.assertIn('alice@out.test', text)
        self.assertIn('alice-gh', text)

    def test_users_page_links_and_roles(self):
        account = Account(id=uuid4(), name='Alice Smith', primary_email='alice@x.test', team='team-a')
        github = Provision(account_id=account.id, resource='github', status='active', data={'username': 'alice-gh'})
        slack = Provision(account_id=account.id, resource='slack', status='active', data={'member_ids': ['U1AAAAA']})
        crowd = Provision(account_id=account.id, resource='crowd', status='active', data={'username': 'v-alice'})
        members = [{'account_id': account.id, 'team': 'team-a', 'role_key': 'lead'},
                   {'account_id': account.id, 'team': 'team-b', 'role_key': 'lead'}]
        role = mock.Mock(key='lead', display_name='Team Lead')
        with mock.patch.object(web, 'list_accounts_with_provisions', return_value=[(account, [github, slack, crowd])]), \
                mock.patch.object(web, '_crowd_url', return_value='https://c.test/crowd'), \
                mock.patch.object(web, 'list_team_members', return_value=members), \
                mock.patch.object(web, 'list_roles', return_value=[role]), \
                mock.patch.object(web, '_slack_workspace_url', return_value='https://w.slack.com'):
            text = self.client.get('/onboarding/users').text
        self.assertIn('href="https://github.com/alice-gh"', text)
        self.assertIn('href="https://w.slack.com/team/U1AAAAA"', text)
        self.assertIn('href="https://c.test/crowd/console/secure/user/view.action?name=v-alice"', text)
        self.assertIn('<small>Team Lead</small>', text)
        self.assertIn('<small>team-b: Team Lead</small>', text)

    def test_unlinked_page_lists_only_unknown_members(self):
        members = [{'id': 'U1AAAAA', 'name': 'Alice', 'email': 'alice@x.test', 'deleted': False},
                   {'id': 'U2BBBBB', 'name': 'Contractor', 'email': 'c@out.test', 'deleted': False}]
        with mock.patch.object(web, '_load_slack_members', return_value=members), \
                mock.patch.object(web, 'unlinked_members', return_value=members[1:]), \
                mock.patch.object(web, 'allowed_email_domains', return_value=['x.test']):
            text = self.client.get('/onboarding/slack/unlinked').text
        self.assertIn('U2BBBBB', text)
        self.assertNotIn('U1AAAAA', text)
        self.assertIn('outside the company', text)
        self.assertIn('/onboarding/favicon/out.test', text)
        self.assertIn('data-domain="out.test"', text)
        self.assertNotIn('&#34;', text)
        self.assertIn('Export Excel', text)

    def test_unlinked_export_is_an_excel_file_with_the_filters_applied(self):
        members = [{'id': 'U1AAAAA', 'name': 'Alice', 'email': 'alice@x.test', 'deleted': False},
                   {'id': 'U2BBBBB', 'name': 'Contractor', 'email': 'c@out.test', 'deleted': False},
                   {'id': 'U3CCCCC', 'name': 'Old', 'email': 'old@out.test', 'deleted': True}]
        with mock.patch.object(web, '_load_slack_members', return_value=members), \
                mock.patch.object(web, 'unlinked_members', return_value=members), \
                mock.patch.object(web, 'allowed_email_domains', return_value=['x.test']):
            response = self.client.get('/onboarding/slack/unlinked/export', params={'domain': 'out.test'})
            with_deleted = self.client.get('/onboarding/slack/unlinked/export',
                                           params={'domain': 'out.test', 'deleted': '1'})
        self.assertIn('spreadsheetml', response.headers['content-type'])
        self.assertIn('attachment', response.headers['content-disposition'])
        self.assertEqual(self._cells(response.content).count('U2BBBBB'), 1)
        self.assertNotIn('U3CCCCC', self._cells(response.content))
        cells = self._cells(with_deleted.content)
        self.assertIn('U2BBBBB', cells)
        self.assertIn('U3CCCCC', cells)
        self.assertNotIn('U1AAAAA', cells)

    def test_users_export_applies_resource_and_status_filters(self):
        def person(name, *provisions):
            return {'account': Account(name=name, primary_email=f'{name}@x.test', team='t'), 'roles': [('t', 'Lead')],
                    'provisions': [Provision(account_id=uuid4(), resource=r, status=s, data={}) for r, s in provisions],
                    'jetbrains_licenses': []}
        people = [person('alice', ('github', 'active'), ('slack', 'active')), person('bob', ('github', 'removed')),
                  person('carol')]
        with mock.patch.object(web, '_people', return_value=people):
            def get(**params):
                return self._cells(self.client.get('/onboarding/users/export', params=params).content)
            everyone, active, searched = get(), get(resource='github', status='active'), get(q='BOB')
        for name in ('alice', 'bob', 'carol'):
            self.assertIn(f'{name}@x.test', everyone)
        self.assertIn('alice@x.test', active)
        self.assertNotIn('bob@x.test', active)
        self.assertNotIn('carol@x.test', active)
        self.assertIn('bob@x.test', searched)
        self.assertNotIn('alice@x.test', searched)

    def test_pending_export(self):
        pending = [{'email': 'a@x.test', 'name': 'A', 'requested_at': '2026-01-02T03:04:05', 'requested_by': 'bob',
                    'accounts': 2, 'checked': True}]
        with mock.patch.object(web, 'pending_deactivations', return_value=pending):
            cells = self._cells(self.client.get('/onboarding/slack/pending/export').content)
        self.assertIn('a@x.test', cells)
        self.assertIn('2026-01-02 03:04', cells)

    @staticmethod
    def _cells(content):
        with zipfile.ZipFile(io.BytesIO(content)) as book:
            return ''.join(book.read(name).decode() for name in book.namelist() if name.startswith('xl/'))

    def test_unlinked_submit_targets(self):
        members = [{'id': 'U1AAAAA', 'name': 'Alice', 'email': 'alice@x.test', 'deleted': False},
                   {'id': 'U2BBBBB', 'name': 'Contractor', 'email': 'c@out.test', 'deleted': False},
                   {'id': 'U3CCCCC', 'name': 'Nomail', 'email': '', 'deleted': False}]
        form = {'member': ['U1AAAAA', 'U2BBBBB', 'U3CCCCC'], 'account_U2BBBBB': 'bob@x.test'}
        with mock.patch.object(web, '_load_slack_members', return_value=members), \
                mock.patch.object(web, 'allowed_email_domains', return_value=['x.test']), \
                mock.patch.object(web, 'run_bot_command') as run:
            run.return_value = web.CommandRunResult(True, 0, '', [])
            self.client.post('/onboarding/slack/unlinked', data=form)
        commands = [c.args[0] for c in run.call_args_list]
        self.assertEqual(commands, [['onboard', 'slack', 'add', 'alice@x.test', 'U1AAAAA'],
                                    ['onboard', 'slack', 'add', 'bob@x.test', 'U2BBBBB']])

    def test_favicon_comes_from_the_local_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            pathlib.Path(folder, 'accenture.com.png').write_bytes(b'PNG')
            with mock.patch.object(favicons, 'FAVICON_DIR', pathlib.Path(folder)), \
                    mock.patch.dict(os.environ, {'FAVICON_SERVICE': ''}):
                found = self.client.get('/onboarding/favicon/accenture.com')
                self.assertEqual((found.status_code, found.headers['content-type'], found.content),
                                 (200, 'image/png', b'PNG'))
                self.assertEqual(self.client.get('/onboarding/favicon/other.example').status_code, 404)

    def test_favicon_rejects_odd_domains(self):
        for domain in ('..%2Fsecret', 'a_b.com', 'localhost', 'x.com%2F..'):
            self.assertEqual(self.client.get(f'/onboarding/favicon/{domain}').status_code, 404, domain)

    def test_fetched_favicon_is_saved(self):
        service = mock.Mock(status_code=200, content=b'ICO', headers={'content-type': 'image/x-icon'})
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(favicons, 'FAVICON_DIR', pathlib.Path(folder)), \
                mock.patch.object(favicons.requests, 'get', return_value=service) as get:
            self.assertEqual(favicons.get_favicon('Example.com'), (b'ICO', 'image/x-icon'))
            self.assertEqual(pathlib.Path(folder, 'example.com.ico').read_bytes(), b'ICO')
            self.assertEqual(favicons.get_favicon('example.com'), (b'ICO', 'image/x-icon'))
        get.assert_called_once()

    def test_short_search_returns_nothing(self):
        with mock.patch.object(web, 'search_accounts') as search:
            self.assertEqual(self.client.get('/onboarding/slack/accounts', params={'q': 'a'}).json(), {'accounts': []})
        search.assert_not_called()


class BuildArgsTest(unittest.TestCase):
    def test_checkbox_values_and_text_fallback(self):
        form = FormData([('email', 'a@x.test'), ('member_ids', 'U1AAAAA'), ('member_ids', 'U2BBBBB, U1AAAAA')])
        self.assertEqual(web._build_args('slack', form), ['onboard', 'slack', 'a@x.test', 'U1AAAAA', 'U2BBBBB'])

    def test_no_members_is_rejected(self):
        self.assertIsNone(web._build_args('slack', FormData([('email', 'a@x.test')])))


if __name__ == '__main__':
    unittest.main()
