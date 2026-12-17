# Onboarding and offboarding

Needs `config/github.yml`. The accounts and approval queue are stored in PostgreSQL (`DATABASE_URL`), which is not used to gate the plugin.

**Every `onboard`/`offboard` command is gated by the [approval queue](APPROVALS.md).** Issuing one checks that you
are allowed to request it, validates it, and queues a pending request. Nothing is provisioned until an approver runs
`approvals approve`. The commands below describe what happens on approval. The same functions are available from the
web UI and REST API, see [WEB-AND-API.md](WEB-AND-API.md).

Core concepts:

- **Account**: one person, identified by their primary email, with a canonical team (the GitHub enterprise team slug,
  without `ent:`). An account may carry extra addresses (`additional_emails`).
- **Provision**: one resource held by an account (`github`, `jetbrains`, `crowd`, `slack`) with a status such as
  `invited`, `active`, `expired`, `cancelled` or `deprovisioned`.
- **Team mapping** (the `team_mappings` table, edited on `/onboarding/teams`): maps a canonical team to each resource's
  own team. A mapping also covers the sub-teams under it, and several canonical teams may point at one JetBrains team.
  While the table is empty the old `config/team_mapping.yml` is read; load it once with
  `uv run python scripts/import_team_mapping.py <env-name>` (after `alembic upgrade head`, migrations 0011 and 0012). The
  names a mapping points to are one row each in `team_mapping_targets` (history in `team_mappings_history_targets`). Other
  processes pick up edits within 30 seconds.
- **Allowed email domains** (`allowed_email_domains` in `config/organization.yml`; `config/github.yml` is still read
  when the new file has no such key): the domains accepted for onboarding and offboarding.
  Comparison ignores case. Empty means no restriction.

## `onboard`

