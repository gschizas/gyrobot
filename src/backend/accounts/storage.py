"""Account storage layer for PostgreSQL persistence.

Handles CRUD operations for accounts and their provisioning state across resources.
Uses DATABASE_URL environment variable for database connection.
"""
import os
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID

from sqlalchemy import func, select, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session

from backend.accounts import Account, Provision
from backend.database import get_engine
from backend.models.accounts import AccountHistoryRow, AccountRow, MembershipRow, ProvisionHistoryRow, ProvisionRow, \
    RoleRow
from backend.teams.team_mapping import is_under

if 'DATABASE_URL' not in os.environ:
    raise ImportError('DATABASE_URL not found in environment')

# Provision statuses meaning the resource is held or an invitation is outstanding
LIVE_STATUSES = ('pending', 'invited', 'accepted', 'active')
# GitHub provisions that can be invited again (`onboard github reinvite`)
REINVITABLE_STATUSES = ('expired', 'cancelled', 'failed')


def _session() -> Session:
    return Session(get_engine())


def _to_account(row: AccountRow) -> Account:
    return Account(id=row.id, name=row.name, primary_email=row.primary_email, team=row.team,
                   created_at=row.created_at, updated_at=row.updated_at, metadata=row.metadata_ or {})


def _to_provision(row: ProvisionRow) -> Provision:
    return Provision(id=row.id, account_id=row.account_id, resource=row.resource, status=row.status,
                     data=row.data or {}, created_at=row.created_at, updated_at=row.updated_at)


def _record_account_history(session: Session, account: Account) -> None:
    session.add(AccountHistoryRow(account_id=account.id, name=account.name, primary_email=account.primary_email,
                                  team=account.team, metadata_=account.metadata))

def get_account(account_id: UUID) -> Optional[Account]:
    """Retrieve account by ID."""
    with _session() as session:
        row = session.get(AccountRow, account_id)
        return _to_account(row) if row else None


def get_account_by_email(email: str) -> Optional[Account]:
    """Retrieve account by primary email (case-insensitive; the oldest account wins if several differ only in case)."""
    with _session() as session:
        row = session.scalars(select(AccountRow).where(func.lower(AccountRow.primary_email) == email.strip().lower())
                              .order_by(AccountRow.created_at)).first()
        return _to_account(row) if row else None


def find_account_by_any_email(email: str) -> Optional[Account]:
    """Retrieve account by primary email, or by one of its ``additional_emails`` (stored lowercase)."""
    if account := get_account_by_email(email):
        return account
    with _session() as session:
        row = session.scalars(select(AccountRow).where(
            AccountRow.metadata_.contains({'additional_emails': [email.lower()]}))).first()
        return _to_account(row) if row else None


def find_accounts_by_name(name: str) -> List[Account]:
    """Accounts whose name equals ``name``, ignoring case."""
    with _session() as session:
        rows = session.scalars(select(AccountRow).where(func.lower(AccountRow.name) == name.strip().lower()))
        return [_to_account(row) for row in rows]


def get_all_accounts() -> List[Account]:
    """Every account, oldest first."""
    with _session() as session:
        return [_to_account(row) for row in session.scalars(select(AccountRow).order_by(AccountRow.created_at))]


def find_accounts_by_login(login: str) -> List[Account]:
    """Accounts with an email (primary or additional) whose part before the ``@`` equals ``login``, ignoring case."""
    login = login.strip().lower()
    if not login:
        return []

    def has_login(email: str) -> bool:
        return email.rsplit('@', 1)[0].lower() == login

    return [a for a in get_all_accounts()
            if has_login(a.primary_email or '') or any(has_login(e) for e in a.metadata.get('additional_emails', []))]


def search_accounts(text: str, limit: int = 20) -> List[Account]:
    """Accounts whose name or primary email contains ``text`` (case-insensitive), ordered by name."""
    pattern = '%' + text.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    with _session() as session:
        rows = session.scalars(select(AccountRow).where(
            AccountRow.name.ilike(pattern, escape='\\') | AccountRow.primary_email.ilike(pattern, escape='\\'))
            .order_by(func.lower(AccountRow.name), AccountRow.primary_email).limit(limit))
        return [_to_account(row) for row in rows]


