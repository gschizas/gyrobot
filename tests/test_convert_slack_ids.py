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
    OWNERS = {'U1AAAAAA': [('ann@x.test', 'active')],
              'U2BBBBBB': [('bob@x.test', 'removed')],
              'U4DDDDDD': [('di@x.test', 'active')],
              'U5EEEEEE': [('ann@x.test', 'active'), ('di@x.test', 'active')],
              'U6FFFFFF': [('zed@x.test', 'active')]}

    def convert(self, entries):
        return script.convert_entries(
            entries, script.Resolver(FakeSlack(), FakeLdap(), {'U9ZZZZZZ': 'Old Name'}, self.OWNERS))

    def test_slack_ids_become_logins_and_others_are_untouched(self):
        entries, _ = self.convert(['*', '@devs', 'U1AAAAAA', 'api-client', 'adoe'])
        self.assertEqual(entries, ['*', '@devs', 'adoe', 'api-client'])

    def test_unresolvable_ids_are_kept_with_the_reason(self):
        ids = ['U2BBBBBB', 'U3CCCCCC', 'U4DDDDDD', 'U5EEEEEE', 'U6FFFFFF', 'U9ZZZZZZ']
        entries, found = self.convert(ids)
        self.assertEqual(entries, [i for i in ids if i != 'U2BBBBBB'])
        self.assertTrue(found['U2BBBBBB'].remove)
        self.assertIn('deactivated in Slack', found['U2BBBBBB'].info)
        self.assertIn('deactivated', found['U2BBBBBB'].info)
        self.assertIn('Bob Roe', found['U2BBBBBB'].info)
        self.assertIn('no Slack provision', found['U3CCCCCC'].info)
        self.assertIn('2 matches', found['U4DDDDDD'].info)
        self.assertIn('several accounts', found['U5EEEEEE'].info)
        self.assertIn('no match in LDAP', found['U6FFFFFF'].info)
        self.assertIn("recorded as 'Old Name'", found['U9ZZZZZZ'].info)

    def test_ids_of_inactive_provisions_are_removed(self):
        owners = {'U1AAAAAA': [('ann@x.test', 'removed')]}
        entries, found = script.convert_entries(
            ['U1AAAAAA', 'x'], script.Resolver(FakeSlack(), FakeLdap(), {}, owners))
        self.assertEqual(entries, ['x'])
        self.assertIn('inactive', found['U1AAAAAA'].info)

    def test_slack_email_is_not_used(self):
        # Slack knows ann@x.test for this id, but no provision lists it
        entries, _ = script.convert_entries(
            ['U1AAAAAA'], script.Resolver(FakeSlack(), FakeLdap(), {}, {}))
        self.assertEqual(entries, ['U1AAAAAA'])

    def test_second_run_changes_nothing(self):
        once, _ = self.convert(['U1AAAAAA', 'U2BBBBBB', 'U3CCCCCC'])
        self.assertEqual(once, ['adoe', 'U3CCCCCC'])
        twice, found = self.convert(once)
        self.assertEqual(once, twice)
        self.assertEqual(list(found), ['U3CCCCCC'])


if __name__ == '__main__':
    unittest.main()
