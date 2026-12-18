"""Linking existing JetBrains license holders to accounts: holders, suggestions, the link, the checks, the page."""
import io
import os
import unittest
import zipfile
from unittest import mock
from uuid import uuid4

os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from fastapi.testclient import TestClient

from backend.accounts import Account, Provision
from backend.people import jetbrains_accounts
from commands.onboarding import jetbrains, linking
from webapp import main
from webapp.routers import web


def account(email, name=None, **metadata):
    return Account(id=uuid4(), name=name or email, primary_email=email, team=None, metadata=metadata)


def licence(email, team='Dev', kind='USER', licence_id='L1', name='Some One'):
    return {'licenseId': licence_id, 'team': {'id': 7, 'name': team},
            'assignee': {'type': kind, 'email': email, 'name': name}}


class HoldersTest(unittest.TestCase):
    def test_one_row_per_person_and_only_people(self):
        rows = jetbrains_accounts.holders([licence('A@x.test'), licence('a@x.test', licence_id='L2'),
                                           licence('ci@x.test', kind='TEAM'), {'licenseId': 'L3', 'team': None}])
        self.assertEqual([(r['email'], r['licenses'], r['license_id'], r['license_ids']) for r in rows],
                         [('a@x.test', 2, 'L1', ['L1', 'L2'])])

    def test_account_license_ids_span_every_address(self):
        rows = jetbrains_accounts.holders([licence('a@x.test'), licence('a@out.test', licence_id='L2'),
                                           licence('b@x.test', licence_id='L3')])
        acc = account('a@x.test', additional_emails=['A@out.test'])
        self.assertEqual(sorted(jetbrains_accounts.account_license_ids(acc, [], rows)), ['L1', 'L2'])
        recorded = Provision(account_id=acc.id, resource='jetbrains', status='active', data={'email': 'b@x.test'})
        self.assertEqual(sorted(jetbrains_accounts.account_license_ids(acc, [recorded], rows)), ['L1', 'L2', 'L3'])


class UnlinkedHoldersTest(unittest.TestCase):
    def suggestions(self, holders, accounts, provisions=()):
        with mock.patch.object(jetbrains_accounts, 'get_all_accounts', return_value=accounts), \
                mock.patch.object(jetbrains_accounts, 'get_provisions', return_value=list(provisions)):
            return {h['email']: (h['suggestion'], h['matched_by'])
                    for h in jetbrains_accounts.unlinked_holders(holders)}

    def test_matches_by_email_then_name_then_login(self):
        accounts = [account('alice@x.test'), account('bob@x.test', name='Bob Jones'), account('carol.k@x.test')]
        holders = [{'email': 'alice@x.test', 'name': ''}, {'email': 'bj@out.test', 'name': 'bob jones'},
                   {'email': 'carol.k@out.test', 'name': ''}, {'email': 'x@out.test', 'name': 'Nobody'}]
        self.assertEqual(self.suggestions(holders, accounts), {
            'alice@x.test': ('alice@x.test', 'email'), 'bj@out.test': ('bob@x.test', 'name'),
            'carol.k@out.test': ('carol.k@x.test', 'username'), 'x@out.test': (None, None)})

    def test_recorded_holders_are_skipped_and_holding_accounts_not_suggested(self):
        acc = account('alice@x.test')
        held = Provision(account_id=acc.id, resource='jetbrains', status='active', data={'email': 'old@x.test'})
        self.assertEqual(self.suggestions([{'email': 'old@x.test', 'name': ''}], [acc], [held]), {})
        self.assertEqual(self.suggestions([{'email': 'alice@x.test', 'name': ''}], [acc], [held]),
                         {'alice@x.test': (None, None)})


class LinkTest(unittest.TestCase):
    def test_records_the_provision_and_the_holder_email(self):
        acc = account('alice@x.test')
        holder = {'email': 'Alice@Other.test', 'name': 'A', 'team_name': 'Dev', 'team_id': 7, 'license_id': 'L1'}
        with mock.patch.object(jetbrains_accounts, 'find_account_by_any_email',
                               side_effect=lambda e: acc if e == 'alice@x.test' else None), \
                mock.patch.object(jetbrains_accounts, 'add_additional_email') as add, \
                mock.patch.object(jetbrains_accounts, 'set_provision_status') as record:
            jetbrains_accounts.link('alice@x.test', holder, by='bob')
        add.assert_called_once_with(acc.id, 'alice@other.test')
        _, resource, status, data = record.call_args.args
        self.assertEqual((resource, status, data['email'], data['license_id'], data['linked_by']),
                         ('jetbrains', 'active', 'alice@other.test', 'L1', 'bob'))


