import os
import unittest
from datetime import datetime
from unittest import mock

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')

from fastapi.testclient import TestClient

import webapp.auth
from webapp import main
from webapp.routers import teams

TREE = {'label': 'root', 'value': None, 'children': [
    {'label': 'payments', 'value': 'payments', 'children': [
        {'label': 'payments-backend', 'value': 'payments-backend', 'children': []}]},
    {'label': 'platform', 'value': 'platform', 'children': []}]}
ENTRIES = [{'id': 1, 'resource': 'crowd', 'canonical_team': 'payments', 'teams': ['dev-payments'],
            'updated_at': datetime(2026, 12, 4, 22, 0)}]


class TeamsPageTest(unittest.TestCase):
    def setUp(self):
        main.app.dependency_overrides[webapp.auth.current_user] = lambda: 'bob'
        self.addCleanup(main.app.dependency_overrides.clear)
        self.client = TestClient(main.app, base_url='http://localhost')
        patches = [mock.patch.object(teams, '_github_team_tree', return_value=(TREE, None)),
                   mock.patch.object(teams.team_mapping_admin, 'list_entries', return_value=ENTRIES)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def get(self, can_edit):
        with mock.patch.object(teams, 'can_user', return_value=can_edit), \
                mock.patch('webapp.capabilities.can_user', return_value=can_edit):
            return self.client.get('/onboarding/teams')

    def test_everyone_sees_the_overview_and_the_inherited_value(self):
        response = self.get(False)
        self.assertEqual(200, response.status_code)
        self.assertIn('payments-backend', response.text)
        self.assertIn('Inherited from payments', response.text)
        self.assertIn('unmapped', response.text)
        self.assertNotIn('Add a mapping', response.text)

    def test_editors_get_the_edit_links(self):
        self.assertIn('Add a mapping', self.get(True).text)

    def test_form_offers_the_resources_as_radio_buttons(self):
        with mock.patch.object(teams, 'can_user', return_value=True), \
                mock.patch('webapp.capabilities.can_user', return_value=True):
            page = self.client.get('/onboarding/teams/edit?resource=crowd&team=payments').text
        self.assertIn('type="radio" name="resource" value="crowd" checked', page)
        self.assertIn('value="jetbrains"', page)
        self.assertNotIn('value="github"', page)

    def test_options_list_the_existing_teams_of_the_resource(self):
        crowd = mock.Mock()
        crowd.get_groups.return_value = {'dev-a': 'Team A'}
        with mock.patch.object(teams, 'can_user', return_value=True), \
                mock.patch('webapp.capabilities.can_user', return_value=True), \
                mock.patch.object(teams, 'CrowdApi', return_value=crowd):
            response = self.client.get('/onboarding/teams/options/crowd')
        self.assertEqual({'options': [{'value': 'dev-a', 'label': 'Team A'}]}, response.json())

    def test_options_report_an_unreachable_source(self):
        with mock.patch.object(teams, 'can_user', return_value=True), \
                mock.patch('webapp.capabilities.can_user', return_value=True), \
                mock.patch.object(teams, 'CrowdApi', side_effect=RuntimeError('down')):
            response = self.client.get('/onboarding/teams/options/crowd')
        self.assertEqual(502, response.status_code)

    def test_crowd_tree_is_not_embedded_in_the_script(self):
        tree = {'label': 'Crowd', 'value': None, 'children': [{'label': 'dev-a', 'value': 'dev-a', 'children': []}]}
        with mock.patch.object(teams, 'can_user', return_value=True), \
                mock.patch('webapp.capabilities.can_user', return_value=True), \
                mock.patch.object(teams, '_crowd_group_tree', return_value=(tree, None)):
            page = self.client.get('/onboarding/teams/edit?resource=crowd').text
        self.assertIn('id="crowd-tree-data" data-tree=', page)
        self.assertNotIn('tree: {', page)

    def test_one_mapping_can_be_saved_for_several_canonical_teams(self):
        with mock.patch.object(teams, 'can_user', return_value=True), \
                mock.patch('webapp.capabilities.can_user', return_value=True), \
                mock.patch.object(teams.team_mapping_admin, 'save_entry', return_value='create') as save:
            response = self.client.post('/onboarding/teams/edit', follow_redirects=False,
                                        data={'resource': 'crowd', 'team': 'a, b\nc', 'teams': 'x,y'})
        self.assertEqual(303, response.status_code)
        self.assertEqual([('crowd', 'a', ['x', 'y']), ('crowd', 'b', ['x', 'y']), ('crowd', 'c', ['x', 'y'])],
                         [c.args[:3] for c in save.call_args_list])

    def test_editing_is_denied_without_the_rule(self):
        with mock.patch.object(teams, 'can_user', return_value=False):
            response = self.client.post('/onboarding/teams/edit',
                                       data={'resource': 'crowd', 'team': 'x', 'teams': 'a'})
        self.assertEqual(403, response.status_code)


if __name__ == '__main__':
    unittest.main()
