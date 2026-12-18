import unittest

from backend.integrations.github_api import GitHubApi
from webapp.emoji import convert_slack_emoji


class ConvertSlackEmojiTest(unittest.TestCase):
    def test_known_codes_are_replaced_everywhere(self):
        self.assertEqual(convert_slack_emoji(':white_check_mark: done, :x: failed, :x:'), '✅ done, ❌ failed, ❌')

    def test_unknown_codes_and_plain_text_are_kept(self):
        self.assertEqual(convert_slack_emoji(':tada: hello'), ':tada: hello')


class FlattenTeamTreeTest(unittest.TestCase):
    def test_depth_order_and_skipping_nodes_without_a_value(self):
        tree = {'label': 'root', 'children': [
            {'value': 'a', 'label': 'A', 'children': [{'value': 'a-b', 'label': 'A-B'}]},
            {'label': 'group only', 'children': [{'value': 'c', 'label': 'C'}]},
        ]}
        self.assertEqual(GitHubApi.flatten_team_tree(tree), [
            {'value': 'a', 'label': 'A', 'depth': 1},
            {'value': 'a-b', 'label': 'A-B', 'depth': 2},
            {'value': 'c', 'label': 'C', 'depth': 2},
        ])


if __name__ == '__main__':
    unittest.main()
