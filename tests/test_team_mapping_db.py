import unittest
from unittest import mock

from backend import team_mapping, team_mapping_admin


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
