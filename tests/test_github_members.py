import unittest

from backend.integrations.github_api import GitHubApi


class FakeApi(GitHubApi):
    ses_usr = None


def api_with(nodes_by_query, everyone=()):
    api = object.__new__(FakeApi)
    api.enterprise = 'ent'
    api.listed = False

    def graphql(ses, query, variables):
        data = {}
        for key, value in variables.items():
            if key.startswith('q'):
                data['m' + key[1:]] = {'members': {'nodes': [{'login': n} for n in nodes_by_query(value)]}}
        return data

    def get_ent_members():
        api.listed = True
        return [{'login': login} for login in everyone]

    api._graphql = graphql
    api.get_ent_members = get_ent_members
    return api


class EnterpriseMemberLoginsTest(unittest.TestCase):
    def test_finds_exact_logins_only(self):
        api = api_with(lambda q: {'ann': ['Ann', 'Anna'], 'bob': ['Bobby']}.get(q, []))
        self.assertEqual(api.enterprise_member_logins(['ann', 'Bob', 'cy']), {'ann'})
        self.assertFalse(api.listed)

    def test_full_page_without_exact_match_falls_back_to_listing(self):
        api = api_with(lambda q: [f'x{i}' for i in range(25)], everyone=['Bob', 'zed'])
        self.assertEqual(api.enterprise_member_logins(['bob']), {'bob'})
        self.assertTrue(api.listed)


if __name__ == '__main__':
    unittest.main()