def add_additional_email(account_id: UUID, email: str) -> Optional[Account]:
    """Record ``email`` as another address of the account (``metadata['additional_emails']``)."""
    account = get_account(account_id)
    if account is None:
        return None
    emails = list(account.metadata.get('additional_emails', []))
    if email.lower() in {e.lower() for e in emails}:
        return account
    return update_account(account_id, metadata={**account.metadata, 'additional_emails': [*emails, email.lower()]})


def create_account(name: Optional[str], primary_email: str, team: Optional[str] = None, **metadata) -> Account:
    """Create a new account. Returns the created Account."""
    account = Account(name=name, primary_email=primary_email, team=team, metadata=metadata)
    with _session() as session, session.begin():
        session.add(AccountRow(id=account.id, name=account.name, primary_email=account.primary_email,
                               team=account.team, created_at=account.created_at, updated_at=account.updated_at,
                               metadata_=account.metadata))
        session.flush()  # the history row has a foreign key to the account
        _record_account_history(session, account)
    return account


def get_or_create_account(primary_email: str, name: Optional[str] = None, team: Optional[str] = None,
                          **metadata) -> Account:
    """Get account by email, or create it if it doesn't exist.

    ``team`` is only recorded when the account has none yet; changing it is what ``onboard move`` is for.
    """
    existing = get_account_by_email(primary_email)
    if existing:
        if team and not existing.team:
            return update_account(existing.id, team=team) or existing
        return existing
    return create_account(name, primary_email, team=team, **metadata)


def update_account(account_id: UUID, **updates) -> Optional[Account]:
    """Update account name, team or metadata. Returns updated Account or None if not found."""
    with _session() as session, session.begin():
        row = session.get(AccountRow, account_id)
        if not row:
            return None
        if 'name' in updates:
            row.name = updates['name']
        if 'team' in updates:
            row.team = updates['team']
        if 'metadata' in updates:
            row.metadata_ = updates['metadata']
        row.updated_at = datetime.now(timezone.utc)
        account = _to_account(row)
        _record_account_history(session, account)
    return account


def set_provision_status(account_id: UUID, resource: str, status: str, data: dict,
                         created_at=None) -> Provision:
    """Create or update provision status for an account + resource combo.

    ``created_at`` backdates the provision (used when importing pre-existing users).
    """
    provision = Provision(
        account_id=account_id,
        resource=resource,
        status=status,
        data=data,
    )
    if created_at is not None:
        provision.created_at = created_at

    with _session() as session, session.begin():
        previous = session.scalar(select(ProvisionRow.status).where(
            ProvisionRow.account_id == account_id, ProvisionRow.resource == resource))
        session.add(ProvisionHistoryRow(account_id=account_id, resource=resource, previous_status=previous,
                                        status=status, data=data))
        stmt = insert(ProvisionRow).values(
            id=provision.id, account_id=account_id, resource=resource, status=status, data=data,
            created_at=provision.created_at, updated_at=provision.updated_at)
        session.execute(stmt.on_conflict_do_update(
            constraint='account_provisions_account_id_resource_key',
            set_={'status': status, 'data': stmt.excluded.data, 'created_at': provision.created_at,
                  'updated_at': datetime.now(timezone.utc)}))
    return provision


def get_provision(account_id: UUID, resource: str) -> Optional[Provision]:
    """Retrieve provision status for account + resource."""
    with _session() as session:
        row = session.scalars(select(ProvisionRow).where(
            ProvisionRow.account_id == account_id, ProvisionRow.resource == resource)).first()
        return _to_provision(row) if row else None


def get_provision_history(account_id: UUID, resource: Optional[str] = None) -> List[dict]:
    """Audit trail of provision status changes for an account, oldest first."""
    query = select(ProvisionHistoryRow).where(ProvisionHistoryRow.account_id == account_id)
    if resource:
        query = query.where(ProvisionHistoryRow.resource == resource)
    with _session() as session:
        return [{c.key: getattr(row, c.key) for c in ProvisionHistoryRow.__table__.columns}
                for row in session.scalars(query.order_by(ProvisionHistoryRow.recorded_at, ProvisionHistoryRow.id))]