class LinkValidateTest(unittest.TestCase):
    def validate(self, params, licences, recorded=(), acc=None, existing=None):
        api = mock.Mock(get_assigned_licenses=mock.Mock(return_value=licences))
        with mock.patch.object(jetbrains, 'JetBrainsApi', return_value=api), \
                mock.patch.object(linking, 'extract_email', side_effect=lambda ctx, text: text), \
                mock.patch.object(jetbrains, 'get_provisions', return_value=list(recorded)), \
                mock.patch.object(linking, 'find_account_by_any_email', return_value=acc), \
                mock.patch.object(linking, 'get_provision', return_value=existing):
            return jetbrains._link_validate(params, mock.Mock())

    def test_holder_defaults_to_the_email(self):
        params = {'email': 'alice@x.test', 'holder': None}
        self.assertIsNone(self.validate(params, [licence('alice@x.test')]))
        self.assertEqual(params['holder'], 'alice@x.test')

    def test_no_license_for_the_holder(self):
        self.assertIn('no license', self.validate({'email': 'a@x.test', 'holder': None}, []))

    def test_already_linked_license_or_account(self):
        held = [Provision(account_id=uuid4(), resource='jetbrains', status='active', data={'email': 'a@x.test'})]
        self.assertIn('already linked', self.validate({'email': 'a@x.test', 'holder': None}, [licence('a@x.test')],
                                                      held))
        existing = Provision(account_id=uuid4(), resource='jetbrains', status='active', data={'email': 'o@x.test'})
        self.assertIn('already has', self.validate({'email': 'a@x.test', 'holder': 'h@x.test'},
                                                   [licence('h@x.test')], acc=account('a@x.test'),
                                                   existing=existing))


class WebTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})

    def test_page_lists_holders_with_the_suggestion(self):
        holders = [{'email': 'a@out.test', 'name': 'A', 'team_name': 'Dev', 'licenses': 1,
                    'suggestion': 'a@x.test', 'matched_by': 'name'}]
        with mock.patch.object(web, '_load_jetbrains_holders', return_value=[]), \
                mock.patch.object(web, 'unlinked_jetbrains_holders', return_value=holders):
            text = self.client.get('/onboarding/jetbrains/unlinked').text
        self.assertIn('name="account_a@out.test"', text)
        self.assertIn('value="a@x.test"', text)
        self.assertIn('Export Excel', text)

    def test_export_applies_the_filters(self):
        holders = [{'email': 'a@out.test', 'name': 'A', 'team_name': 'Dev', 'licenses': 1,
                    'suggestion': 'a@x.test', 'matched_by': 'name'},
                   {'email': 'b@out.test', 'name': 'B', 'team_name': 'Ops', 'licenses': 2,
                    'suggestion': None, 'matched_by': None}]

        def export(**params):
            with mock.patch.object(web, '_load_jetbrains_holders', return_value=[]), \
                    mock.patch.object(web, 'unlinked_jetbrains_holders', return_value=holders):
                response = self.client.get('/onboarding/jetbrains/unlinked/export', params=params)
            with zipfile.ZipFile(io.BytesIO(response.content)) as book:
                return response, ''.join(book.read(n).decode() for n in book.namelist() if n.startswith('xl/'))

        response, cells = export()
        self.assertIn('spreadsheetml', response.headers['content-type'])
        self.assertIn('a@out.test', cells)
        self.assertIn('b@out.test', cells)
        _, cells = export(suggestion='no')
        self.assertNotIn('a@out.test', cells)
        self.assertIn('b@out.test', cells)
        _, cells = export(q='dev')
        self.assertIn('a@out.test', cells)
        self.assertNotIn('b@out.test', cells)

    def test_submit_queues_a_link_per_ticked_holder(self):
        calls = []
        form = {'holder': ['a@out.test', 'b@out.test'], 'account_a@out.test': 'a@x.test', 'account_b@out.test': ''}
        with mock.patch.object(web, 'run_bot_command', side_effect=lambda args, **kw: calls.append(args) or
                               web.CommandRunResult(True, 0, 'ok', [], None)):
            self.client.post('/onboarding/jetbrains/unlinked', data=form)
        self.assertEqual(calls, [['onboard', 'jetbrains', 'link', 'a@x.test', 'a@out.test']])


if __name__ == '__main__':
    unittest.main()
