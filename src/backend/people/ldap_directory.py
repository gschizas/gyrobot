"""Active Directory lookups (people by login or email) used by the Crowd onboarding."""
import logging
import time
from dataclasses import dataclass

import ldap3
from ldap3.utils.conv import escape_filter_chars

from backend.integrations.crowd_config import CrowdSettings, load_settings
from backend.teams.names import names_agree, romanize_greek, split_greek_name, title_case
from backend.secret_store import get_secret

logger = logging.getLogger('backend.people.ldap_directory')

ATTRIBUTES = ['name', 'sAMAccountName', 'mail', 'givenName', 'sn', 'manager']


@dataclass(frozen=True)
class Person:
    cn: str
    login: str
    mail: str
    first_name: str
    last_name: str
    username_attribute: str = 'samaccountname'
    greek_first_name: str = ''
    greek_last_name: str = ''
    dn: str = ''
    manager_dn: str = ''

    @property
    def username(self) -> str:
        """The Crowd user name, per the configured attribute."""
        return (self.login if self.username_attribute == 'samaccountname' else self.cn).lower()

    @property
    def display_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def expected_first_name(self) -> str:
        return romanize_greek(self.greek_first_name)

    @property
    def expected_last_name(self) -> str:
        return romanize_greek(self.greek_last_name)

    @property
    def name_mismatch(self) -> bool:
        """Whether the Latin name disagrees with the romanized Greek one (the directory has mistakes)."""
        return not (names_agree(self.first_name, self.greek_first_name)
                    and names_agree(self.last_name, self.greek_last_name))



def _first(value) -> str:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ''
    return str(value or '').strip()


def _local_part(text: str) -> str:
    return text.strip().lower().split('@', 1)[0]


def has_prefix(text: str, ldap) -> bool:
    """Whether ``text`` starts with one of the configured account prefixes (``v-`` in ``v-jdoe``)."""
    local = _local_part(text)
    return any(local.startswith(prefix) for prefix in ldap.email_prefixes)


def search_ready(text: str, ldap) -> bool:
    """Whether enough was typed to search: ``suggest_min_chars`` characters, counted after a known prefix.

    A ``-`` that does not belong to a configured prefix (``jdoe-dear``) is an ordinary character.
    """
    local = _local_part(text)
    for prefix in ldap.email_prefixes:
        if local.startswith(prefix):
            return len(local) - len(prefix) >= ldap.suggest_min_chars
    return len(local) >= ldap.suggest_min_chars