def get_last_status_times(resource: str, status: str) -> dict[UUID, datetime]:
    """When each account's ``resource`` provision last entered ``status``, from the audit trail.

    Unlike the provision row's own timestamps, these come from the database clock and survive later rewrites.
    """
    with _session() as session:
        rows = session.execute(
            select(ProvisionHistoryRow.account_id, func.max(ProvisionHistoryRow.recorded_at))
            .where(ProvisionHistoryRow.resource == resource, ProvisionHistoryRow.status == status)
            .group_by(ProvisionHistoryRow.account_id))
        return {account_id: recorded_at for account_id, recorded_at in rows}


def _provisions(*conditions) -> List[Provision]:
    with _session() as session:
        return [_to_provision(row) for row in session.scalars(
            select(ProvisionRow).where(*conditions).order_by(ProvisionRow.created_at))]


def get_pending_provisions(resource: str, status: str) -> List[Provision]:
    """Get all provisions for a resource with a specific status."""
    return _provisions(ProvisionRow.resource == resource, ProvisionRow.status == status)


def find_provisions_by_username(resource: str, usernames: List[str],
                                statuses: tuple[str, ...] | None = LIVE_STATUSES) -> List[Provision]:
    """Provisions of a resource whose stored ``username`` matches any of the given names (case-insensitive).

    By default only provisions that still hold, or are about to hold, the resource are returned
    (not ``expired``, ``failed`` or ``deprovisioned`` ones); ``statuses=None`` returns every status.
    """
    if not usernames:
        return []
    conditions = [ProvisionRow.resource == resource,
                  func.lower(ProvisionRow.data['username'].astext).in_([u.lower() for u in usernames])]
    if statuses is not None:
        conditions.append(ProvisionRow.status.in_(statuses))
    return _provisions(*conditions)


def find_provisions_by_any_username(usernames: List[str]) -> List[Provision]:
    """Provisions of any resource whose stored ``username`` is one of the given names (exact match)."""
    if not usernames:
        return []
    return _provisions(ProvisionRow.data['username'].astext.in_(usernames))


def list_reinvitable_github() -> List[dict]:
    """GitHub provisions that can be invited again, newest change first, with the person's details for display."""
    query = (select(ProvisionRow, AccountRow, MembershipRow.team, RoleRow.display_name)
             .join(AccountRow, AccountRow.id == ProvisionRow.account_id)
             .outerjoin(MembershipRow, MembershipRow.account_id == AccountRow.id)
             .outerjoin(RoleRow, RoleRow.key == MembershipRow.role_key)
             .where(ProvisionRow.resource == 'github', ProvisionRow.status.in_(REINVITABLE_STATUSES))
             .order_by(ProvisionRow.updated_at.desc(), MembershipRow.team))
    people: dict[UUID, dict] = {}
    with _session() as session:
        for provision, account, membership_team, role_name in session.execute(query):
            data = provision.data or {}
            person = people.setdefault(account.id, {
                'email': account.primary_email, 'name': account.name, 'login': data.get('username'),
                'github_id': data.get('github_id'), 'status': provision.status,
                'team': data.get('team') or account.team, 'teams': [], 'roles': [],
                'invited_at': data.get('invited_at'), 'changed': provision.updated_at})
            if membership_team and membership_team not in person['teams']:
                person['teams'].append(membership_team)
            if role_name and role_name not in person['roles']:
                person['roles'].append(role_name)
    return list(people.values())


def list_accounts_with_provisions() -> List[tuple[Account, List[Provision]]]:
    """Every account (by name) with all its provisions, whatever their status, in two queries."""
    with _session() as session:
        by_account: dict[UUID, List[Provision]] = {}
        for row in session.scalars(select(ProvisionRow).order_by(ProvisionRow.resource, ProvisionRow.created_at)):
            by_account.setdefault(row.account_id, []).append(_to_provision(row))
        accounts = session.scalars(select(AccountRow).order_by(func.lower(AccountRow.name), AccountRow.primary_email))
        return [(_to_account(a), by_account.get(a.id, [])) for a in accounts]


