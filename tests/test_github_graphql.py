import unittest
from unittest import mock

from backend.integrations import github_api
from backend.integrations.github_api import GitHubApi


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.sent = []

    def post(self, url, json):
        self.sent.append(json)
        return self.responses.pop(0)


def api():
    return object.__new__(GitHubApi)


def page(nodes, end=None):
    connection = {'nodes': nodes, 'pageInfo': {'hasNextPage': end is not None, 'endCursor': end}}
    return FakeResponse(body={'data': {'enterprise': {'members': connection}}})


class GraphqlTest(unittest.TestCase):
    def test_retries_gateway_errors(self):
        ses = FakeSession(FakeResponse(502), FakeResponse(body={'data': {'ok': 1}}))
        with mock.patch.object(github_api.time, 'sleep'):
            self.assertEqual(api()._graphql(ses, 'q', {}), {'ok': 1})
        self.assertEqual(len(ses.sent), 2)

    def test_gives_up_after_three_gateway_errors(self):
        ses = FakeSession(FakeResponse(502), FakeResponse(503), FakeResponse(504))
        with mock.patch.object(github_api.time, 'sleep'), self.assertRaises(RuntimeError):
            api()._graphql(ses, 'q', {})
        self.assertEqual(len(ses.sent), 3)

    def test_graphql_errors_raise(self):
        ses = FakeSession(FakeResponse(body={'errors': ['boom']}))
        with self.assertRaises(RuntimeError):
            api()._graphql(ses, 'q', {})


class GraphqlNodesTest(unittest.TestCase):
    def test_follows_the_cursor_through_all_pages(self):
        ses = FakeSession(page([{'login': 'a'}], 'c1'), page([{'login': 'b'}], 'c2'), page([{'login': 'c'}]))
        nodes = list(api()._graphql_nodes(ses, 'q', {'slug': 'ent'}, 'enterprise', 'members'))
        self.assertEqual([n['login'] for n in nodes], ['a', 'b', 'c'])
        self.assertEqual([s['variables']['cursor'] for s in ses.sent], [None, 'c1', 'c2'])
        self.assertTrue(all(s['variables']['slug'] == 'ent' for s in ses.sent))
