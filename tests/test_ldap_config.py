import pathlib
import tempfile
import unittest

from backend.people.ldap_config import load_ldap_settings

LDAP = "server: ldap://ad\nsearch_base: DC=x\nmail_domain: x.com\nemail_prefixes: [V-, a-]\n"


class LdapConfigTests(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())

    def test_own_file_wins_over_legacy_block(self):
        (self.dir / 'ldap.yml').write_text(LDAP, encoding='utf-8')
        (self.dir / 'crowd.yml').write_text("ldap:\n  server: old\n  search_base: b\n  mail_domain: m\n")
        settings = load_ldap_settings(self.dir / 'ldap.yml', self.dir / 'crowd.yml')
        self.assertEqual('ldap://ad', settings.server)
        self.assertEqual(('v-', 'a-'), settings.email_prefixes)
        self.assertEqual(2, settings.suggest_min_chars)

    def test_falls_back_to_crowd_yml(self):
        (self.dir / 'crowd.yml').write_text("ldap:\n  server: old\n  search_base: b\n  mail_domain: m\n")
        settings = load_ldap_settings(self.dir / 'ldap.yml', self.dir / 'crowd.yml')
        self.assertEqual('old', settings.server)
        self.assertEqual((), settings.email_prefixes)

    def test_missing_everywhere(self):
        with self.assertRaises(RuntimeError):
            load_ldap_settings(self.dir / 'ldap.yml', self.dir / 'crowd.yml')

    def test_unknown_suggest_kind(self):
        (self.dir / 'ldap.yml').write_text(LDAP + "suggest_search: [mail, phone]\n")
        with self.assertRaises(RuntimeError):
            load_ldap_settings(self.dir / 'ldap.yml', self.dir / 'crowd.yml')

    def test_invalid_authentication(self):
        (self.dir / 'ldap.yml').write_text(LDAP + "authentication: KERBEROS\n")
        with self.assertRaises(RuntimeError):
            load_ldap_settings(self.dir / 'ldap.yml', self.dir / 'crowd.yml')


if __name__ == '__main__':
    unittest.main()
