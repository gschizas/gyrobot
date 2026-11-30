import importlib.util
import pathlib
import unittest
from types import SimpleNamespace

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / 'scripts' / 'convert_permission_slack_ids.py'
spec = importlib.util.spec_from_file_location('convert_permission_slack_ids', SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


class FakeSlack:
    USERS = {'U1AAAAAA': SimpleNamespace(name='Ann Doe', email='ann@x.test', deleted=False),
             'U2BBBBBB': SimpleNamespace(name='Bob Roe', email='bob@x.test', deleted=True),
             'U3CCCCCC': SimpleNamespace(name='Cy Poe', email='', deleted=False),
             'U4DDDDDD': SimpleNamespace(name='Di Moe', email='di@x.test', deleted=False)}

    def get_user(self, member_id):
        return self.USERS.get(member_id)


class FakeLdap:
    PEOPLE = {'ann@x.test': ['adoe'], 'di@x.test': ['dmoe', 'dmoe2']}

    def find_people(self, email):
        return [SimpleNamespace(username=u) for u in self.PEOPLE.get(email, [])]


class ConvertEntriesTest(unittest.TestCase):
    def convert(self, entries):
        return script.convert_entries(entries, script.Resolver(FakeSlack(), FakeLdap(), {'U9ZZZZZZ': 'Old Name'}))

    def test_slack_ids_become_logins_and_others_are_untouched(self):
        entries, _ = self.convert(['*', '@devs', 'U1AAAAAA', 'api-client', 'adoe'])
        self.assertEqual(entries, ['*', '@devs', 'adoe', 'api-client'])

    def test_unresolvable_ids_are_kept_with_the_reason(self):
        entries, found = self.convert(['U2BBBBBB', 'U3CCCCCC', 'U4DDDDDD', 'U9ZZZZZZ'])
        self.assertEqual(entries, ['U2BBBBBB', 'U3CCCCCC', 'U4DDDDDD', 'U9ZZZZZZ'])
        self.assertIn('Bob Roe', found['U2BBBBBB'].info)
        self.assertIn('deactivated', found['U2BBBBBB'].info)
        self.assertIn('no email', found['U3CCCCCC'].info)
        self.assertIn('2 matches', found['U4DDDDDD'].info)
        self.assertIn("recorded as 'Old Name'", found['U9ZZZZZZ'].info)

    def test_second_run_changes_nothing(self):
        once, _ = self.convert(['U1AAAAAA', 'U2BBBBBB'])
        twice, found = self.convert(once)
        self.assertEqual(once, twice)
        self.assertEqual(list(found), ['U2BBBBBB'])


if __name__ == '__main__':
    unittest.main()
