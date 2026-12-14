"""Roles pages and commands: team filter, only changed rows submitted, prefix rules."""
import os
import unittest
from unittest import mock

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from fastapi.testclient import TestClient

from backend.approval_batch import QueuedRequest, active_queue_batch
from backend.models.accounts import RoleRow
from backend.teams.team_mapping import is_under
from webapp import main, streaming
from webapp.routers import web


def role(key, name, prefix=None, active=True, admin=False):
    return RoleRow(key=key, display_name=name, is_team_admin=admin, active=active, team_prefix=prefix)


ROLES = [role('dev', 'Developer'), role('ios', 'iOS developer', prefix='mobile'),
         role('old', 'Old role', active=False)]
MEMBERS = [{'account_id': 'a1', 'name': 'Alice', 'email': 'alice@x.test', 'team': 'mobile-ios', 'role_key': 'dev'},
           {'account_id': 'a2', 'name': 'Bob', 'email': 'bob@x.test', 'team': 'web', 'role_key': None}]


class IsUnderTest(unittest.TestCase):
    def test_hierarchy(self):
        self.assertTrue(is_under('mobile', 'mobile'))
        self.assertTrue(is_under('mobile-ios', 'mobile'))
        self.assertFalse(is_under('mobilex', 'mobile'))
        self.assertTrue(is_under('anything', ''))
        self.assertTrue(is_under('anything', None))


class RolesPagesTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})
        patches = [mock.patch.object(web, 'list_roles', return_value=ROLES),
                   mock.patch.object(web, '_github_team_tree', return_value=(None, 'no tree')),
                   mock.patch.object(web, 'list_team_members', return_value=MEMBERS)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_anonymous_is_denied(self):
        anonymous = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        for path in ('/onboarding/roles', '/onboarding/roles/definitions'):
            self.assertIn(anonymous.get(path).status_code, (302, 303, 401))
            self.assertIn(anonymous.post(path).status_code, (302, 303, 401))

    def test_members_page_offers_only_roles_valid_for_the_team(self):
        text = self.client.get('/onboarding/roles', params={'team': 'mobile'}).text
        self.assertIn('alice@x.test', text)
        self.assertIn('iOS developer', text)
        self.assertIn('no tree', text)

    def test_only_changed_rows_are_submitted(self):
        result = web.CommandRunResult(True, 0, '', [])
        with mock.patch.object(web, 'run_bot_command', return_value=result) as run:
            self.client.post('/onboarding/roles', data={
                'email': ['alice@x.test', 'bob@x.test'], 'team': ['mobile-ios', 'web'],
                'old': ['dev', ''], 'role': ['dev', 'dev']})
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], ['onboard', 'role', 'bob@x.test', 'web', 'dev'])

    def test_clearing_a_role_sends_none(self):
        result = web.CommandRunResult(True, 0, '', [])
        with mock.patch.object(web, 'run_bot_command', return_value=result) as run:
            self.client.post('/onboarding/roles', data={
                'email': ['alice@x.test'], 'team': ['mobile-ios'], 'old': ['dev'], 'role': ['']})
        self.assertEqual(run.call_args.args[0][-1], 'none')

    def test_role_changes_are_queued_as_one_batch(self):
        def queue(*args, **kwargs):
            active_queue_batch().requests.append(QueuedRequest(1, 's', {}, None, 'n', 'bot', False))
            return web.CommandRunResult(True, 0, '', [])
        with mock.patch.object(web, 'run_bot_command', side_effect=queue), \
                mock.patch.object(streaming, 'flush_queue_batch') as flush:
            self.client.post('/onboarding/roles', data={
                'email': ['alice@x.test', 'bob@x.test'], 'team': ['mobile-ios', 'web'],
                'old': ['', ''], 'role': ['dev', 'dev']})
        flush.assert_called_once()

    def test_definitions_page_filters_by_team(self):
        text = self.client.get('/onboarding/roles/definitions', params={'team': 'web'}).text
        self.assertIn('Developer', text)
        self.assertNotIn('iOS developer', text)

    def test_definitions_submit_only_changed_and_new(self):
        result = web.CommandRunResult(True, 0, '', [])
        data = {'row': ['0', '1', '2', '3'],
                'key_0': 'dev', 'name_0': 'Developer', 'active_0': 'on', 'prefix_0': '',
                'key_1': 'ios', 'name_1': 'iOS dev', 'active_1': 'on', 'prefix_1': 'mobile',
                'key_2': 'old', 'name_2': 'Old role', 'prefix_2': '',
                'key_3': 'new_role', 'name_3': 'New role', 'admin_3': 'on', 'active_3': 'on', 'prefix_3': 'web'}
        with mock.patch.object(web, 'run_bot_command', return_value=result) as run:
            self.client.post('/onboarding/roles/definitions', data=data)
        calls = [c.args[0] for c in run.call_args_list]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:4], ['onboard', 'role-save', 'ios', 'iOS dev'])
        self.assertEqual(calls[1], ['onboard', 'role-save', 'new_role', 'New role', '--team-admin', '--active',
                                    '--prefix', 'web'])


if __name__ == '__main__':
    unittest.main()
