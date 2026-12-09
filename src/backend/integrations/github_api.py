import datetime
import logging
import pathlib
import threading
import time
from typing import Dict, Any, Iterable, Optional

import jwt
import requests

from backend.people import email_domains
from backend.accounts.storage import find_provisions_by_username, get_pending_provisions, get_account, set_provision_status
from backend.messaging.notifications import notify
from bot_framework.yaml_wrapper import yaml

GITHUB_API_URL = "https://api.github.com"
GRAPHQL_URL = f"{GITHUB_API_URL}/graphql"
logger = logging.getLogger(__name__)


def _rate_limit_info(response: requests.Response) -> str:
    headers = {k: v for k, v in response.headers.items()
               if k.lower().startswith('x-ratelimit-') or k.lower() == 'retry-after'}
    reset = headers.get('x-ratelimit-reset') or headers.get('X-RateLimit-Reset')
    if reset and reset.isdigit():
        reset_at = datetime.datetime.fromtimestamp(int(reset), datetime.timezone.utc)
        headers['resets_at_utc'] = reset_at.strftime('%Y-%m-%d %H:%M:%S')
    return ', '.join(f"{k}: {v}" for k, v in headers.items())


def _rate_limit_hook(response: requests.Response, *args, **kwargs) -> requests.Response:
    """Make raise_for_status() include the X-RateLimit-* headers in the error message."""
    original = response.raise_for_status

    def raise_for_status():
        try:
            original()
        except requests.HTTPError as e:
            info = _rate_limit_info(response)
            if info:
                raise requests.HTTPError(f"{e} [{info}]", response=response, request=e.request) from e
            raise

    response.raise_for_status = raise_for_status
    return response


def _new_session() -> requests.Session:
    session = requests.session()
    session.hooks['response'].append(_rate_limit_hook)
    return session


