"""Team admins may request commands for their own teams."""
import logging
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:1/x?connect_timeout=2')

from backend import approval, team_admin


def make_ctx():
    sent = []
    chat = SimpleNamespace(user_id='U1', team_name='t', channel_name='#ops',
                           send_text=lambda text, **kw: sent.append(text))
    return SimpleNamespace(chat=chat, obj={}, logger=logging.getLogger('test')), sent


class CoversTest(unittest.TestCase):
    def test_own_and_below(self):
        self.assertTrue(team_admin.covers(['ent:a'], ['ent:a', 'ent:a-b']))

    def test_other_team(self):
        self.assertFalse(team_admin.covers(['ent:a'], ['ent:a', 'ent:b']))

    def test_nothing_to_cover(self):
        self.assertFalse(team_admin.covers(['ent:a'], None))
        self.assertFalse(team_admin.covers(['ent:a'], []))
        self.assertFalse(team_admin.covers([], ['ent:a']))


TREE = {'org', 'org-a', 'org-b', 'org-b-x', 'org-c', 'top-d'}


def siblings(groups, teams=TREE):
    return mock.patch.multiple(team_admin, **{'_all_teams': lambda: set(teams)}), \
        mock.patch('backend.teams.sibling_groups.group_names', lambda: set(groups))


class SiblingTest(unittest.TestCase):
    def covers(self, admin, teams, groups=('org',)):
        a, b = siblings(groups)
        with a, b:
            return team_admin.covers(admin, teams)

    def test_leaf_peer_in_marked_group(self):
        self.assertTrue(self.covers(['org-a'], ['org-c']))

    def test_unmarked_group_gives_no_peers(self):
        self.assertFalse(self.covers(['org-a'], ['org-c'], groups=()))

    def test_admin_team_must_be_a_leaf(self):
        self.assertFalse(self.covers(['org-b'], ['org-c']))

    def test_target_must_be_a_leaf(self):
        self.assertFalse(self.covers(['org-a'], ['org-b']))

    def test_other_parent_is_not_a_peer(self):
        self.assertFalse(self.covers(['org-a'], ['top-d']))

    def test_peer_teams_lists_the_other_leaves(self):
        a, b = siblings(('org',))
        with a, b:
            self.assertEqual(team_admin.peer_teams(['org-a']), ['org-c'])
            self.assertEqual(team_admin.peer_teams(['org-b']), [])

    def test_unreadable_groups_fail_closed(self):
        with mock.patch('backend.teams.sibling_groups.group_names', side_effect=RuntimeError):
            self.assertFalse(team_admin.covers(['org-a'], ['org-c']))


class ScopeTest(unittest.TestCase):
    def test_teams_of(self):
        self.assertEqual(team_admin.teams_of('team')({'team': 'ent:a'}), ['a'])
        self.assertIsNone(team_admin.teams_of('team')({'team': ''}))

    def test_both_is_none_when_one_is_unknown(self):
        known = team_admin.teams_of('team')
        self.assertIsNone(team_admin.both(known, lambda params: None)({'team': 'ent:a'}))
        self.assertEqual(team_admin.both(known, known)({'team': 'ent:a'}), ['a', 'a'])


class SecurityCheckTest(unittest.TestCase):
    RULE = {'users': ['someone-else'], 'channels': ['*'], 'extra': {}}

    def check(self, admin, team_scope=lambda params: ['ent:a']):
        ctx, sent = make_ctx()
        with mock.patch.object(approval.permissions, 'get_rule', return_value=self.RULE), \
                mock.patch.object(approval.permissions, 'channel_allowed', return_value=True), \
                mock.patch.object(approval, 'user_allowed', return_value=False), \
                mock.patch.object(approval.team_admin, 'admin_teams', return_value=admin):
            result = approval.security_check(ctx, approval.ACCESS_REQUEST, 'f', 'request f', team_scope)
        return result, ctx, sent

    def test_admin_passes_with_scope(self):
        result, ctx, _ = self.check(['ent:a'])
        self.assertTrue(result)
        self.assertEqual(ctx.obj['team_admin_teams'], ['ent:a'])

    def test_not_admin_denied(self):
        result, _, sent = self.check([])
        self.assertFalse(result)
        self.assertIn("don't have permission", sent[0])

    def test_no_scope_no_admin_path(self):
        result, _, _ = self.check(['ent:a'], team_scope=None)
        self.assertFalse(result)


class ValidateRewriteTest(unittest.TestCase):
    def request(self, requested_team):
        """A team admin of 'org-a' requests a command whose validation swaps the team for another name."""
        def validate(params, ctx):
            params['team'] = 'license-team'  # as the JetBrains validation does
            return None

        def body(ctx, team):
            pass

        wrapper = approval.requires_approval(body, summarize=lambda p: 'x', validate=validate,
                                             team_scope=team_admin.teams_of('team'))
        ctx, sent = make_ctx()
        ctx.chat.team_id = ctx.chat.channel_id = 'T'
        ctx.params = {'team': requested_team}
        with mock.patch.object(approval, 'security_check', side_effect=lambda c, *a: c.obj.update(
                team_admin_teams=['org-a']) or True), \
                mock.patch.object(approval, 'enqueue', return_value=7) as enqueue, \
                mock.patch.object(approval, 'requester_email', return_value=None), \
                mock.patch.object(approval, '_notify_channel', return_value=None), \
                mock.patch.object(approval, '_requester_name', return_value='bob'):
            wrapper(ctx)
        return enqueue, sent

    def test_scope_uses_the_team_as_requested(self):
        enqueue, _ = self.request('org-a')
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.kwargs['params'], {'team': 'license-team'})

    def test_other_team_is_still_refused(self):
        enqueue, sent = self.request('org-b')
        enqueue.assert_not_called()
        self.assertIn('own teams', sent[0])


class OffboardOnlyTest(unittest.TestCase):
    def test_summary_lists_chosen_resources(self):
        from commands.onboarding import _offboard_resources, _offboard_summary
        params = {'email': 'a@x.test', 'only_github': True, 'only_slack': True}
        self.assertEqual(_offboard_resources(params), ['github', 'slack'])
        self.assertNotIn('all resources', _offboard_summary(params))
        self.assertIn('all resources', _offboard_summary({'email': 'a@x.test'}))


if __name__ == '__main__':
    unittest.main()