| Command | Description |
|---|---|
| `onboard github [add] <username> <email> <team> [--role <role>] [--given-name <n>] [--surname <n>]` | Invites the GitHub user to the enterprise and records the invitation. `add` is optional. `--role` is optional: a role key or display name from the `roles` table (seeded by migration `0006`), recorded with the team in `team_memberships`. Validation checks that the GitHub user exists, is not already onboarded (also under an earlier username), that the team and role exist and that the email domain is allowed. For the domains listed in `ad_check_email_domains` (`config/github.yml`) the email is also verified in the directory (the `ldap:` block of `config/crowd.yml`, see `CROWD.md`): it must exist there, and the person's name becomes the account name (`--given-name`/`--surname` override the directory's). The invitee also gets an email with the direct acceptance link. Once the invitation is accepted, the user is added to the team automatically (see `check`). |
| `onboard github check` | Checks the pending GitHub invitations: users who accepted are assigned to their team, expired invitations are marked. Not gated by approval. It also runs on a schedule. Old name: `onboard github_check`. |
| `onboard github cancel <login\|email\|invitation_id>` | Withdraws a pending invitation and marks the provision `cancelled`. Old name: `onboard github_cancel`. |
| `onboard github reinvite <email>` | Sends a new invitation to someone whose invitation `expired`, was `cancelled` or `failed`. The username, team and role come from the existing provision (the email may be any address of the account); the provision goes back to `invited` with a new invitation id, and the expiry clock restarts. The invitee gets the usual email. Refused for pending and active users, and when the GitHub user no longer exists (renamed or deleted: onboard again with the new login). Approval-gated; the web UI page "Reinvite GitHub users" lists the reinvitable people (expired, cancelled or failed invitations) with name, login, teams, roles, status and dates, can be filtered and sorted, and submits one request per ticked email. |
| `onboard github expired [team_prefix] [-x]` | Invitations that expired unaccepted, with invitation and expiry times (from the database, since GitHub no longer has them). Not gated by approval. |
| `onboard github whois <username>` | Reverse of `onboard whois`: finds the GitHub provisions (any status) for a username and shows the account each belongs to. Not gated by approval. |
| `onboard github set-email <username> <email>` | Records the email of a GitHub member the bot does not know (the blanks of `onboard github members`): creates or reuses the account and an `active` provision. The team is stored only if the user is in exactly one enterprise team. Approval-gated; the web UI page "Fill in missing emails" lists these members and submits one request per email. The page loads the list in the background with a progress display, shows 20 members per page, and can be filtered by username or team and sorted by any column in the browser; entries typed on any page are submitted together by one button. It caches the result for 30 minutes (use "Refresh from GitHub"); the cache is per process, so run the web UI with a single uvicorn worker. |
| `onboard role <email> <team> <role\|none>` | Set (or clear, with `none`) the role of a person in a canonical team; the role must be offered for that team. Approval-gated. |
| `onboard role-save <key> <name> [--team-admin] [--active/--retired] [--prefix P]` | Create or update a role definition; `--prefix` limits it to that canonical team and the teams below it. Approval-gated. |
| `onboard whois <email\|login>` | Everything stored about a person: account, provisions and status history. Without an `@`, the argument is matched against the part before the `@` of the primary and additional emails, then against GitHub usernames; several matches list the candidates and ask for the full email. Aliases `info`, `show`, `lookup`. Not gated by approval. |
| `onboard github teams [team_prefix]` | The enterprise team hierarchy as a tree, optionally only teams whose slug starts with `team_prefix` (their parents are shown too). Read-only, not gated by approval. Needs `config/github.yml`. |
| `onboard github members <team_slug> [-x]` | Members (login, email, team) of every enterprise team whose slug starts with `team_slug`. A missing GitHub email falls back to the one recorded when the bot onboarded the person. With `-x`, Excel with `team L2`/`team L3` columns. Read-only. |
| `onboard github pending-invitations [team_prefix] [-x]` | Pending invitations, with email and team when the bot sent them. Read-only. |
| `onboard jetbrains [add] <email> <team_name> [--given-name <n>] [--surname <n>]` | Assigns a free IntelliJ IDEA license to the email. `team_name` is a canonical team (resolved through the team mapping) or a JetBrains team name, slug or id. The first/last name sent with the license come from the directory (LDAP); the options override them. Validation checks that the team has a free license and that the person does not already hold one. |
| `onboard jetbrains link <email> [holder]` | Approval-gated. Records that the JetBrains license held by `holder` (default: `email`) belongs to the account with that email, without assigning or changing anything in JetBrains. The holder's email becomes another address of the account when it differs; an unknown email creates the account. The web page `/onboarding/jetbrains/unlinked` lists the license holders no account records, with a suggested account (same email, same name, or the same part before the `@`). Needs a permission rule for `commands.onboarding.jetbrains:jetbrains_link`. |
| `onboard crowd [add] <login-or-email> <team> [-g group]... [--given-name N] [--surname N]` | Creates the Crowd user from the AD entry, adds the groups of the canonical team (plus extra groups) and emails the welcome message. The name comes from AD (Title Case) unless `--given-name`/`--surname` are given, and becomes the account name. Also `onboard crowd lookup`, `onboard crowd groups` and `onboard crowd teams` (the group tree). See [CROWD.md](CROWD.md). |
| `onboard slack [add] <email> <member_id...>` | Links Slack member ids to the account of `email`, so `offboard` can find every Slack sign-in of a person (corporate address, outsourcer address, or both). Ids may be `U123`, `@U123` or a Slack mention. Each id is looked up in Slack (`users.info`) and its sign-in email is recorded as an additional email of the account; ids that cannot be resolved are still linked. Repeating the command merges ids, it never replaces them. Approval-gated; needs `SLACK_BOT_TOKEN` with the `users:read` and `users:read.email` scopes. |
| `onboard slack remove <email> <member_id...>` | Unlinks ids; the slack provision becomes `removed` when none are left. Approval-gated. |
| `onboard move <email> <team>` | Moves a person to another canonical team on every resource they hold, using the team mapping for each resource. The account's team is updated only if every resource succeeded, so a failed move can simply be run again. |

## Seeding Slack ids

Both scripts preview by default and write only with `--apply`; `--resolve` also looks every id up in Slack to record
its sign-in email (needs `SLACK_BOT_TOKEN`). Run them from the repository root with the instance name:

```powershell
uv run python scripts/import_crowd_slack_ids.py <env-name>
uv run python scripts/import_permission_slack_ids.py <env-name>
```

- `import_crowd_slack_ids.py` reads the plain `slack-user-id` attribute of the active Crowd users and links it to the
  account with the same email. Users without an account are skipped: run `import_crowd_users.py` first.
- `import_permission_slack_ids.py` reads the `{slack id: name}` comments stored with the permission rules
  (`permission_rules.extra`). A name without spaces is taken as the local part of an email and tried with every domain
  in `allowed_email_domains`; a name with spaces is compared with the account names. Unmatched ids are listed.