def list_accounts() -> List[Account]:
    """Every account, by name."""
    with _session() as session:
        rows = session.scalars(select(AccountRow).order_by(func.lower(AccountRow.name), AccountRow.primary_email))
        return [_to_account(a) for a in rows]


def get_provisions(resource: str) -> List[Provision]:
    """All provisions of a resource, whatever their status."""
    return _provisions(ProvisionRow.resource == resource)


def find_provisions_by_github_id(github_id: int, statuses: tuple[str, ...] = LIVE_STATUSES) -> List[Provision]:
    """GitHub provisions stored with the given numeric GitHub user id (survives username changes)."""
    return _provisions(ProvisionRow.resource == 'github', ProvisionRow.status.in_(statuses),
                       ProvisionRow.data['github_id'].astext == str(github_id))


def merge_provision_data(account_id: UUID, resource: str, extra: dict) -> None:
    """Add/overwrite keys in a provision's data without touching its status or created_at."""
    with _session() as session, session.begin():
        session.execute(update(ProvisionRow)
                        .where(ProvisionRow.account_id == account_id, ProvisionRow.resource == resource)
                        .values(data=ProvisionRow.data.op('||')(type_coerce(extra, JSONB)), updated_at=func.now()))


def rename_github_team(old_team: str, new_team: str) -> tuple[int, int]:
    """Rename a canonical/GitHub team on every account and GitHub provision that holds it (case-insensitive, ``ent:`` optional).

    Returns ``(accounts, provisions)`` updated. History rows are written for each change.
    """
    old = old_team.strip().lower().removeprefix('ent:')
    names = [old, 'ent:' + old]
    with _session() as session, session.begin():
        accounts = session.scalars(select(AccountRow).where(func.lower(AccountRow.team).in_(names))).all()
        for row in accounts:
            row.team = new_team
            row.updated_at = datetime.now(timezone.utc)
            _record_account_history(session, _to_account(row))
        provisions = session.scalars(select(ProvisionRow).where(
            ProvisionRow.resource == 'github',
            func.lower(ProvisionRow.data['team'].astext).in_(names))).all()
        for row in provisions:
            row.data = {**row.data, 'team': new_team}
            row.updated_at = datetime.now(timezone.utc)
            session.add(ProvisionHistoryRow(account_id=row.account_id, resource=row.resource,
                                            previous_status=row.status, status=row.status, data=row.data))
    return len(accounts), len(provisions)


def list_roles(active_only: bool = True) -> List[RoleRow]:
    """Roles ordered by display name; retired ones only when ``active_only`` is False."""
    with _session() as session:
        query = select(RoleRow).order_by(RoleRow.display_name)
        if active_only:
            query = query.where(RoleRow.active)
        rows = session.scalars(query).all()
        session.expunge_all()
        return list(rows)


def resolve_role(value: str) -> Optional[str]:
    """The key of the active role that ``value`` names (its key or display name, ignoring case), else None."""
    wanted = value.strip().lower().replace(' ', '_')
    for role in list_roles():
        if wanted in (role.key.lower(), role.display_name.lower().replace(' ', '_')):
            return role.key
    return None


def set_membership(account_id: UUID, team: str, role_key: Optional[str] = None) -> None:
    """Record that the account is in ``team``. A given ``role_key`` replaces the stored one; None leaves it as it is."""
    with _session() as session, session.begin():
        statement = insert(MembershipRow).values(account_id=account_id, team=team, role_key=role_key)
        update_values = {'updated_at': func.now()}
        if role_key is not None:
            update_values['role_key'] = role_key
        session.execute(statement.on_conflict_do_update(
            index_elements=[MembershipRow.account_id, MembershipRow.team], set_=update_values))


