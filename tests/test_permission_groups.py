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
