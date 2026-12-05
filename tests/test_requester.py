import unittest
from unittest import mock

from backend.accounts import requester


def ctx(user_id, channel_name=None, profile_email=None):
    chat = mock.Mock(user_id=user_id, channel_name=channel_name)
    chat.get_user_info.return_value = {'profile': {'email': profile_email}} if profile_email else {}
    return mock.Mock(chat=chat)


class RequesterEmailTest(unittest.TestCase):
    def test_slack_member_uses_the_account_of_the_slack_provision(self):
        with mock.patch.object(requester, 'slack_aliases', return_value=frozenset({'jdoe', 'jdoe@x.test'})):
            self.assertEqual('jdoe@x.test', requester.requester_email(ctx('U1234567', profile_email='other@x.test')))

    def test_slack_member_without_account_uses_the_profile(self):
        with mock.patch.object(requester, 'slack_aliases', return_value=frozenset()):
            self.assertEqual('p@x.test', requester.requester_email(ctx('U1234567', profile_email='P@x.test')))

    def test_web_user_uses_the_directory(self):
        with mock.patch.object(requester, 'slack_aliases', return_value=frozenset()), \
                mock.patch.object(requester, '_directory_email', return_value='w@x.test') as lookup:
            self.assertEqual('w@x.test', requester.requester_email(ctx('wuser', '$webui')))
        lookup.assert_called_once_with('wuser')

    def test_failures_and_api_clients_give_none(self):
        with mock.patch.object(requester, 'slack_aliases', return_value=frozenset()):
            self.assertIsNone(requester.requester_email(ctx('client-id', '$api')))
            broken = ctx('U1234567')
            broken.chat.get_user_info.side_effect = OSError('down')
            self.assertIsNone(requester.requester_email(broken))
