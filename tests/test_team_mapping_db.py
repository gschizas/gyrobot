import unittest
from unittest import mock

from backend.teams import team_mapping, team_mapping_admin


class DatabaseMappingTest(unittest.TestCase):
    def setUp(self):
        team_mapping.invalidate_cache()
        self.addCleanup(team_mapping.invalidate_cache)

    def test_database_wins_over_the_file(self):
        with mock.patch.object(team_mapping, 'load_database', return_value={'crowd': {'payments': ['a', 'b']}}), \
                mock.patch.object(team_mapping, '_load_file', return_value={'crowd': {'payments': 'file'}}):
            self.assertEqual(['a', 'b'], team_mapping.resolve_teams('crowd', 'payments-backend'))

    def test_file_is_used_while_the_table_is_empty(self):
        with mock.patch.object(team_mapping, 'load_database', return_value=None), \
                mock.patch.object(team_mapping, '_load_file', return_value={'crowd': {'payments': 'file'}}):
            self.assertEqual(['file'], team_mapping.resolve_teams('crowd', 'payments-backend'))

    def test_lookups_are_cached_until_invalidated(self):
        with mock.patch.object(team_mapping, 'load_database', return_value={'crowd': {'x': 'a'}}) as load:
            team_mapping.resolve_teams('crowd', 'x')
            team_mapping.resolve_teams('crowd', 'x')
            self.assertEqual(1, load.call_count)
            team_mapping.invalidate_cache()
            team_mapping.resolve_teams('crowd', 'x')
            self.assertEqual(2, load.call_count)


class OverviewTest(unittest.TestCase):
    ENTRIES = [{'resource': 'crowd', 'canonical_team': 'payments', 'teams': ['dev-payments']},
               {'resource': 'crowd', 'canonical_team': 'old-team', 'teams': ['x']},
               {'resource': 'jetbrains', 'canonical_team': 'payments-backend', 'teams': ['pb']}]
    TEAMS = [{'value': 'payments', 'depth': 1}, {'value': 'payments-backend', 'depth': 2},
             {'value': 'platform', 'depth': 1}]

    def test_flatten_keeps_virtual_parents_and_drops_the_synthetic_root(self):
        tree = {'label': 'GitHub', 'value': None, 'children': [
            {'label': 'a', 'value': None, 'children': [{'label': 'a-b', 'value': 'a-b', 'children': []}]},
            {'label': 'c', 'value': 'c', 'children': []}]}
        self.assertEqual([('a', 0, True), ('a-b', 1, False), ('c', 0, False)],
                         [(r['value'], r['depth'], r['virtual']) for r in team_mapping_admin.flatten_tree(tree)])
        single = {'label': 'a', 'value': 'a', 'children': []}
        self.assertEqual([('a', 0, False)],
                         [(r['value'], r['depth'], r['virtual']) for r in team_mapping_admin.flatten_tree(single)])

    def test_direct_inherited_and_unmapped(self):
        overview = team_mapping_admin.build_overview(self.TEAMS, self.ENTRIES)
        self.assertEqual(['crowd', 'jetbrains'], overview['resources'])
        rows = {r['team']: r['cells'] for r in overview['rows']}
        self.assertEqual('direct', rows['payments']['crowd']['source'])
        self.assertEqual('none', rows['payments']['jetbrains']['source'])
        self.assertEqual(('inherited', 'payments', ['dev-payments']),
                         tuple(rows['payments-backend']['crowd'][k] for k in ('source', 'from_team', 'teams')))
        self.assertEqual('direct', rows['payments-backend']['jetbrains']['source'])
        self.assertEqual('none', rows['platform']['crowd']['source'])

    def test_entries_for_unknown_teams_are_stale(self):
        overview = team_mapping_admin.build_overview(self.TEAMS, self.ENTRIES)
        self.assertEqual(['old-team'], [e['canonical_team'] for e in overview['stale']])

    def test_without_the_team_list_only_mapped_teams_are_shown(self):
        overview = team_mapping_admin.build_overview([], self.ENTRIES)
        self.assertEqual(['old-team', 'payments', 'payments-backend'], [r['team'] for r in overview['rows']])
        self.assertEqual([], overview['stale'])


class CleanTest(unittest.TestCase):
    def test_normalizes_and_deduplicates(self):
        self.assertEqual(('crowd', 'payments', ['a', 'b']),
                         team_mapping_admin._clean(' Crowd ', 'ENT:Payments', [' a', 'b', 'a', '']))

    def test_rejects_bad_input(self):
        for args in (('', 'x', ['a']), ('crowd', 'a b', ['a']), ('crowd', 'x', [' ']), ('cr owd', 'x', ['a'])):
            with self.assertRaises(team_mapping_admin.MappingError):
                team_mapping_admin._clean(*args)


if __name__ == '__main__':
    unittest.main()
