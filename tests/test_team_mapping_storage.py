import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.teams import team_mapping, team_mapping_admin
from backend.database import Base
from backend.models import team_mapping as models


class MappingStorageTest(unittest.TestCase):
    """The edit functions against an in-memory SQLite database (the tables are plain, portable SQL)."""

    def setUp(self):
        engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        tables = [Base.metadata.tables[name] for name in (
            'team_mappings', 'team_mapping_targets', 'team_mappings_history', 'team_mappings_history_targets')]
        Base.metadata.create_all(engine, tables=tables)
        patcher = mock.patch.object(team_mapping_admin, 'get_engine', return_value=engine)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(team_mapping.invalidate_cache)
        self.engine = engine

    def test_save_update_and_history_keep_the_order_of_the_teams(self):
        self.assertEqual('create', team_mapping_admin.save_entry('crowd', 'Payments', ['b', 'a'], 'me'))
        self.assertIsNone(team_mapping_admin.save_entry('crowd', 'payments', ['b', 'a'], 'me'))
        self.assertEqual('update', team_mapping_admin.save_entry('crowd', 'payments', ['a', 'c'], 'me'))
        self.assertEqual([['a', 'c']], [e['teams'] for e in team_mapping_admin.list_entries()])
        created, updated = reversed(team_mapping_admin.list_history())
        self.assertEqual((None, {'teams': ['b', 'a']}), (created['before'], created['after']))
        self.assertEqual(({'teams': ['b', 'a']}, {'teams': ['a', 'c']}), (updated['before'], updated['after']))

    def test_delete_removes_the_targets_and_keeps_the_history(self):
        team_mapping_admin.save_entry('crowd', 'payments', ['a'], 'me')
        team_mapping_admin.delete_entry('crowd', 'payments', 'me')
        self.assertEqual([], team_mapping_admin.list_entries())
        newest = team_mapping_admin.list_history()[0]
        self.assertEqual(('delete', {'teams': ['a']}, None), (newest['action'], newest['before'], newest['after']))
        with self.engine.connect() as connection:
            self.assertEqual([], connection.execute(models.TeamMappingTarget.__table__.select()).all())
