import datetime
import unittest
from types import SimpleNamespace
from unittest import mock

from backend.integrations import github_api
from backend.integrations.github_api import GitHubApi


def _provision(age_days: int):
    created = datetime.datetime.now(tz=datetime.timezone.utc) - datetime.timedelta(days=age_days)
    return SimpleNamespace(account_id=1, created_at=created,
                           data={'username': 'jdoe', 'team': 'ent:t', 'email': 'j@x.test'})


class InvitationExpiryTest(unittest.TestCase):
    def _check(self, provision, pending_logins=(), members=()):
        api = object.__new__(GitHubApi)
        api.invitation_expiry_days = 7
        api.get_pending_invitations_usernames = lambda: list(pending_logins)
        api.enterprise_member_logins = lambda logins: set(members)
        api.add_users_to_ent_team = mock.Mock()
        api._email_assigned = mock.Mock()
        with mock.patch.object(github_api, 'get_pending_provisions', return_value=[provision]), \
                mock.patch.object(github_api, 'get_account', return_value=SimpleNamespace(id=1)), \
                mock.patch.object(github_api, 'set_provision_status') as set_status, \
                mock.patch.object(github_api, 'notify'):
            results = api.check_github_invitations()
        return results, set_status, api

    def test_old_invitation_nobody_accepted_expires(self):
        results, set_status, _ = self._check(_provision(age_days=8))
        self.assertEqual(results['expired'], ['jdoe'])
        self.assertEqual(set_status.call_args.args[:3], (1, 'github', 'expired'))

    def test_young_invitation_not_yet_visible_is_left_alone(self):
        results, set_status, _ = self._check(_provision(age_days=2))
        self.assertEqual(results['expired'], [])
        set_status.assert_not_called()

    def test_invitation_still_pending_on_github_never_expires(self):
        results, set_status, _ = self._check(_provision(age_days=30), pending_logins=['JDoe'])
        self.assertEqual(results['expired'], [])
        set_status.assert_not_called()

    def test_accepted_member_is_assigned_even_when_old(self):
        results, set_status, api = self._check(_provision(age_days=30), members=['jdoe'])
        self.assertEqual(results['accepted_and_assigned'], ['jdoe'])
        api.add_users_to_ent_team.assert_called_once_with('ent:t', ['jdoe'])
        self.assertEqual(set_status.call_args.args[:3], (1, 'github', 'active'))


if __name__ == '__main__':
    unittest.main()
