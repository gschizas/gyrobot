# Permissions

Who may run a command, and where, is stored in the PostgreSQL table `permission_rules` (`DATABASE_URL`)
and cached by each process. The schema is managed by Alembic (`uv run alembic -x env=<env-name> upgrade head`).

## Rules

A rule is identified by a **function** (`module:function`, for example `commands.onboarding.github:onboard_github`),
an **environment** (`global` or a named environment such as an OpenShift namespace) and an **access level**: `run` (who may
run the command, directly or by requesting it for approval) or `approve` (who may approve requests). A function name
ending in `*` is a wildcard covering every function with that prefix; an exact name overrides it. A rule holds:

- `users`: who may run it. `*` for everyone, a chat user id, an LDAP username, an API client id, or `@group` (a group
  edited on `/admin/permissions/groups`, or one in `data/crowd_users.yml`). A Slack member id that is linked to an
  account (active `slack` provision) also matches the account's email or login (the part before the `@`), so a rule
  naming `jdoe` lets `jdoe@example.com` in from Slack too (looked up at most once a minute; `permissions reload`
  refreshes it). The reverse (web UI login to Slack id) is not translated;
- `channels`: where it may be run. `*`, or the display name with its prefix (`#` public, lock icon private);
- `extra`: free-form JSON for rule-specific settings (for example the approval rule's notify channel).

If there is no rule for a command, it is denied.

`$webui` and `$api` are pseudo-channels for the web UI and the REST API. They are implied: a rule never needs to list
them, so `channels` only matters for chat; who may act from the web UI or API is decided by `users` alone.

## Commands

| Command | Description |
|---|---|
| `permissions reload` (aliases `perms refresh`) | Invalidates this bot process's cache so rules are re-read from the database on next use. Use after changing rules in the database or in the web UI (the web UI only refreshes its own process). |
| `permissions show <function> [environment] [access]` | Shows the users, channels and extra settings of one rule. |

Both are themselves permission-checked.

## Changing rules

- **Web UI**: `/admin/permissions` lists, filters, creates, edits and deletes rules, and shows a change history. See
  [WEB-AND-API.md](WEB-AND-API.md).
- **Seeding**: `scripts/migrate_permissions.py --to-db` loads rules from the older YAML files and creates the rule that
  gates the web page (`webapp.routers.permissions:manage`). Set the administrator's user id in the script first.
  Running it again overwrites that rule.
- **Slack ids to logins**: `scripts/convert_permission_slack_ids.py <env-name> [--apply]` replaces the Slack member ids
  in the users of every rule and group with LDAP logins (Slack id, then the account whose active `slack` provision
  lists it, then the LDAP login for that account's email; the email in the Slack workspace is not trusted). An id no
  active provision lists, or whose account email has no single LDAP match, is kept and listed with its Slack name,
  email and whether it is deactivated; an id whose Slack member is deactivated, or that only inactive provisions list,
  is removed from the rule or group.
  It previews by default, records rule changes in the history, and can be run
  again; run `permissions reload` in the chat bot afterwards. Chat users with a linked Slack account match a
  login rule anyway (see `backend/accounts/identities.py`), so converting is optional.
