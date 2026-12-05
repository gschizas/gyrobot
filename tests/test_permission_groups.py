import unittest
from unittest import mock

from backend import permissions
from backend.configuration import user_allowed


class GroupMembershipTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(permissions, '_groups_cache', {'devs': {'u1', 'jdoe'}, 'ops': set()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_member_is_allowed_case_insensitively(self):
        self.assertTrue(user_allowed('t', 'JDoe', ['@devs']))

    def test_non_member_and_empty_group_are_denied(self):
        self.assertFalse(user_allowed('t', 'u1', ['@ops']))
        self.assertFalse(user_allowed('t', 'u2', ['@devs']))

    def test_unknown_group_is_denied(self):
        self.assertFalse(user_allowed('t', 'u1', ['@nope']))

    def test_plain_ids_and_wildcard_still_work(self):
        self.assertTrue(user_allowed('t', 'u9', ['u9']))
        self.assertTrue(user_allowed('t', 'u9', ['*']))
        self.assertFalse(user_allowed('t', 'u9', ['u1']))


if __name__ == '__main__':
    unittest.main()


class WildcardRuleTests(unittest.TestCase):
    RULES = {('commands.onboarding.*', '', 'default'): {'users': ['wild']},
             ('commands.onboarding.github:*', '', 'default'): {'users': ['github']},
             ('commands.onboarding.roles:onboard_role', '', 'default'): {'users': ['exact']},
             ('commands.onboarding.*', '', 'requester'): {'users': ['req']}}

    def setUp(self):
        patcher = mock.patch.object(permissions, '_cache', self.RULES)
        patcher.start()
        self.addCleanup(patcher.stop)

    def users(self, name, access='default'):
        rule = permissions.get_rule(name, '', access)
        return rule and rule['users']

    def test_exact_name_beats_a_wildcard(self):
        self.assertEqual(self.users('commands.onboarding.roles:onboard_role'), ['exact'])

    def test_longest_wildcard_wins(self):
        self.assertEqual(self.users('commands.onboarding.github:onboard_github'), ['github'])
        self.assertEqual(self.users('commands.onboarding.crowd:onboard_crowd'), ['wild'])

    def test_access_must_match_and_unrelated_names_are_denied(self):
        self.assertEqual(self.users('commands.onboarding.crowd:x', 'requester'), ['req'])
        self.assertIsNone(self.users('commands.onboarding.crowd:x', 'approver'))
        self.assertIsNone(self.users('commands.reddit.nuke:nuke'))


class ImpliedChannelTests(unittest.TestCase):
    def test_web_and_api_channels_need_no_listing(self):
        self.assertTrue(permissions.channel_allowed([], '$webui'))
        self.assertTrue(permissions.channel_allowed(['#ops'], '$api'))

    def test_chat_channels_still_need_listing(self):
        self.assertFalse(permissions.channel_allowed([], '#ops'))
        self.assertTrue(permissions.channel_allowed(['#ops'], '#ops'))
        self.assertTrue(permissions.channel_allowed(['*'], '#random'))


class SlackAccountAliasTests(unittest.TestCase):
    def setUp(self):
        from backend.accounts import identities
        patcher = mock.patch.object(identities, '_cache', {'U75GJ52G1': frozenset({'jdoe@example.test', 'jdoe'})})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(identities, '_loaded_at', __import__('time').monotonic() + 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(permissions, '_groups_cache', {'devs': {'jdoe'}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_slack_member_matches_the_account_login_or_email(self):
        self.assertTrue(user_allowed('t', 'U75GJ52G1', ['jdoe']))
        self.assertTrue(user_allowed('t', 'U75GJ52G1', ['jdoe@example.test']))

    def test_slack_member_matches_a_group_of_the_account(self):
        self.assertTrue(user_allowed('t', 'U75GJ52G1', ['@devs']))

    def test_unlinked_members_and_plain_logins_are_not_translated(self):
        self.assertFalse(user_allowed('t', 'U00000000', ['jdoe']))
        self.assertFalse(user_allowed('t', 'other', ['jdoe']))