- `list_unlinked_slack_members.py` is the script version of `/onboarding/slack/unlinked`: it writes the Slack members no
  account knows to a `;`-separated CSV (`-o FILE`, `--active-only`), with a `domain` and an `own_domain` column. It
  changes nothing.

## Onboarding emails

Texts are translated (see [LOCALIZATION.md](LOCALIZATION.md)) and use the system names from `names:` in
`config/email_texts.yml`.

- **Request notice** (`onboard github|crowd|jetbrains|slack`): sent to the configured recipients when the request is
  queued, with the requester in cc ("Submitted by: ...").
- **Outcome notice**: sent when the request is approved and run, listing what was done and what failed. Cc: the
  requester and the approver.
- **GitHub, second email**: when the invitation is accepted and the user is added to the team, a further notice is
  sent (cc requester and approver, stored in the provision data).

## `offboard <email> [--only-github] [--only-crowd] [--only-jetbrains] [--only-slack]`

Removes everything the account holds and deactivates Slack. The `--only-*` flags (combinable) limit it to the chosen
resources, e.g. `bot offboard jdoe@example.com --only-github`; the others are left untouched. The web UI has tick
boxes for them and the REST API an `only` list (`["github", "slack"]`).

- every live provision is deprovisioned through its provider (GitHub removal, JetBrains license revoke, Crowd entry);
- Slack is attempted (unless excluded by `--only-*`), using every email and member id known for the person (the account's additional emails
  and the sign-in emails of the linked Slack ids included). A free Slack workspace has no deactivation API, so
  this is semi-automatic: every account found is reported with the workspace admin link, an administrator
  deactivates them by hand, and the notice email says so. The person's `slack` provision stays active, with the
  request time and requester recorded, until a later `offboard` (or `onboard slack pending`) finds every account
  deactivated. A person without a `slack` provision (no linked ids) gets one created at that moment, so they are
  tracked too (this only applies to offboards done after that change);
- `onboard slack pending [-x]` (and the web page `/onboarding/slack/pending`) lists the people whose Slack accounts
  still have to be deactivated, asking Slack again each time; those done are closed and dropped from the list;
- only resources removed successfully are marked `deprovisioned`. A failure stays live, so the command can be re-run
  after fixing the cause. JetBrains refuses to revoke a license in the first 30 days after it was assigned, so that
  case is reported as failed.

The command looks the account up by its primary email. When it is done, the per-resource result is emailed to the
recipients in `config/email.yml` and to the person's manager (see the manager notes in [CROWD.md](CROWD.md); set
`notify_managers: false` in `config/email.yml` to stop emailing managers, the default is `true`), with the
requester and the approver in copy. The text is localized (see [LOCALIZATION.md](LOCALIZATION.md)).

The "request queued" email of every gated command copies the requester. The requester's email is stored with the
request in `approval_requests.meta` (migration 0010; `backend/accounts/requester.py`): Slack users through the account whose
`slack` provision lists their member id (else their Slack profile), web users through the directory. API clients have
no email, so nobody is copied for them.

## `jetbrains` (read-only)

Needs `JETBRAINS_TOKEN` and `JETBRAINS_CUSTOMER_CODE`. There are no invitations in JetBrains: a license is assigned
directly.

| Command | Description |
|---|---|
| `jetbrains teams` | The teams the token manages: id, name and slug. The slug is our own convention (the name before `(`, lower case, spaces as dashes), since JetBrains has only an id and a name. |
| `jetbrains members [team] [-x]` | The licenses of a team (name, slug or id), or of all teams, with status (`free`, `assigned`, `suspended`), holder, license id and expiry. |

## Maintenance scripts

Run from the repository root with `uv run python scripts/<name>.py <env-name>`. They preview by default.

| Script | Description |
|---|---|
| `backfill_jetbrains.py` | Records existing JetBrains licenses as `active` provisions. `--apply` writes. `--map CSV` links licenses held by outside-domain emails to accounts. `--write-email-map FILE` and `--write-team-map FILE` write blank templates to fill in. `--report-misplaced CSV` lists people whose canonical team maps to a different JetBrains team than the one they hold. |
| `backfill_github_ids.py` | Fills in the GitHub user ids of existing GitHub provisions. |
| `migrate_permissions.py` | Seeds `permission_rules` from the old YAML files (`--to-db`). |