class LdapDirectory:
    def __init__(self, settings: CrowdSettings | None = None, connection=None):
        self.settings = settings or load_settings()
        self._connection = connection

    @property
    def connection(self):
        if self._connection is None:
            cfg = self.settings.ldap
            server = ldap3.Server(cfg.server, get_info=ldap3.NONE)
            self._connection = ldap3.Connection(
                server, user=get_secret('LDAP_BIND_USERNAME', required=True),
                password=get_secret('LDAP_BIND_PASSWORD', required=True),
                authentication=ldap3.NTLM if cfg.authentication == 'NTLM' else ldap3.SIMPLE,
                auto_bind=True, read_only=True)
        return self._connection

    def close(self) -> None:
        if self._connection is not None:
            self._connection.unbind()
            self._connection = None

    def _search(self, ldap_filter: str, base: str | None = None) -> list[Person]:
        ldap = self.settings.ldap
        attributes = ATTRIBUTES + ([ldap.greek_name_attribute] if ldap.greek_name_attribute else [])
        if base:
            self.connection.search(base, ldap_filter, search_scope=ldap3.BASE, attributes=attributes)
        else:
            self.connection.search(ldap.search_base, ldap_filter, attributes=attributes)
        people = []
        for entry in self.connection.entries:
            attrs = entry.entry_attributes_as_dict
            greek = _first(attrs.get(ldap.greek_name_attribute)) if ldap.greek_name_attribute else ''
            greek_first, greek_last = split_greek_name(greek, ldap.greek_name_separator)
            people.append(Person(
                cn=_first(attrs.get('name')), login=_first(attrs.get('sAMAccountName')),
                mail=_first(attrs.get('mail')).lower(),
                first_name=title_case(_first(attrs.get('givenName'))), last_name=title_case(_first(attrs.get('sn'))),
                username_attribute=self.settings.ldap.username_attribute,
                greek_first_name=greek_first, greek_last_name=greek_last,
                dn=str(entry.entry_dn or ''), manager_dn=_first(attrs.get('manager'))))
        return people

    def get_manager(self, person: Person) -> Person | None:
        """The person's manager (the AD ``manager`` attribute is a distinguished name); ``None`` if unset or gone."""
        if not person.manager_dn:
            return None
        found = self._search('(objectclass=person)', base=person.manager_dn)
        return found[0] if found else None

    def find_people(self, query: str) -> list[Person]:
        """Find people by login or email address. Returns every match (callers must treat more than one as ambiguous)."""
        query = query.strip()
        if not query:
            return []
        if '@' in query:
            return self._search(f"(&(objectclass=person)(mail={escape_filter_chars(query)}))")
        login = escape_filter_chars(query)
        found = self._search(f"(&(objectclass=person)(samaccountname={login}))")
        if found:
            return found
        address = escape_filter_chars(f"{query}@{self.settings.ldap.mail_domain}")
        return self._search(f"(&(objectclass=person)(mail={address}))")

    def find_people_by_emails(self, emails: list[str], chunk: int = 40) -> dict[str, list[Person]]:
        """People per (lowercase) email address, looked up in batches; addresses nobody has are absent."""
        found: dict[str, list[Person]] = {}
        wanted = list(dict.fromkeys(e.strip().lower() for e in emails if e and e.strip()))
        for start in range(0, len(wanted), chunk):
            clauses = ''.join(f"(mail={escape_filter_chars(e)})" for e in wanted[start:start + chunk])
            for person in self._search(f"(&(objectclass=person)(|{clauses}))"):
                found.setdefault(person.mail, []).append(person)
        return found

    def search_people(self, query: str, limit: int = 20) -> list[Person]:
        """People whose login, name or email starts with ``query`` (for typeahead pickers)."""
        text = escape_filter_chars(query.strip())
        if not text:
            return []
        found = self._search(f"(&(objectclass=person)(|(samaccountname={text}*)(name={text}*)(mail={text}*)))")
        return found[:limit]

    def _suggest_clauses(self, text: str, query: str) -> dict[str, list[str]]:
        """The filter clauses of each kind of typeahead search (see ``SUGGEST_KINDS``), keyed by kind."""
        ldap = self.settings.ldap
        clauses = {
            'login': [f"(samaccountname={text}*)"], 'mail': [f"(mail={text}*)"],
            'given_name': [f"(givenname={text}*)"], 'surname': [f"(sn={text}*)"], 'name': [f"(name={text}*)"],
            'prefixed': [], 'greek': []}
        if not has_prefix(query, ldap):
            for prefix in ldap.email_prefixes:
                clauses['prefixed'] += [f"(samaccountname={escape_filter_chars(prefix)}{text}*)",
                                        f"(mail={escape_filter_chars(prefix)}{text}*)"]
        if ldap.greek_name_attribute:
            separator = escape_filter_chars(ldap.greek_name_separator)
            clauses['greek'] = [f"({ldap.greek_name_attribute}={text}*)",
                                f"({ldap.greek_name_attribute}=*{separator}{text}*)"]
        return clauses

    def suggest_people(self, query: str, limit: int = 10) -> list[Person]:
        """People matching the typed ``query`` for the email typeahead (empty until ``search_ready``).

        Only the kinds listed in ``suggest_search`` are searched, in one query or (``suggest_separate``) one query per
        kind. The time of each query is logged, to find the slow kinds.
        """
        ldap = self.settings.ldap
        if not search_ready(query, ldap):
            return []
        clauses = self._suggest_clauses(escape_filter_chars(query.strip().lower()), query)
        kinds = [k for k in ldap.suggest_search if clauses[k]]
        groups = [[k] for k in kinds] if ldap.suggest_separate else [kinds]
        found: dict[str, Person] = {}
        for group in groups:
            if not group:
                continue
            ldap_filter = f"(&(objectclass=person)(mail=*)(|{''.join(c for k in group for c in clauses[k])}))"
            started = time.perf_counter()
            people = self._search(ldap_filter)
            logger.info(f"Typeahead search [{'+'.join(group)}] took {(time.perf_counter() - started) * 1000:.0f} ms "
                        f"and found {len(people)} (query of {len(query.strip())} characters)")
            for person in people:
                found.setdefault(person.mail or person.login, person)
        return sorted(found.values(), key=lambda p: p.login.lower())[:limit]

    def find_person(self, query: str) -> Person | None:
        """The single match for ``query``; ``None`` if there is none. Raises ``ValueError`` if ambiguous."""
        people = self.find_people(query)
        if len(people) > 1:
            raise ValueError(f"{query!r} matches {len(people)} people in the directory")
        return people[0] if people else None


def verify_person(query: str, settings: CrowdSettings | None = None,
                  directory: LdapDirectory | None = None) -> tuple[Person | None, str | None]:
    """Look ``query`` (email or login) up in the directory: ``(person, None)``, or ``(None, reason)``.

    Lookup problems (no config, server unreachable) raise, so callers can tell them from a wrong address.
    Pass `directory` to reuse one connection for several lookups (the caller closes it).
    """
    own = directory is None
    directory = directory or LdapDirectory(settings)
    try:
        person = directory.find_person(query)
    except ValueError as e:
        return None, f"{e}; use the email address."
    finally:
        if own:
            directory.close()
    if not person:
        return None, f"{query} was not found in the directory."
    if not (person.mail and person.first_name and person.last_name and person.username):
        return None, f"The directory entry of {query} lacks a mail address or a name."
    return person, None
