"""The login field hint is built from the configured domain."""
import unittest

from webapp.auth_ldap import login_placeholder


class LoginPlaceholderTest(unittest.TestCase):
    def test_domain_backslash_pattern_adds_the_email_domain(self):
        self.assertEqual(login_placeholder(['corp.test'], 'ACME\\{}'),
                         'ACME\\username, username@corp.test or just username')

    def test_email_pattern(self):
        self.assertEqual(login_placeholder([], '{}@corp.test'), 'username@corp.test or just username')

    def test_no_domain_known(self):
        self.assertEqual(login_placeholder([], '{}'), 'username')


if __name__ == '__main__':
    unittest.main()