class GitHubApi():
    _instance = None
    _initialized = False

    enterprise: str
    organization: str
    client_id: str
    client_secret: str
    signing_key: str
    enterprise_id: str | None = None
    _ses_ent: requests.Session | None = None
    _ses_org: requests.Session | None = None
    _ses_inst: requests.Session | None = None
    _ses_usr: requests.Session | None = None
    _jwt_token: str | None = None
    _iat: int | None = None
    _exp: int | None = None
    _init_lock = threading.RLock()

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def _ses_check_expiration(self):
        with self._init_lock:
            if self._iat is None or self._exp is None or self._jwt_token is None or self._exp < int(time.time()):
                self._init_sessions()

    @property
    def ses_ent(self) -> requests.Session:
        self._ses_check_expiration()
        if self._ses_ent is None:
            self._init_sessions()
        assert self._ses_ent is not None
        return self._ses_ent

    @property
    def ses_org(self) -> requests.Session:
        self._ses_check_expiration()
        if self._ses_org is None:
            self._init_sessions()
        assert self._ses_org is not None
        return self._ses_org

    @property
    def ses_inst(self) -> requests.Session:
        self._ses_check_expiration()
        if self._ses_inst is None:
            self._init_sessions()
        assert self._ses_inst is not None
        return self._ses_inst

    @property
    def ses_usr(self) -> requests.Session:
        self._ses_check_expiration()
        if self._ses_usr is None:
            self._init_sessions()
        assert self._ses_usr is not None
        return self._ses_usr

    def _init_sessions(self):
        self._iat = int(time.time())
        self._exp = int(time.time()) + 600

        payload = {
            'iat': self._iat,  # Issued at time
            'exp': self._exp,  # JWT expiration time (10 minutes maximum)
            'iss': self.client_id  # GitHub App's client ID
        }

        # Create JWT
        self._jwt_token = jwt.encode(payload, self.signing_key, algorithm='RS256')
        assert self._jwt_token is not None

        self._ses_inst = _new_session()
        assert self._ses_inst is not None

        self._ses_inst.headers['Accept'] = 'application/vnd.github+json'
        self._ses_inst.headers['Authorization'] = 'Bearer ' + self._jwt_token
        self._ses_inst.headers['X-GitHub-Api-Version'] = '2026-03-10'

        installations_page = self.ses_inst.get(f"{GITHUB_API_URL}/app/installations")
        installations = installations_page.json()
        if not installations_page.ok or not isinstance(installations, list):
            raise RuntimeError(f"GitHub refused the app login (HTTP {installations_page.status_code}): "
                               f"{str(installations)[:200]}")

        def installation_id(target_type: str):
            found = [inst['id'] for inst in installations if inst['target_type'] == target_type]
            if not found:
                kinds = sorted({inst['target_type'] for inst in installations}) or 'none'
                raise RuntimeError(f"The GitHub App has no {target_type} installation (installations seen: {kinds})")
            return found[0]

        ent_inst_id = installation_id('Enterprise')
        org_inst_id = installation_id('Organization')
        access_tokens_ent = self.ses_inst.post(f"{GITHUB_API_URL}/app/installations/{ent_inst_id}/access_tokens")
        access_tokens_org = self.ses_inst.post(f"{GITHUB_API_URL}/app/installations/{org_inst_id}/access_tokens")

        token_ent = access_tokens_ent.json()['token']
        self._ses_ent = _new_session()
        assert self._ses_ent is not None
        self._ses_ent.headers['Accept'] = 'application/vnd.github+json'
        self._ses_ent.headers['Authorization'] = 'Bearer ' + token_ent
        self._ses_ent.headers['X-GitHub-Api-Version'] = '2026-03-10'

        token_org = access_tokens_org.json()['token']
        self._ses_org = _new_session()
        assert self._ses_org is not None
        self._ses_org.headers['Accept'] = 'application/vnd.github+json'
        self._ses_org.headers['Authorization'] = 'Bearer ' + token_org
        self._ses_org.headers['X-GitHub-Api-Version'] = '2026-03-10'

        self._ses_usr = _new_session()
        assert self._ses_usr is not None
        self._ses_usr.headers['Accept'] = 'application/vnd.github+json'
        self._ses_usr.headers['Authorization'] = 'Bearer ' + self.personal_access_token
        self._ses_usr.headers['X-GitHub-Api-Version'] = '2026-03-10'

    def __init__(self):
        if self._initialized:
            return
        self.enterprise_id = None
        self._load_config()
        self._init_sessions()
        self._initialized = True

    def _load_config(self):
        config_file = pathlib.Path(f'config/github.yml')
        if config_file.exists():
            with config_file.open(mode='r', encoding='utf8') as y:
                config = dict(yaml.load(y))
        self.client_id = config['client_id']
        self.client_secret = config['client_secret']
        self.enterprise = config['enterprise']
        self.organization = config['organization']
        self.signing_key = config['signing_key']
        self.personal_access_token = config['personal_access_token']
        # Email domains allowed to onboard for GitHub Copilot; empty/absent means no restriction.
        self.allowed_email_domains = email_domains.allowed_email_domains(config)
        # Subset of allowed_email_domains that require an Active Directory lookup before onboarding.
        self.ad_check_email_domains = config.get('ad_check_email_domains', [])
        # Days after which an invited user who never appears in the enterprise is marked 'expired'.
        self.invitation_expiry_days = int(config.get('invitation_expiry_days', 7))
        # Email the invitee the direct acceptance link when they are invited (needs config/email.yml).
        self.send_invitation_email = bool(config.get('send_invitation_email', True))

    def _github_api_call(self, ses: requests.Session, url: str, **kwargs):
        final_url = url.format(**kwargs)
        results = []
        page = 1

        while True:
            response: requests.Response = ses.get(final_url, params={"per_page": 100, "page": page})
            response.raise_for_status()
            data = response.json()
            if not data:
                break
            results.extend(data)
            if 'link' not in response.headers:  # one page:
                break
            page += 1

        return results

    def get_org_teams(self):
        return self._github_api_call(self.ses_org, f"{GITHUB_API_URL}/orgs/{{org}}/teams", org=self.organization)

    def get_ent_teams(self):
        return self._github_api_call(self.ses_ent, f"{GITHUB_API_URL}/enterprises/{{ent}}/teams", ent=self.enterprise)

    def get_org_team_members(self, team):
        return self._github_api_call(self.ses_org, f"{GITHUB_API_URL}/orgs/{{org}}/teams/{team}/members",
                                     org=self.organization, team=team)

    def get_ent_team_members(self, team):
        return self._github_api_call(self.ses_ent, f"{GITHUB_API_URL}/enterprises/{{ent}}/teams/{{team}}/memberships",
                                     ent=self.enterprise, team=team)

    def get_org_invitations(self):
        return self._github_api_call(self.ses_org, f"{GITHUB_API_URL}/orgs/{{org}}/invitations", org=self.organization)

    def get_org_members(self):
        return self._github_api_call(self.ses_org, f"{GITHUB_API_URL}/orgs/{{org}}/members", org=self.organization)

    def get_ent_members(self):
        QUERY = """
        query ListEnterpriseMembersWithEmail($entLogin: String!, $orgLogin: String!, $cursor: String) {
          enterprise(slug: $entLogin) {
            members(first: 100, after: $cursor) {
              nodes {
                ... on EnterpriseUserAccount {
                  login
                  name
                  user {
                    organizationVerifiedDomainEmails(login: $orgLogin)
                    createdAt
                    organizations(first: 100) {
                      nodes {
                        login
                      }
                    }            
                  }
                }
              }
              pageInfo {
                hasNextPage
                endCursor
              }
              totalCount
            }
          }
        }
        """
        cursor = None
        all_members = []

        while True:
            response = self.ses_usr.post(
                GRAPHQL_URL,
                json={"query": QUERY,
                      "variables": {"entLogin": self.enterprise, "orgLogin": self.organization, "cursor": cursor}},
            )
            response.raise_for_status()
            data = response.json()

            if "errors" in data:
                raise RuntimeError(f"GraphQL errors: {data['errors']}")

            members_data = data["data"]["enterprise"]["members"]
            all_members.extend(members_data["nodes"])

            if not members_data["pageInfo"]["hasNextPage"]:
                break
            cursor = members_data["pageInfo"]["endCursor"]

        return all_members

    def enterprise_member_logins(self, logins: list[str]) -> set[str]:
        """The lowercased logins among ``logins`` that are members of the enterprise.

        Searches for just these users (25 per request) instead of listing every member. A search that fills the whole
        page without finding the exact login is not trusted, and falls back to the full member list.
        """
        wanted = list(dict.fromkeys(login.lower() for login in logins if login))
        found: set[str] = set()
        page_size, batch_size = 25, 25
        for start in range(0, len(wanted), batch_size):
            batch = wanted[start:start + batch_size]
            declarations = ", ".join(f"$q{i}: String!" for i in range(len(batch)))
            fields = "\n".join(
                f"m{i}: enterprise(slug: $slug) {{ members(first: {page_size}, query: $q{i}) {{ "
                f"nodes {{ ... on EnterpriseUserAccount {{ login }} }} }} }}" for i in range(len(batch)))
            data = self._graphql(self.ses_usr, f"query($slug: String!, {declarations}) {{ {fields} }}",
                                 {"slug": self.enterprise, **{f"q{i}": login for i, login in enumerate(batch)}})
            for i, login in enumerate(batch):
                nodes = [n for n in (data[f"m{i}"]["members"]["nodes"] or []) if n]
                if any(n.get("login", "").lower() == login for n in nodes):
                    found.add(login)
                elif len(nodes) >= page_size:
                    return {user["login"].lower() for user in self.get_ent_members()} & set(wanted)
        return found

    def get_user_details(self, username):
        resp = self.ses_ent.get(f"{GITHUB_API_URL}/users/{username}", timeout=15)
        resp.raise_for_status()
        return resp.json()

    def get_user_ids(self, username) -> dict:
        """The numeric id (``github_id``) and the next-generation global node id (``global_id``, ``U_kgDO...``).

        The header makes GitHub return the new format for every account, including old ones that would
        otherwise get the legacy ``MDQ6...`` id (which can be derived from the numeric id).
        """
        resp = self.ses_ent.get(f"{GITHUB_API_URL}/users/{username}", headers={'X-Github-Next-Global-ID': '1'},
                                timeout=15)
        resp.raise_for_status()
        user = resp.json()
        return {'github_id': user['id'], 'global_id': user['node_id']}

    def get_sso_identity(self, username):
        url = f"{GITHUB_API_URL}/orgs/{self.organization}/memberships/{username}"
        response = self.ses_org.get(url)
        if response.status_code == 200:
            data = response.json()
            return data.get("user", {}).get("login"), data.get("user", {}).get("sso", {}).get("login")
        return username, None

    def _get_pending_invitations_raw(self):
        QUERY = """
        query ListPendingUnaffiliatedInvitations($slug: String!, $cursor: String) {
          enterprise(slug: $slug) {
            ownerInfo {
              pendingUnaffiliatedMemberInvitations(first: 100, after: $cursor) {
                nodes {
                  id
                  createdAt
                  email
                  invitee { login }
                  inviter { login }
                }
                pageInfo {
                  hasNextPage
                  endCursor
                }
                totalCount
              }
            }
          }
        }
        """
        cursor = None
        nodes = []

        while True:
            data = self._graphql(self.ses_usr, QUERY, {"slug": self.enterprise, "cursor": cursor})
            invitations = data["enterprise"]["ownerInfo"]["pendingUnaffiliatedMemberInvitations"]
            nodes.extend(invitations["nodes"])
            if not invitations["pageInfo"]["hasNextPage"]:
                return nodes
            cursor = invitations["pageInfo"]["endCursor"]

    def get_pending_invitations(self):
        def pretty_timedelta(td):
            if td.days > 0:
                days = td.days
                if days == 1:
                    return "1 day"
                else:
                    return f"{td.days} days"
            elif td.seconds > 3600:
                hours = td.seconds // 3600
                if hours == 1:
                    return "1 hour"
                else:
                    return f"{hours} hours"
            elif td.seconds > 60:
                minutes = td.seconds // 60
                if minutes == 1:
                    return f"{minutes} minute"
                else:
                    return f"{minutes} minutes"
            else:
                seconds = td.seconds % 60
                if seconds == 1:
                    return f"1 second"
                else:
                    return f"{seconds} seconds"
        dt = datetime.datetime.now(datetime.timezone.utc)
        invitations = [{
            'login': inv['invitee']['login'],
            'createdAt': datetime.datetime.fromisoformat(inv['createdAt']).strftime('%d/%m/%Y %H:%M'),
            'age': pretty_timedelta(dt - datetime.datetime.fromisoformat(inv['createdAt'])),
            'remainingTime': pretty_timedelta(
                datetime.timedelta(days=7) - (dt - datetime.datetime.fromisoformat(inv['createdAt'])))
        } for inv in self._get_pending_invitations_raw()]

        return invitations

    def get_pending_invitations_usernames(self):
        return [inv['invitee']['login'] for inv in self._get_pending_invitations_raw()]

    def find_pending_invitations(self, identifier: str) -> list[dict]:
        """Pending enterprise invitations whose id, invitee login or email equals ``identifier`` (case-insensitive)."""
        wanted = identifier.strip().lower()
        return [inv for inv in self._get_pending_invitations_raw()
                if wanted in {(inv['id'] or '').lower(),
                              ((inv.get('invitee') or {}).get('login') or '').lower(),
                              (inv.get('email') or '').lower()}]

    def cancel_invitation(self, invitation_id: str) -> str:
        """Withdraw a pending enterprise member invitation. Returns GitHub's confirmation message."""
        mutation = """
        mutation CancelEnterpriseMemberInvitation($input: CancelEnterpriseMemberInvitationInput!) {
          cancelEnterpriseMemberInvitation(input: $input) {
            message
          }
        }
        """
        data = self._graphql(self.ses_ent, mutation, {"input": {"invitationId": invitation_id}})
        return data["cancelEnterpriseMemberInvitation"].get("message") or "Invitation cancelled"

    # Step 1: Get all org logins in the enterprise
    # Step 2: Get all members with verified domain emails for each org login
    # organizationVerifiedDomainEmails is called once per org inline via an alias
    def build_member_query(self, org_logins: list[str]) -> str:
        email_fragments = "\n".join(
            f'org_{i}: organizationVerifiedDomainEmails(login: "{login}")'
            for i, login in enumerate(org_logins)
        )
        return f"""
            query ListEnterpriseMembers($slug: String!, $cursor: String) {{
              enterprise(slug: $slug) {{
                members(first: 100, after: $cursor) {{
                  nodes {{
                    ... on EnterpriseUserAccount {{
                      login
                      name
                      user {{
                        {email_fragments}
                      }}
                    }}
                    ... on User {{
                      login
                      name
                      {email_fragments}
                    }}
                  }}
                  pageInfo {{ hasNextPage endCursor }}
                  totalCount
                }}
              }}
            }}
            """

    def get_org_logins(self, ses: requests.Session | None = None) -> list[str]:
        ses = ses or self.ses_ent
        ORG_QUERY = """
        query GetEnterpriseOrgs($slug: String!, $cursor: String) {
          enterprise(slug: $slug) {
            organizations(first: 100, after: $cursor) {
              nodes { login }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
        """
        cursor = None
        logins = []
        while True:
            response = ses.post(
                GRAPHQL_URL,
                json={"query": ORG_QUERY, "variables": {"slug": self.enterprise, "cursor": cursor}},
            )
            response.raise_for_status()
            data = response.json()
            if "errors" in data:
                raise RuntimeError(f"GraphQL errors: {data['errors']}")
            orgs = data["data"]["enterprise"]["organizations"]
            logins.extend(o["login"] for o in orgs["nodes"])
            if not orgs["pageInfo"]["hasNextPage"]:
                break
            cursor = orgs["pageInfo"]["endCursor"]
        return logins

    def list_enterprise_members_with_orgs(self, ses: requests.Session | None = None) -> list[dict]:
        """Enterprise members as ``[{"login", "name", "orgs"}]``, ``orgs`` being their enterprise organizations.

        Reads no email fields, so it works with the SSO-authorized user session.
        """
        ses = ses or self.ses_usr
        enterprise_orgs = {o.lower() for o in self.get_org_logins(ses)}
        query = """
        query($slug: String!, $cursor: String) {
          enterprise(slug: $slug) {
            members(first: 100, after: $cursor) {
              nodes {
                ... on EnterpriseUserAccount {
                  login
                  name
                  user { organizations(first: 100) { nodes { login } } }
                }
              }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
        """
        members, cursor = [], None
        while True:
            page = self._graphql(ses, query, {"slug": self.enterprise, "cursor": cursor})["enterprise"]["members"]
            for node in page["nodes"]:
                if not node or not node.get("login"):
                    continue
                orgs = [o["login"] for o in ((node.get("user") or {}).get("organizations") or {}).get("nodes", [])
                        if o and o["login"].lower() in enterprise_orgs]
                members.append({"login": node["login"], "name": node.get("name") or "", "orgs": orgs})
            if not page["pageInfo"]["hasNextPage"]:
                return members
            cursor = page["pageInfo"]["endCursor"]

    def extract_verified_emails(self, node: dict, num_orgs: int) -> list[str]:
        """Collect and deduplicate verified domain emails across all org aliases."""
        all_emails = []
        for i in range(num_orgs):
            all_emails.extend(node.get(f"org_{i}") or [])
        return list(dict.fromkeys(all_emails))  # deduplicate, preserve order

    def list_enterprise_members(self, ses: requests.Session | None = None) -> list[dict]:
        """Enterprise members with their verified-domain emails across all of the enterprise's organizations."""
        ses = ses or self.ses_ent
        org_logins = self.get_org_logins(ses)
        if not org_logins:
            raise RuntimeError("No organizations found in enterprise.")

        query = self.build_member_query(org_logins)
        cursor = None
        all_members = []

        while True:
            response = ses.post(
                GRAPHQL_URL,
                json={"query": query, "variables": {"slug": self.enterprise, "cursor": cursor}},
            )
            response.raise_for_status()
            data = response.json()
            if "errors" in data:
                raise RuntimeError(f"GraphQL errors: {data['errors']}")

            members_data = data["data"]["enterprise"]["members"]
            for node in members_data["nodes"]:
                # For EnterpriseUserAccount, emails are on the nested user object
                email_source = (node.get("user") or node)
                verified_emails = self.extract_verified_emails(email_source, len(org_logins))
                all_members.append({
                    "login": node["login"],
                    "name": node.get("name") or "",
                    "verified_emails": verified_emails,
                })

            if not members_data["pageInfo"]["hasNextPage"]:
                break
            cursor = members_data["pageInfo"]["endCursor"]

        return all_members

    def _graphql(self, ses: requests.Session, query: str, variables: dict) -> dict:
        response = ses.post(GRAPHQL_URL, json={"query": query, "variables": variables})
        response.raise_for_status()
        data = response.json()
        if "errors" in data:
            raise RuntimeError(f"GraphQL errors: {data['errors']}")
        return data["data"]

    def get_verified_emails(self, logins: list[str], ses: requests.Session | None = None,
                            progress=None) -> dict[str, list[str]]:
        """Map lowercased login -> verified-domain emails (across all organizations) for just the given users.

        ``progress(message, done, total)``, if given, is called after each batch of users.
        """
        ses = ses or self.ses_usr
        org_logins = self.get_org_logins(ses)
        emails: dict[str, list[str]] = {}
        batch_size = 25
        for start in range(0, len(logins), batch_size):
            batch = logins[start:start + batch_size]
            # Values go through variables (never interpolated); only org logins from GitHub are inlined
            org_fields = "\n".join(f'org_{i}: organizationVerifiedDomainEmails(login: "{org}")'
                                   for i, org in enumerate(org_logins))
            declarations = ", ".join(f"$l{i}: String!" for i in range(len(batch)))
            fields = "\n".join(f"u{i}: user(login: $l{i}) {{ login {org_fields} }}" for i in range(len(batch)))
            data = self._graphql(ses, f"query({declarations}) {{ {fields} }}",
                                 {f"l{i}": login for i, login in enumerate(batch)})
            for i, login in enumerate(batch):
                user = data.get(f"u{i}") or {}
                emails[login.lower()] = self.extract_verified_emails(user, len(org_logins))
            if progress:
                progress("Reading the verified emails of the members", min(start + batch_size, len(logins)), len(logins))
        return emails

    def get_ent_team_members_by_prefix(self, prefix: str, ses: requests.Session | None = None,
                                       progress=None) -> list[dict]:
        """Members of every enterprise team whose slug starts with ``prefix`` (case-insensitive, ``ent:`` optional).

        Returns ``[{"login", "team", "emails"}]`` with one entry per user per matching team.
        Only the matching teams' members, and only those members' emails, are fetched.
        ``progress(message, done, total)``, if given, reports the team and email phases.
        """
        ses = ses or self.ses_usr
        rows = self._ent_team_member_rows(prefix, ses, progress)
        emails = self.get_verified_emails(sorted({r["login"] for r in rows}), ses, progress)
        for row in rows:
            row["emails"] = emails.get(row["login"].lower(), [])
        return rows

    def _ent_team_member_rows(self, prefix: str, ses: requests.Session, progress=None) -> list[dict]:
        """``[{"login", "team"}]``, one per user per enterprise team whose slug starts with ``prefix``."""
        prefix = prefix.lower().removeprefix("ent:")
        teams_query = """
        query($slug: String!, $cursor: String) {
          enterprise(slug: $slug) {
            enterpriseTeams(first: 100, after: $cursor) {
              nodes { slug }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
        """
        members_query = """
        query($slug: String!, $team: String!, $cursor: String) {
          enterprise(slug: $slug) {
            enterpriseTeam(slug: $team) {
              enterpriseTeamMembers(first: 100, after: $cursor) {
                nodes { login }
                pageInfo { hasNextPage endCursor }
              }
            }
          }
        }
        """

        if progress:
            progress("Listing the enterprise teams", 0, 0)
        matching, cursor = [], None
        while True:
            teams = self._graphql(ses, teams_query, {"slug": self.enterprise, "cursor": cursor}
                                  )["enterprise"]["enterpriseTeams"]
            matching.extend(t["slug"] for t in teams["nodes"] if t["slug"].lower().removeprefix("ent:").startswith(prefix))
            if not teams["pageInfo"]["hasNextPage"]:
                break
            cursor = teams["pageInfo"]["endCursor"]

        rows = []
        for done, slug in enumerate(sorted(matching)):
            if progress:
                progress("Reading the members of each team", done, len(matching))
            cursor = None
            while True:
                members = self._graphql(ses, members_query, {"slug": self.enterprise, "team": slug, "cursor": cursor}
                                        )["enterprise"]["enterpriseTeam"]["enterpriseTeamMembers"]
                rows.extend({"login": m["login"], "team": slug.removeprefix("ent:")}
                            for m in members["nodes"] if m and m.get("login"))
                if not members["pageInfo"]["hasNextPage"]:
                    break
                cursor = members["pageInfo"]["endCursor"]
        return rows
    def get_members_without_email(self, progress=None) -> list[dict]:
        """Enterprise members with no verified email on GitHub and none recorded in the database.

        Returns ``[{"login", "teams"}]`` sorted by login; these are the blanks of ``onboard github members``.
        Users whose email the database already has are not looked up on GitHub, which saves most of the work.
        ``progress(message, done, total)``, if given, is called while the data is read.
        """
        ses = self.ses_usr
        teams_by_login: dict[str, dict] = {}
        for row in self._ent_team_member_rows("", ses, progress):
            entry = teams_by_login.setdefault(row["login"].lower(), {"login": row["login"], "teams": []})
            entry["teams"].append(row["team"])

        recorded = {p.data["username"].lower() for p in find_provisions_by_username(
                        "github", [e["login"] for e in teams_by_login.values()])
                    if p.data.get("email") and p.data.get("username")}
        candidates = [e for key, e in teams_by_login.items() if key not in recorded]
        emails = self.get_verified_emails([e["login"] for e in candidates], ses, progress)
        return sorted(({"login": e["login"], "teams": sorted(e["teams"])} for e in candidates
                       if not emails.get(e["login"].lower())), key=lambda e: e["login"].lower())

    # GitHub answers 502 to a team listing that asks for too much at once (100 teams x 100 members did); 20 x 50 is safe
    ENT_TEAMS_PER_PAGE = 20
    ENT_MEMBERS_PER_TEAM = 50

    def get_ent_team_logins(self, ses: requests.Session | None = None) -> dict[str, list[str]]:
        """Map lowercased login -> enterprise team slugs (without the ``ent:`` prefix), via GraphQL."""
        ses = ses or self.ses_ent
        teams_query = """
        query($slug: String!, $cursor: String, $teams: Int!, $members: Int!) {
          enterprise(slug: $slug) {
            enterpriseTeams(first: $teams, after: $cursor) {
              nodes {
                slug
                enterpriseTeamMembers(first: $members) {
                  nodes { login }
                  pageInfo { hasNextPage endCursor }
                }
              }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
        """
        # Only needed for teams with more members than fit in the first request
        members_query = """
        query($slug: String!, $team: String!, $cursor: String, $members: Int!) {
          enterprise(slug: $slug) {
            enterpriseTeam(slug: $team) {
              enterpriseTeamMembers(first: $members, after: $cursor) {
                nodes { login }
                pageInfo { hasNextPage endCursor }
              }
            }
          }
        }
        """

        def run(query: str, variables: dict) -> dict:
            for attempt in range(3):
                response = ses.post(GRAPHQL_URL, json={"query": query, "variables": variables})
                if response.status_code not in (502, 503, 504) or attempt == 2:
                    break
                time.sleep(2 * (attempt + 1))
            response.raise_for_status()
            data = response.json()
            if "errors" in data:
                raise RuntimeError(f"GraphQL errors: {data['errors']}")
            return data["data"]["enterprise"]

        teams_by_login: dict[str, list[str]] = {}

        def add(slug: str, nodes: list[dict]) -> None:
            for node in nodes:
                if node and node.get("login"):
                    teams_by_login.setdefault(node["login"].lower(), []).append(slug.removeprefix("ent:"))

        cursor = None
        while True:
            teams = run(teams_query, {"slug": self.enterprise, "cursor": cursor, "teams": self.ENT_TEAMS_PER_PAGE,
                                      "members": self.ENT_MEMBERS_PER_TEAM})["enterpriseTeams"]
            for team in teams["nodes"]:
                slug, members = team["slug"], team["enterpriseTeamMembers"]
                add(slug, members["nodes"])
                while members["pageInfo"]["hasNextPage"]:
                    members = run(members_query, {"slug": self.enterprise, "team": slug,
                                                  "cursor": members["pageInfo"]["endCursor"], "members": 100}
                                  )["enterpriseTeam"]["enterpriseTeamMembers"]
                    add(slug, members["nodes"])
            if not teams["pageInfo"]["hasNextPage"]:
                return teams_by_login
            cursor = teams["pageInfo"]["endCursor"]

    @staticmethod
    def _ent_slug(team_name: str) -> str:
        return 'ent:' + team_name.removeprefix('ent:')

    def add_users_to_ent_team(self, team_name: str, usernames: list[str]) -> list[dict]:
        result = self.ses_ent.post(
            f"https://api.github.com/enterprises/{self.enterprise}/teams/{self._ent_slug(team_name)}"
            f"/memberships/add",
            json={'usernames': usernames}
        )
        return result.json()

    def remove_users_from_ent_team(self, team_name: str, usernames: list[str]) -> None:
        """Remove users from an enterprise team; raises ``requests.HTTPError`` on failure."""
        result = self.ses_ent.post(
            f"https://api.github.com/enterprises/{self.enterprise}/teams/{self._ent_slug(team_name)}"
            f"/memberships/remove",
            json={'usernames': usernames}
        )
        result.raise_for_status()

    def rename_ent_team(self, team_name: str, new_name: str) -> dict:
        """Rename an enterprise team (its slug follows the name); raises ``requests.HTTPError`` on failure."""
        result = self.ses_ent.patch(
            f"https://api.github.com/enterprises/{self.enterprise}/teams/{self._ent_slug(team_name)}",
            json={'name': new_name}
        )
        result.raise_for_status()
        return result.json()

    def fill_enterprise_id(self) -> None:
        get_enterprise_id_query = """
        query GetEnterpriseId($slug: String!) {
          enterprise(slug: $slug) {
            id
          }
        }
        """

        response = self.ses_ent.post(
            GRAPHQL_URL,
            json={"query": get_enterprise_id_query, "variables": {"slug": self.enterprise}},
        )
        response.raise_for_status()
        data = response.json()
        if "errors" in data:
            raise RuntimeError(f"GraphQL errors: {data['errors']}")
        self.enterprise_id = data["data"]["enterprise"]["id"]

    def _run_invite_mutation(self, input_fields: dict) -> dict:
        invite_mutation = """
        mutation InviteEnterpriseMember($input: InviteEnterpriseMemberInput!) {
          inviteEnterpriseMember(input: $input) {
            clientMutationId
            invitation {
              id
              createdAt
              email
              invitee { login }
              inviter { login }
            }
          }
        }
        """

        input_fields["enterpriseId"] = self.enterprise_id
        response = self.ses_ent.post(
            GRAPHQL_URL,
            json={"query": invite_mutation, "variables": {"input": input_fields}},
        )
        response.raise_for_status()
        data = response.json()
        if "errors" in data:
            raise RuntimeError(f"GraphQL errors: {data['errors']}")
        return data["data"]["inviteEnterpriseMember"]["invitation"]

    def invite_by_username(self, username: str) -> dict:
        if self.enterprise_id is None:
            self.fill_enterprise_id()
        return self._run_invite_mutation({"invitee": username})

    def invite_by_email(self, email: str) -> dict:
        if self.enterprise_id is None:
            self.fill_enterprise_id()
        return self._run_invite_mutation({"email": email})

    def remove_enterprise_member(self, username: str) -> None:
        """Remove a user from the whole enterprise (and so from every organization and team in it)."""
        if self.enterprise_id is None:
            self.fill_enterprise_id()
        mutation = """
        mutation RemoveEnterpriseMember($input: RemoveEnterpriseMemberInput!) {
          removeEnterpriseMember(input: $input) {
            clientMutationId
          }
        }
        """
        user_id = self.get_user_details(username)['node_id']
        self._graphql(self.ses_ent, mutation, {"input": {"enterpriseId": self.enterprise_id, "userId": user_id}})

    @staticmethod
    def _email_assigned(account, data: dict, username: str, team: str) -> None:
        """Second onboarding email: the invitation was accepted and the user is in the team. Best effort.

        Copies the requester and approver stored with the provision when the request was onboarded.
        """
        try:
            from backend.messaging.email_texts import system_names
            from backend.messaging.onboard_text import email_context
            from backend.messaging.outcome_mail import send_notice
            outcome = {'resource': 'github', 'label': 'GitHub', 'message': f"{username} added to {team}",
                       'status': 'done', 'kind': 'assigned', 'details': {'username': username, 'team': team}}
            email = data.get('email') or account.primary_email
            context = email_context([outcome], system_names(), email, account.name or email)
            send_notice(account, context, [data.get('requested_by_email'), data.get('approved_by_email')])
        except Exception as e:
            logger.warning(f"Could not send the assignment email for {username}: {e!r}")

    def check_github_invitations(self) -> Dict[str, Any]:
        """Check pending GitHub invitations and auto-assign accepted users.

        Returns a dict with summary of actions taken:
        {
            'total_pending': int,
            'accepted_and_assigned': List[str],  # list of usernames
            'expired': List[str],  # invitations that expired (provision marked 'expired')
            'failed': List[{username: str, error: str}],
            'errors': List[str],
        }
        """
        results = {
            'total_pending': 0,
            'accepted_and_assigned': [],
            'expired': [],
            'failed': [],
            'errors': [],
        }

        try:
            # Get all pending GitHub invitations
            pending = get_pending_provisions('github', 'invited')
            results['total_pending'] = len(pending)
            if not pending:
                logger.debug("No pending GitHub invitations to check")
                return results

            pending_invitation_usernames = {u.lower() for u in self.get_pending_invitations_usernames()}
            to_check = [p.data.get('username') for p in pending
                        if p.data.get('username') and p.data['username'].lower() not in pending_invitation_usernames]
            all_user_logins = self.enterprise_member_logins(to_check) if to_check else set()

            logger.info(f"Checking {len(pending)} pending GitHub invitations")
            for provision in pending:
                try:
                    # Load account metadata
                    account = get_account(provision.account_id)
                    if not account:
                        results['failed'].append({
                            'username': provision.data.get('username', 'unknown'),
                            'error': 'Account not found',
                        })
                        continue

                    username = provision.data.get('username')
                    team = provision.data.get('team')
                    if not username or not team:
                        results['failed'].append({
                            'username': username or 'unknown',
                            'error': 'Missing username or team in provision data',
                        })
                        continue

                    # Check GitHub invitation status
                    if username.lower() in pending_invitation_usernames:
                        logger.debug(f"Invitation for {username} is still pending")
                        continue  # Invitation not yet accepted


                    if username.lower() not in all_user_logins:
                        created = provision.created_at
                        if created.tzinfo is None:
                            created = created.replace(tzinfo=datetime.timezone.utc)
                        age = datetime.datetime.now(tz=datetime.timezone.utc) - created
                        if age < datetime.timedelta(days=self.invitation_expiry_days):
                            logger.warning(f"User {username} not found in GitHub enterprise (yet)")
                            continue
                        provision.data['expired_at'] = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
                        set_provision_status(provision.account_id, 'github', 'expired', provision.data,
                                             created_at=provision.created_at)
                        results['expired'].append(username)
                        logger.warning(f"Invitation for {username} expired")
                        notify(f":hourglass: GitHub invitation for *{username}* ({provision.data.get('email', 'no email')}) "
                               f"has expired after {age.days} days. Team: {team}.")
                        continue

                    logger.debug(f"Invitation for {username} has been accepted")

                    # Assign user to team
                    try:
                        self.add_users_to_ent_team(team, [username])
                        now = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
                        provision.data['accepted_at'] = now
                        provision.data['assigned_at'] = now
                        set_provision_status(provision.account_id, 'github', 'active', provision.data)
                        results['accepted_and_assigned'].append(username)
                        logger.info(f"Auto-assigned {username} to GitHub team {team}")
                        notify(f":white_check_mark: *{username}* accepted the GitHub invitation "
                               f"and was added to team {team}.")
                        self._email_assigned(account, provision.data, username, team)
                    except Exception as e:
                        logger.exception(f"Failed to assign {username} to team {team}: {e}")
                        results['failed'].append({'username': username, 'error': str(e)})
                        notify(f":warning: *{username}* accepted the GitHub invitation but could not be "
                               f"added to team {team}: {e}")
                except Exception as e:
                    logger.exception(
                        f"Error checking invitation for {provision.data.get('username', 'unknown')}: {e}"
                    )
                    results['errors'].append(str(e))
        except Exception as e:
            logger.exception("Unexpected error during GitHub invitation check")
            results['errors'].append(f"Unexpected error: {str(e)}")

        logger.info(
            f"GitHub invitation check complete: "
            f"{len(results['accepted_and_assigned'])} assigned, "
            f"{len(results['failed'])} failed, {len(results['errors'])} errors"
        )
        return results

    @staticmethod
    def build_team_connections(teams: Iterable[dict]) -> tuple[dict, str, set]:
        """Reconstruct the parent -> children path map from a flat list of team dicts.

        Returns ``(connections, root_item, slug_set)`` where:

        * ``connections`` maps a node path (dash-joined prefix, or the sentinel
          root item) to the sorted list of its immediate child node paths.
        * ``root_item`` is the path of the single top-level node if there is
          exactly one, otherwise the synthetic label ``'GitHub'`` grouping every
          top-level node.
        * ``slug_set`` is the set of node paths that are real, assignable team
          slugs (as opposed to synthetic intermediate groupings).
        """
        slugs = [team['slug'].removeprefix('ent:') for team in teams]
        slug_set = set(slugs)
        connections: dict = {}
        all_nodes = set()

        for slug in slugs:
            parts = slug.split('-')
            for i in range(1, len(parts) + 1):
                all_nodes.add('-'.join(parts[:i]))

        for node in all_nodes:
            parts = node.split('-')
            parent = 'root' if len(parts) == 1 else '-'.join(parts[:-1])
            connections.setdefault(parent, []).append(node)

        for key in connections:
            connections[key] = sorted(connections[key], key=str.lower)

        if len(connections.get('root', [])) == 1:
            root_item = connections['root'][0]
            connections.pop('root')
        else:
            root_item = 'GitHub'
            connections[root_item] = connections.pop('root', [])

        return connections, root_item, slug_set

    def build_team_tree(self, teams: Optional[Iterable[dict]] = None) -> dict:
        """Build a nested ``{'label', 'value', 'children'}`` tree for the web UI.

        ``value`` is the assignable team slug (the same string ``onboard github``
        expects) if the node is a real team, or ``None`` if it's just a grouping
        node with no corresponding team.
        """
        if teams is None:
            teams = self.get_ent_teams()

        connections, root_item, slug_set = self.build_team_connections(teams)

        def make_node(node_path: str) -> dict:
            return {
                'label': node_path,
                'value': node_path if node_path in slug_set else None,
                'children': [make_node(child) for child in connections.get(node_path, [])],
            }

        return make_node(root_item)

    @staticmethod
    def flatten_team_tree(tree: dict) -> list:
        """Flatten a ``build_team_tree`` result into a depth-ordered list of
        ``{'value', 'label', 'depth'}`` dicts, one per real (assignable) team,
        suitable for a ``<select>``/``<option>`` list where indentation
        conveys the hierarchy that the nested tree widget shows visually."""
        options = []

        def visit(node: dict, depth: int) -> None:
            if node.get('value'):
                options.append({'value': node['value'], 'label': node['label'], 'depth': depth})
            for child in node.get('children', []):
                visit(child, depth + 1)

        visit(tree, 0)
        return options
