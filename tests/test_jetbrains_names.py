import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from commands.onboarding import jetbrains


class FillNamesTest(unittest.TestCase):
    def _fill(self, params, person=None, error=None):
        directory = mock.Mock()
        if error:
            directory.find_person.side_effect = error
        else:
            directory.find_person.return_value = person
        with mock.patch.object(jetbrains, 'LdapDirectory', return_value=directory), \
                mock.patch.object(jetbrains, 'load_settings'):
            jetbrains._fill_names(params)
        return params

    def test_names_come_from_the_directory(self):
        person = SimpleNamespace(first_name='Ada', last_name='Lovelace')
        params = self._fill({'email': 'a@x.org'}, person)
        self.assertEqual((params['given_name'], params['surname']), ('Ada', 'Lovelace'))

    def test_given_names_are_kept(self):
        params = self._fill({'email': 'a@x.org', 'given_name': ' Ada ', 'surname': 'B'})
        self.assertEqual((params['given_name'], params['surname']), ('Ada', 'B'))

    def test_directory_failure_does_not_block(self):
        params = self._fill({'email': 'a@x.org'}, error=RuntimeError('down'))
        self.assertEqual((params['given_name'], params['surname']), ('', ''))


if __name__ == '__main__':
    unittest.main()
