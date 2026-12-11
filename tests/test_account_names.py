import unittest
from types import SimpleNamespace
from uuid import uuid4

from backend.people.account_names import compare, directory_name
from backend.people.ldap_directory import Person


def person(first, last, mail, greek_first='', greek_last=''):
    return Person(cn=f"{first} {last}", login='x', mail=mail, first_name=first, last_name=last,
                  greek_first_name=greek_first, greek_last_name=greek_last)


def account(name, email):
    return SimpleNamespace(id=uuid4(), name=name, primary_email=email)


class CompareTest(unittest.TestCase):
    def test_sorts_accounts_by_what_the_directory_says(self):
        same, differs = account('Jane Doe', 'jane@example.com'), account('J. Doe', 'jd@example.com')
        gone, twice = account('Gone', 'gone@example.com'), account('Dup', 'dup@example.com')
        people = {'jane@example.com': [person('Jane', 'Doe', 'jane@example.com')],
                  'jd@example.com': [person('Jane', 'Doe', 'jd@example.com')],
                  'dup@example.com': [person('A', 'B', 'dup@example.com'), person('C', 'D', 'dup@example.com')]}
        result = compare([same, differs, gone, twice], people)
        self.assertEqual(result['same'], 1)
        self.assertEqual([(r['email'], r['proposed']) for r in result['differs']], [('jd@example.com', 'Jane Doe')])
        self.assertEqual([r['email'] for r in result['missing']], ['gone@example.com'])
        self.assertEqual([r['email'] for r in result['ambiguous']], ['dup@example.com'])

    def test_extra_whitespace_is_not_a_difference(self):
        result = compare([account(' Jane  Doe ', 'jane@example.com')],
                         {'jane@example.com': [person('Jane', 'Doe', 'jane@example.com')]})
        self.assertEqual(result['differs'], [])
        self.assertEqual(result['same'], 1)

    def test_romanized_greek_name_wins_when_the_latin_one_disagrees(self):
        wrong = person('Wrong', 'Name', 'g@example.com', 'Γιώργος', 'Παπαδόπουλος')
        self.assertTrue(wrong.name_mismatch)
        self.assertEqual(directory_name(wrong), f"{wrong.expected_first_name} {wrong.expected_last_name}")


class ApplyNamesTest(unittest.TestCase):
    def test_renames_with_the_edited_names_and_skips_bad_ones(self):
        from unittest import mock
        from backend.people.account_names import apply_names, clean_name
        a, b, c = account('jdoe', 'a@example.com'), account('Same Name', 'b@example.com'), account('x', 'c@example.com')
        by_id = {a.id: a, b.id: b, c.id: c}
        with mock.patch('backend.people.account_names.storage.get_account', side_effect=by_id.get), \
                mock.patch('backend.people.account_names.storage.update_account') as update:
            renamed, skipped = apply_names({a.id: '  Jane   Doe ', b.id: 'Same Name', c.id: '   '})
        update.assert_called_once_with(a.id, name='Jane Doe')
        self.assertEqual(renamed, [{'email': 'a@example.com', 'old': 'jdoe', 'new': 'Jane Doe'}])
        self.assertEqual(len(skipped), 2)
        self.assertIsNone(clean_name('x' * 201))
        self.assertIsNone(clean_name('bad\x00name'))


class BuildReportTest(unittest.TestCase):
    def test_only_unspaced_looks_up_just_the_accounts_without_a_space_in_the_name(self):
        from unittest import mock
        accounts = [account('jdoe', 'jdoe@example.com'), account('Jane Doe', 'jane@example.com'),
                    account(None, 'blank@example.com')]
        ldap = mock.Mock()
        ldap.find_people_by_emails.return_value = {}
        with mock.patch('backend.people.account_names.storage.list_accounts', return_value=accounts):
            from backend.people.account_names import build_report
            build_report(ldap, show='unspaced')
        ldap.find_people_by_emails.assert_called_once_with(['jdoe@example.com', 'blank@example.com'])

    def test_shows_pick_the_rows(self):
        from backend.people.account_names import SHOWS
        wrong = person('Wrong', 'Name', 'g@example.com', 'Γιώργος', 'Παπαδόπουλος')
        romanized = f"{wrong.expected_first_name} {wrong.expected_last_name}"
        people = {'g@example.com': [wrong]}

        def listed(show, name):
            return len(compare([account(name, 'g@example.com')], people, SHOWS[show][2])['differs'])

        self.assertEqual(listed('everyone', 'Wrong Name'), 1)
        self.assertEqual(listed('latin', 'Wrong Name'), 0)
        self.assertEqual(listed('latin', romanized), 1)
        self.assertEqual(listed('greek', 'Wrong Name'), 1)
        self.assertEqual(listed('greek', romanized), 0)
        self.assertEqual(listed('differing', romanized), 0)


class ApplyEndpointTest(unittest.TestCase):
    def setUp(self):
        import os
        os.environ.setdefault('WEBAPP_SESSION_SECRET', 'test-secret')
        os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')
        from unittest import mock
        from fastapi.testclient import TestClient
        from webapp import main
        from webapp.routers import account_names as router
        self.router = router
        self.client = TestClient(main.app, base_url='http://localhost', follow_redirects=False)
        with mock.patch('webapp.routers.web.ldap_authenticate', return_value='bob'):
            self.client.post('/login', data={'username': 'bob', 'password': 'x'})
        patch = mock.patch.object(router, 'can_user', return_value=True)
        patch.start()
        self.addCleanup(patch.stop)

    def post(self, changes):
        from unittest import mock
        with mock.patch.object(self.router.account_names, 'apply_names', return_value=([], [])) as apply:
            response = self.client.post('/admin/account-names', data={'changes': changes})
        self.assertEqual(response.status_code, 303)
        return apply

    def test_only_valid_ids_are_applied(self):
        import json
        good = uuid4()
        apply = self.post(json.dumps({str(good): 'Jane Doe', 'not-an-id': 'x'}))
        apply.assert_called_once_with({good: 'Jane Doe'})

    def test_invalid_json_applies_nothing(self):
        self.post('{bad').assert_not_called()
        self.post('[1]').assert_not_called()


if __name__ == '__main__':
    unittest.main()
