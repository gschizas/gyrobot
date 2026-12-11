"""Permission rules page: rules missing from the database and the user/channel pickers."""
import os
import unittest
from unittest import mock

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from fastapi.testclient import TestClient

from backend import permissions
from backend.permissions import admin
from backend.people.ldap_directory import Person
from webapp import main
from webapp.routers import permissions as page


class ViewAsTest(unittest.TestCase):
    def test_rule_match_says_why(self):
        from webapp.capabilities import rule_match
        rule = {'users': ['alice'], 'channels': ['*'], 'extra': {}}
        self.assertEqual(rule_match(rule, 'alice'), 'alice')
        self.assertEqual(rule_match(rule, 'bob'), 'not listed')
        self.assertEqual(rule_match(None, 'alice'), 'no rule')

    def test_effective_user_prefers_view_as(self):
        from types import SimpleNamespace
        from webapp.capabilities import effective_user
        self.assertEqual(effective_user(SimpleNamespace(session={'user': 'a', 'view_as': 'b'})), 'b')
        self.assertEqual(effective_user(SimpleNamespace(session={'user': 'a'})), 'a')

    def test_team_admin_can_use_team_scoped_commands_not_listed_in_the_rule(self):
        from unittest import mock
        from backend import approval
        from webapp import capabilities
        name = 'commands.onboarding.github:onboard_github'
        rule = {'users': ['alice'], 'channels': ['*'], 'extra': {}}
        with mock.patch.object(approval, 'TEAM_SCOPED', {(name, approval.ACCESS_REQUEST)}), \
                mock.patch.object(capabilities.permissions, 'KNOWN_RULES', {(name, approval.ACCESS_REQUEST)}), \
                mock.patch.object(capabilities.permissions, 'get_rule', return_value=rule), \
                mock.patch('backend.team_admin.admin_teams', return_value=['org-a']):
            self.assertTrue(capabilities._team_admin_can('mag', name))
            self.assertFalse(capabilities._team_admin_can('mag', 'commands.other:cmd'))
        with mock.patch.object(approval, 'TEAM_SCOPED', {(name, approval.ACCESS_REQUEST)}), \
                mock.patch.object(capabilities.permissions, 'KNOWN_RULES', {(name, approval.ACCESS_REQUEST)}), \
                mock.patch.object(capabilities.permissions, 'get_rule', return_value=rule), \
                mock.patch('backend.team_admin.admin_teams', return_value=[]):
            self.assertFalse(capabilities._team_admin_can('mag', name))


class MissingRulesTest(unittest.TestCase):
    def test_only_pairs_without_any_rule_are_missing(self):
        rules = [{'function_name': 'a:one', 'access': 'run'}, {'function_name': 'a:two', 'access': 'run'}]
        known = {('a:one', 'run'), ('a:two', 'approve'), ('b:three', 'run')}
        self.assertEqual(admin.missing_rules(rules, known),
                         [{'function_name': 'a:two', 'access': 'approve'},
                          {'function_name': 'b:three', 'access': 'run'}])

    def test_decorators_register_their_functions(self):
        import commands.onboarding.roles  # noqa: F401  (importing registers the gated commands)
        self.assertIn(('commands.onboarding.roles:onboard_role', 'run'), permissions.KNOWN_RULES)


class PickersTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})
        patch = mock.patch.object(page, 'can_user', return_value=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_list_shows_missing_rules_with_an_add_link(self):
        with mock.patch.object(admin, 'list_rules', return_value=[]), \
                mock.patch.object(page, '_known_rules', return_value={('x.y:z', 'default')}):
            text = self.client.get('/admin/permissions').text
        self.assertIn('x.y:z', text)
        self.assertIn('function_name=x.y%3Az', text)

    def test_channels_include_the_pseudo_channels_and_slack(self):
        with mock.patch.object(page, 'SlackDirectory') as directory:
            directory.return_value.list_channels.return_value = ['#general', '🔒ops']
            options = self.client.get('/admin/permissions/options/channels').json()['options']
        self.assertEqual([o['value'] for o in options], ['$webui', '$api', '#general', '🔒ops'])

    def test_channels_fall_back_to_the_pseudo_channels_without_slack(self):
        with mock.patch.object(page, 'SlackDirectory', side_effect=RuntimeError('no token')):
            data = self.client.get('/admin/permissions/options/channels').json()
        self.assertEqual([o['value'] for o in data['options']], ['$webui', '$api'])
        self.assertIn('no token', data['warning'])

    def test_api_clients(self):
        clients = {'power-bi': {'secret': 's', 'description': 'Reports'}, 'ci': {'secret': 's'}}
        with mock.patch.object(page.config, 'load_oauth2_clients', return_value=clients):
            options = self.client.get('/admin/permissions/options/api-clients').json()['options']
        self.assertEqual(options, [{'value': 'ci', 'label': ''}, {'value': 'power-bi', 'label': 'Reports'}])

    def test_ldap_needs_two_letters_and_returns_logins(self):
        person = Person(cn='Alice Smith', login='ASmith', mail='alice@x.test', first_name='Alice', last_name='Smith')
        with mock.patch.object(page, 'LdapDirectory') as directory:
            directory.return_value.search_people.return_value = [person]
            self.assertEqual(self.client.get('/admin/permissions/options/ldap-users', params={'q': 'a'}).json(),
                             {'options': []})
            options = self.client.get('/admin/permissions/options/ldap-users', params={'q': 'as'}).json()['options']
        self.assertEqual(options[0]['value'], 'asmith')

    def test_slack_failure_is_reported(self):
        with mock.patch('webapp.routers.web._load_slack_members', side_effect=RuntimeError('boom')):
            response = self.client.get('/admin/permissions/options/slack-users')
        self.assertEqual(response.status_code, 502)

    def test_unknown_kind(self):
        self.assertEqual(self.client.get('/admin/permissions/options/nope').status_code, 404)


if __name__ == '__main__':
    unittest.main()


class ViewAsPageTest(PickersTest):
    REPORT = {'groups': ['devs'], 'rules': [{'function': 'a:b', 'access': 'run', 'allowed': True, 'why': '*'}],
              'email': 'x@y', 'account': None, 'admin_teams': ['org-a'], 'peer_teams': ['org-c'], 'person_teams': []}

    def test_report_page(self):
        with mock.patch.object(page, '_user_report', return_value=self.REPORT):
            response = self.client.get('/admin/permissions/as?who=Alice')
        self.assertEqual(response.status_code, 200)
        self.assertIn('org-c', response.text)
        self.assertIn('View the web UI as alice', response.text)

    def test_start_and_stop_set_the_banner(self):
        self.assertEqual(self.client.post('/admin/permissions/as/start', data={'who': 'Alice'}).status_code, 303)
        self.assertIn('Viewing as <strong>alice</strong>', self.client.get('/onboarding').text)
        self.client.post('/admin/permissions/as/stop')
        self.assertNotIn('Viewing as', self.client.get('/onboarding').text)


class GroupsPageTest(PickersTest):
    def test_page_lists_groups(self):
        with mock.patch.object(admin, 'list_groups', return_value=[{'id': 1, 'name': 'devs', 'members': ['u1']}]):
            text = self.client.get('/admin/permissions/groups').text
        self.assertIn('@devs', text)
        self.assertIn('u1', text)

    def test_save_normalises_name_and_members(self):
        with mock.patch.object(admin, 'save_group') as save:
            response = self.client.post('/admin/permissions/groups', data={'name': '@devs', 'members': 'U1\n\nJDoe\nU1'})
        self.assertEqual(response.status_code, 303)
        save.assert_called_once_with('devs', ['u1', 'jdoe'])

    def test_invalid_name_is_rejected(self):
        with mock.patch.object(admin, 'save_group') as save:
            self.client.post('/admin/permissions/groups', data={'name': 'bad name', 'members': 'u1'})
        save.assert_not_called()


class RequiredPermissionTest(unittest.TestCase):
    def test_names_the_rule_a_link_needs(self):
        import commands.onboarding.roles  # noqa: F401
        from webapp.capabilities import required_permission
        self.assertEqual(required_permission('onboard_role'),
                         "Requires the permission rule commands.onboarding.roles:onboard_role (access run)")

    def test_unknown_keys_get_a_generic_text(self):
        from webapp.capabilities import required_permission
        self.assertEqual(required_permission('nope'), "You don't have permission for this")
