"""Whether a request counts as the caller's own (``approvals cancel``)."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:1/x?connect_timeout=2')

from commands import approvals


def caller(user_id):
    return SimpleNamespace(chat=SimpleNamespace(user_id=user_id))


ALIASES = {'U1234567': frozenset({'alice@x.test', 'alice'})}


class OwnRequestTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(approvals, 'slack_aliases', lambda uid: ALIASES.get(uid, frozenset()))
        patch.start()
        self.addCleanup(patch.stop)

    def test_same_slack_member(self):
        self.assertTrue(approvals.is_own_request(caller('U1234567'), {'requested_by_user_id': 'U1234567'}))

    def test_web_login_of_the_same_person(self):
        self.assertTrue(approvals.is_own_request(caller('U1234567'), {'requested_by_user_id': 'Alice'}))

    def test_requester_email_in_meta(self):
        row = {'requested_by_user_id': 'someone', 'meta': {'requester_email': 'alice@x.test'}}
        self.assertTrue(approvals.is_own_request(caller('U1234567'), row))

    def test_someone_else(self):
        self.assertFalse(approvals.is_own_request(caller('U1234567'), {'requested_by_user_id': 'bob'}))
        self.assertFalse(approvals.is_own_request(caller('U7654321'), {'requested_by_user_id': 'U1234567'}))


if __name__ == '__main__':
    unittest.main()