def set_membership_role(account_id: UUID, team: str, role_key: Optional[str]) -> None:
    """Set the person's role in ``team`` (None removes it), creating the membership if there is none."""
    with _session() as session, session.begin():
        statement = insert(MembershipRow).values(account_id=account_id, team=team, role_key=role_key)
        session.execute(statement.on_conflict_do_update(
            index_elements=[MembershipRow.account_id, MembershipRow.team],
            set_={'role_key': role_key, 'updated_at': func.now()}))


def list_team_members(team_prefix: Optional[str] = None) -> List[dict]:
    """People with their role per team, for the team ``team_prefix`` and the teams below it (all when empty).

    A person without a membership row appears under their main team (``accounts.team``) with no role, as in
    ``backend.integrations.github_directory``. Ordered by team, then name.
    """
    with _session() as session:
        members = [{'account_id': account.id, 'name': account.name or '', 'email': account.primary_email,
                    'team': membership.team, 'role_key': membership.role_key}
                   for membership, account in session.execute(
                       select(MembershipRow, AccountRow).join(AccountRow, AccountRow.id == MembershipRow.account_id))]
        with_row = {(m['account_id'], m['team']) for m in members}
        members += [{'account_id': account.id, 'name': account.name or '', 'email': account.primary_email,
                     'team': account.team, 'role_key': None}
                    for account in session.scalars(select(AccountRow).where(AccountRow.team.is_not(None)))
                    if (account.id, account.team) not in with_row]
    members = [m for m in members if is_under(m['team'], team_prefix)]
    return sorted(members, key=lambda m: (m['team'], m['name'].lower(), m['email'].lower()))


def save_role(key: str, display_name: str, is_team_admin: bool, active: bool, team_prefix: Optional[str]) -> None:
    """Create the role or replace all its settings. Roles are retired by deactivating them, never deleted."""
    with _session() as session, session.begin():
        values = {'display_name': display_name, 'is_team_admin': is_team_admin, 'active': active,
                  'team_prefix': team_prefix or None}
        session.execute(insert(RoleRow).values(key=key, **values).on_conflict_do_update(
            index_elements=[RoleRow.key], set_=values))


def role_offered(role: RoleRow, team: str) -> bool:
    """Whether the role may be given in ``team`` (roles with a ``team_prefix`` are limited to that hierarchy)."""
    return is_under(team, role.team_prefix)


def get_account_memberships(account_id: UUID) -> List[MembershipRow]:
    """The teams the account is in, with their roles."""
    with _session() as session:
        rows = session.scalars(select(MembershipRow).where(MembershipRow.account_id == account_id)
                               .order_by(MembershipRow.team)).all()
        session.expunge_all()
        return list(rows)


def get_admin_teams(account_id: UUID) -> List[str]:
    """The teams in which the account holds a role flagged ``is_team_admin``."""
    with _session() as session:
        return list(session.scalars(
            select(MembershipRow.team).join(RoleRow, RoleRow.key == MembershipRow.role_key)
            .where(MembershipRow.account_id == account_id, RoleRow.is_team_admin).order_by(MembershipRow.team)))


def get_person_teams(account_id: UUID) -> List[str]:
    """Every team of the account: its memberships plus its main team."""
    with _session() as session:
        teams = set(session.scalars(select(MembershipRow.team).where(MembershipRow.account_id == account_id)))
        main = session.scalar(select(AccountRow.team).where(AccountRow.id == account_id))
    return sorted(teams | ({main} if main else set()))


def get_account_provisions(account_id: UUID) -> List[Provision]:
    """Get all provisions for an account (across all resources)."""
    with _session() as session:
        return [_to_provision(row) for row in session.scalars(
            select(ProvisionRow).where(ProvisionRow.account_id == account_id).order_by(ProvisionRow.resource))]


def get_active_provisions(account_id: UUID) -> List[Provision]:
    """Get all active (non-deprovisioned) provisions for an account."""
    with _session() as session:
        return [_to_provision(row) for row in session.scalars(
            select(ProvisionRow)
            .where(ProvisionRow.account_id == account_id,
                   ProvisionRow.status.not_in(('deprovisioned', 'cancelled', 'expired')))
            .order_by(ProvisionRow.resource))]
