# TODO

## Notifications for the Web UI / REST API

`backend.messaging.notifications.notify()` currently only reaches the chat platform
(Slack/Mattermost), through the sender registered in `__main__.py`
(`chat.get_notification_sender`). Background events such as GitHub invitation
accepted/expired are not visible in the web UI or API. Options:

- Persist notifications in a table (e.g. `notifications`: id, created_at, text, read)
  from `notify()`, and show them on the web dashboard (and a `GET /api/notifications` endpoint).
- Support multiple senders in `backend.messaging.notifications` (chat, webhook, email via
  `backend.messaging.email_logging`) instead of a single one.
- Add a webhook callback URL per OAuth2 client in `config/oauth2_clients.yml` so API
  consumers get pushed events.
- Note: the web app can run in a separate process from the bot, so an in-memory
  sender isn't enough; the database is the shared channel.

## Simplifying the permission flow

Ideas to make permissions less laborious. 2 and 4 are done first, one commit each.

1. **DONE** Wildcard rules: a rule named `commands.onboarding.*` covers every function starting with that prefix (same
   role and environment); the longest matching wildcard wins and an exact name always overrides it.
2. **DONE** Groups instead of user lists: `/admin/permissions/groups` edits the `permission_groups` table (Slack ids,
   LDAP usernames, API client ids); rules reference a group as `@name` (the old `data/crowd_users.yml` groups still work).
3. **DONE** No channels for the web UI and API: `$webui` and `$api` are implied (`permissions.channel_allowed`), so only
   chat rules need channels.
4. **DONE** One source of truth for capabilities: `can(request, '<function name>')` resolves the function and role
   from `permissions.KNOWN_RULES`; the duplicate `CAPABILITIES` list is gone.
5. **DONE** Fewer roles: `default`/`requester`/`approver` are now `run` and `approve` (migration 0008 renames existing rows).

## Review suggestions

1. **Repeated notifications on assignment failure**: if `add_users_to_ent_team` fails, the
   provision stays `invited` and every background cycle retries and re-notifies. Record
   `failed_at`/`last_error` in the provision data (or use a `failed` status) and only notify on change.
2. **DONE** Case-insensitive login matching in `check_github_invitations`.
3. **Approvals-channel notification on failure**: the exception path in `_approve_one`
   (`commands/approvals.py`) should also notify the approvals channel.
4. **Inconsistent validation errors** in `_github_validate`: user-not-found returns a message, but
   bad team / email domain raise `RuntimeError`. Return strings for all.
5. **DONE** Tests for `_parse_id_spec`, `convert_slack_emoji`, `flatten_team_tree` and the invitation expiry decision
   (`tests/test_approval_ids.py`, `test_emoji_and_team_tree.py`, `test_invitation_expiry.py`).
6. **Single notification sender**: `backend.messaging.notifications.set_sender` supports only one sender
   and the web process has none (see the notifications section above).

## Planned features and design notes

1. **Crowd onboarding in gyrobot**: done (see `CROWD.md`). Left: `ldap.username_attribute` stays `samaccountname`
   (the username part of the email is the correct one in nearly all cases; a few grandfathered users differ and
   don't matter), and replace the personal Bitbucket token with a service account's. More work in item 19.
2. **Secrets storage**: a pluggable secret store now exists (`backend/secret_store`, see `SECRET-STORE.md`) with
   systemd, directory, `pass`, keyring and Azure Key Vault backends; remaining work is choosing a backend, moving the
   real secrets, and routing the `config/*.credentials.yml` files through it.
   (Options and trade-offs are in `SECRETS-OPTIONS.md`; systemd credentials need systemd 250+,
   so they're parked until the server leaves Ubuntu 22.04; see `SYSTEMD-CREDENTIALS.md`.) Plain-text files holding passwords/tokens are not good enough. The server runs on Linux, so
   there is no DPAPI equivalent. Evaluate alternatives (e.g. systemd credentials, an OS keyring or secret service,
   Vault or another secrets manager, or encrypting at rest with a key kept outside the config directory).
3. **`accounts.name` column**: decided: it holds the person's display name (see item 19). New GitHub onboardings
   no longer write the GitHub login there; the old rows (and the import/backfill scripts) still have logins in it. It may
   not be needed at all. The GitHub username (login) should not live there; if anything it should be a calculated
   column derived from the account's GitHub provision (`data->>'username'`, or looked up by the stored `github_id`
   so that it survives renames). Decide whether to drop `name` or give it a proper meaning (the person's real name).
4. **Backfill `invitation_id`** (and `github_id`) in existing GitHub provisions: rows created before the
   `github_cancel` command lack it; `github_cancel` copes by matching on login/email, but the id could be filled in
   from the pending invitations for `invited` rows.
5. **`ProvisionRequest` cleanup** (`backend/providers/base.py`, formerly `Account`):
   - (Done: every caller now passes `userid` and `team`, so the `TypeError` no longer occurs.)
   - Rename the `provision_data` field to `result_data`, and the `account` parameter of the provider functions to
     `request`.
   - Tidy the old `Account as ProviderAccount` import aliases.
6. **DONE** Permissions web page: `/admin/permissions` (see `WEB-AND-API.md`). Originally: a page to manage
   permissions, listing the functions that need rules and offering people to choose from.
7. **Store active directory users with their domain**: store e.g. `jdoe@example.com` instead of just `jdoe`.
8. **Move all database access to SQLAlchemy + Alembic**. Everything the bot owns is one PostgreSQL database, so use
   a single migration history, and move the queries from psycopg to SQLAlchemy as well (not only the schema).
   Do it one functional group at a time, least complicated first, each as its own commit:
   1. **DONE (pending a test on the real database)** kudos (`kudos` table, `commands/kudos.py`) - this one also sets up Alembic (`alembic` and `sqlalchemy`
      dependencies, a `postgresql+psycopg://` URL, `env.py` using `backend.secret_store.load_environment`) and the
      baseline `0001`; the kudos table definition comes from `pg_dump --schema-only -t kudos`.
   2. **DONE (pending a test on the real database)** permissions (`permission_rules`, `backend/permissions.py`, DDL now in `scripts/migrate_permissions.py`).
   3. **DONE (pending a test on the real database)** onboarding / offboarding / approvals (`accounts`,
      `account_provisions`, `account_provision_history`, `account_history`, `approval_requests`); migration `0003`
      adds `accounts.team` and `account_history` where they are missing.
   - For each group: define the SQLAlchemy models, write the migration (idempotent, so it is safe on existing
     databases), switch the queries over, and delete the old `_SCHEMA` strings and table creation.
   - Remaining: run `alembic upgrade head` and `alembic check` on the real database (PostgreSQL 9.5 is below what
     SQLAlchemy officially supports). Migrations that really change a table need a role that owns it, so run them
     with `MIGRATIONS_DATABASE_URL` set to the owner's connection string (`CREATE INDEX IF NOT EXISTS` and
     `ALTER TABLE` demand ownership even when nothing changes). Document `alembic upgrade head` as a deploy step
     (maybe in the Docker
     entrypoint). Decide whether the bot, web UI and API refuse to start, or only warn, when the database is behind.
     `scripts/check_schema.py` was removed in favour of `alembic check`.
9. **Leftovers from the removed `cheese`, `too_many_posts` and `survey` commands** (code and docs are already removed):
   - Remove `CHEESE_DATABASE_URL`, `GYROBOT_DATABASE_URL`, `QUESTIONNAIRE_DATABASE_URL` and `QUESTIONNAIRE_FILE` from
     the `.env.d` files, the questionnaire YAML from `data/` and `data/cheese_agent.yml` on the server, and any
     permission rules (`permission_rules`) naming the three commands.
   - Optionally drop the `"machineState"`, `"jobQueue"`, `"Votes"`, `"Answers"` and `"Receipts"` tables and
     `public.submissions`; they stay out of the Alembic baseline.
10. **DONE** (wildcard rules and `/admin/permissions/groups`, see "Simplifying the permission flow" items 1 and 2).
    Original description: many commands need near-identical rules (one rule per function, e.g. the `onboard`
    commands, `permissions reload`/`show`, `webapp.routers.permissions:manage`). Group functions so that one rule
    covers a set, for example a named group of function names or a prefix match in `permission_rules`, and use it for
    the web UI's Administration section too (the dashboard currently checks `manage` and `permissions reload` separately).
11. **Team roles and a team members page** (items 11 to 14 belong together; decide 14 first, since it shapes 11 and 13).
    **Decided:** roles live in the database (item 14, option B); a `team_memberships` table holds one role per person
    per team; role edits go through the approval queue.
    **DONE (slice 1, pending `alembic upgrade head` on the real database):** `roles` (seeded from the former enum) and
    `team_memberships` (migration `0006`), optional `--role` on `onboard github` (chat, web form, bulk web page, API).
    **DONE since:** the roles page (`/onboarding/roles`), the roles admin page and the `onboard role` and
    `onboard role-save` commands.
    **Remaining:** role on the other onboard commands and `onboard move`, retire the unused `Role` enum.
    - `ProvisionRequest.role` is stored in `team_memberships` by `onboard github`; the `Role` enum in
      `backend/providers/base.py` is unused.
    - Add an optional role to the onboarding commands/forms and store it. Options: a nullable `accounts.role`
      (one role per person; simplest), or a `role` on the team membership (one role per person per team, needed if
      someone can be in several teams). Prefer a separate membership table (`account_id`, `team`, `role`,
      `is_admin`) over a column on `accounts`, because `accounts.team` is a single value today.
    - Web UI page (no chat command) that lists a team's members with their roles and lets authorised users edit
      them. Reuse the team tree of `onboard github` for picking the team. Every edit goes through
      `requires_approval` and writes to `account_history`, like the other changes.
12. **Team display names**: teams are identified by their GitHub slug (canonical team name) only.
    - Option A: a `teams` table (`slug` primary key, `display_name`, optional `parent`, `description`), filled by
      a sync from GitHub plus manual edits on a web page. It could also take over the hierarchy now derived from the
      dash-separated slugs and `config/team_mapping.yml`.
    - Option B: a `display_names:` section in `config/team_mapping.yml`. Cheap, but edited by hand and by file, not
      from the UI.
    - Prefer A. It also gives item 13 a place to hang team admins on. Show the display name everywhere (tree,
      tables, `whois`) and keep the slug as the key in commands and storage.
13. **Team administrators** (people who may edit the members of their own team). Option 2 is built (`is_team_admin`
    on the role, commands scoped with `team_scope=person_teams()`); the rest is tracked in "Team admins may request
    onboarding". Options, from simplest:
    1. A `team_admin` flag on the membership (item 11). Authorisation is "caller is a team admin of the team, or of
       an ancestor team", and is checked by the page and the API, not through `permission_rules`. Needs the
       caller's identity mapped to an account (by email from the LDAP login).
    2. A role attribute: `Role` gets an `is_admin` property (e.g. facilitator, scrum master, product owner), so
       whoever holds such a role in a team administers it. No extra flag, but it ties authority to job titles. If
       roles move into the database (item 14), it becomes an `is_team_admin` column on the role.
    3. Per-team rules in `permission_rules`, one row per team. Reuses the existing UI, but a team change means an
       admin has to edit permissions; it doesn't scale.
    - What an admin may do: add a person to their team (**pull**), remove one, change roles. Moving someone *out*
      to another team should need the other team's admin or a global approver.
    - **Push vs pull**: pushing only (a team admin can remove people and a global approver must place them) is the
      safest, but gives team admins no way to staff their own team and makes the global approvers a bottleneck.
      Pulling is valid if it's constrained: a team admin may add someone who has **no team yet** (new joiners and
      the NULL-team imports) or whose current team admin agrees; taking someone from another team is a request
      that the current team's admin (or a global approver) approves. Everything stays in the approval queue and the
      history, so a pull is traceable. Whichever is chosen, a team admin never gets rights outside their subtree,
      and may not promote themselves or others to team admin (only a global approver does).
14. **DONE** (option B: `roles` table, edited at `/onboarding/roles/definitions` and with `onboard role-save`).
    Original description: needed if different team hierarchies use different roles.
    - Option A: keep the enum; simplest and type-checked, but a new role is a code change and one list serves every
      team.
    - Option B: a `roles` table (`key`, `display_name`, `is_team_admin`) plus an optional `team_prefix` (or a join
      table `team_roles`) restricting a role to a hierarchy. Editable from the web UI; validation changes from the
      enum to a lookup. Memberships store the role key, with a foreign key.
    - Option C: roles in `config/` YAML per hierarchy. Versioned, but changes need a restart (like all config) and
      can't be edited from the UI.
    - Prefer B, seeded from the current enum by a migration. Open: should a missing role be allowed (the role is
      optional), and what happens to memberships when a role is retired (deactivate rather than delete).
15. **GitHub users listing API (OData)**: `GET /api/odata/GithubUsers` (implemented, untested against the real database; see `WEB-AND-API.md`). One
    row per person and team membership, with login, node id, email, team, role, status and last change; paged
    (100 by default, 1000 at most). Decided: HTTP Basic (`client_id:secret`) is accepted next to bearer tokens (for
    Excel and Power BI), scopes per client plus a permission rule limiting the readable team prefixes.
    - **Reinvited users**: there is only one GitHub provision per account (`account_id` + `resource` is unique), so
      someone who lost their GitHub account and was removed and invited again keeps the same row: the new login,
      `github_id` and status replace the old ones, and the old values only exist in `account_provision_history`.
      The listing therefore shows the current login only. Open: should the API also expose the previous logins (a
      `PreviousLogins` field, or a `GithubUsers/History` entity from the history table)? A person who was
      reinvited under a different email gets a second account, hence a second row; merging them would need a
      manual decision (compare `github_id` or `onboard whois`).
16. **Modern GitHub node ids** (done, to be run): onboarding now stores `global_id` (`U_kgDO...`, fetched with
    `X-Github-Next-Global-ID: 1`) next to `github_id`, and `scripts/backfill_github_ids.py <env> --apply` fills in
    both for existing provisions. The API exposes `GlobalId` (stored) next to `NodeId` (the legacy id, derived from
    the numeric one). Once everything is backfilled, decide whether to drop the derived `NodeId`.
17. **`GYROBOT_ENV` for the environment** (done): when the environment name is omitted, `src/__main__.py`,
    `src/run_webapp.py`, `src/plugins.py requirements` and the scripts in `scripts/` read it from the `GYROBOT_ENV`
    variable (an argument still overrides it). Click scripts use `envvar='GYROBOT_ENV'`, argparse ones an optional
    positional; `backend.secret_store.environment_name` is the shared helper. Every script that takes an environment
    is now a Click command decorated with `@gyrobot_env` (`backend.cli`), which adds the `ENV_NAME` argument (default
    `$GYROBOT_ENV`, required), exports it and loads the environment, so none can run without one. Because Click
    reads positional arguments in order, a script with further arguments (`import_provisions`) still needs the
    environment first when the variable is set.
18. **Migrate the scripts from argparse to Click** (done for the scripts that take an environment; the standalone
    `check_entra_credentials.py`, `compare_credentials.py` and `migrate_permissions.py` stay as they are).
19. **Display names from the directory** (decided: `accounts.name` becomes the person's display name, see item 3).
    Work, in order:
    1. Done: `backend/teams/names.py` (Title Case with dashes and apostrophes, ISO 843 romanization with `romanize`) and the
       Greek name read from `extensionAttribute10` (`GIVEN|SURNAME`, all caps) in `LdapDirectory`; `Person.name_mismatch`
       compares the Latin name with the romanized Greek one, since the AD names have mistakes.
    2. `onboard crowd`: new options `--given-name`/`--surname` (or `--display-name`) to override the directory
       names; the validate step resolves them, the provider and the welcome email use them.
    3. Done for `onboard github` (and `set-email`): the email is verified in the directory for the
       `ad_check_email_domains`, the display name goes to `accounts.name`, and `--given-name`/`--surname` override it.
       Left: the import and backfill scripts still write logins into `accounts.name`.
    4. Crowd web page: verify the email (JSON route like the GitHub username validation), show the display name as a
       label that can be clicked to edit when it differs from the Title Case/romanized expectation; a bulk page
       (rows of email + team) like the GitHub one.
    5. Done: the Crowd pages pick the group from a tree (`CrowdApi.build_group_tree`; a probe showed the hierarchy is a
       DAG, so a group with several parents appears under each). The team may be a Crowd group directly (used when
       the canonical team has no mapping). `scripts/suggest_crowd_mapping.py` fuzzy-matches the canonical teams with
       the Crowd groups to seed the `crowd:` section by hand. Left: `onboard move` still resolves only through the
       mapping.
    6. Done: `scripts/import_crowd_users.py` imports all active Crowd users as `crowd` provisions (deactivated and
       outside-domain users are skipped), matching accounts by email and naming new ones from the directory. Preview
       by default, `--apply` writes. Untested against the real Crowd.
20. **Rename Crowd groups to match the canonical teams, and replace the special access groups** (e.g.
    `erb-ocp-dev-anonymous`): planned only, see `CROWD-RENAMING.md`.
21. **Listen to `@botname` mentions in Slack**: besides the trigger words (`BOT_NAME`), the bot should react to a message
    that starts with a mention of itself (`<@U...>`, whatever the application is called in Slack), e.g. `@gyrobot kudos`.
    Needs the bot's own user id (`auth.test` at startup in `chat/slack.py`), handling of the `app_mention` event (or
    the leading `<@id>` in `message` events, taking care not to handle the same message twice), and stripping the
    mention before `handle_line()`.
22. **Full localization (later)**: the notification emails get gettext first (Babel, `locales/<lang>/LC_MESSAGES`,
    one language per email chosen in `config/email_texts.yml`). Later the same mechanism could cover the web UI
    templates, the chat messages and the command help texts, with a per-user or per-instance language.
23. **Chat markup per chat backend**: command and notice texts are written in hardcoded Slack mrkdwn (`*bold*`,
    `` `code` ``, `<url|label>`), and the web bulk result list converts it to HTML with `webapp.streaming.mrkdwn_to_html`.
    Instead, each chat platform (Slack, Teams, Discord, Mattermost...) should own its markup: a formatting helper on
    `ChatWrapper`/`Conversation` (bold, code, link) used by the commands, and the web UI should render from the same
    neutral form rather than parsing Slack syntax.
24. **Deep link to a JetBrains license (low priority)**: the users page shows the license ids as text, because the
    JetBrains Licensing Console (`https://console.jetbrains.cloud/`) has no known deep link to one license or user.
    Revisit if the console gets stable URLs (a license or a team page), and link from the id then.
25. **Scheduled offboarding** (decided, not built): `offboard <email> --on <date>` (also on the web form and the REST
    API) queues the request for approval as usual; the approver sees and approves it at once, and the date only
    controls when it runs.
    - **Storage**: `approval_requests` gets a `run_at` column and a `scheduled` status (`pending` → `scheduled` →
      `executed`/`failed`/`cancelled`). `approvals list`/`show` and the Slack notice show the date. A migration adds them.
    - **Which commands**: only `offboard` for now, but built generically (a date option an approval-gated command opts
      into), so `onboard move` can follow. `onboard` itself does not need it.
    - **Date limits**: not in the past, at most 3 months ahead; the maximum is set in config. Only one scheduled
      offboarding per person: a second one is rejected. `--only-*` subsets are allowed and stored with the request.
    - **Approval**: approving a dated request marks it `scheduled`. Approving after the date has passed runs it
      right away. A dated request nobody approves stays `pending` as today.
    - **Runner**: a background thread in the bot process (like the GitHub check, in `background_tasks.py`) that
      looks for due items every few minutes; they run from 06:00 server local time on the date. After downtime it
      catches up on the next start. Only the bot process runs it, never the web process.
    - **When it fires**: it runs as the approver who approved it. It first re-checks: skip and report if the person
      is already offboarded or the account is gone, and re-check that the person is still in a team the approver may
      approve for.
    - **Reminders**: to the requester and the person's manager, 3 days and 1 day before (existing outcome mail).
      A failed run is reported to the requester; "run again" works as today.
    - **Cancel/reschedule**: commands (`offboard scheduled`, `offboard cancel`, `offboard reschedule`) usable by the
      requester, approvers and anyone with `run` access; they also work on approved, still-waiting items.
    - **Also**: a "Scheduled" list in the web UI and the REST API, history rows for create, approve, cancel and run,
      permission rule seeds for the new commands.

## Per-instance configuration and data

Several instances run from one checkout (`.env.d/<name>.env`), but `config/` and `data/` are shared between them,
and `data/` files are told apart with `-<LOG_NAME>` suffixes. Decided, not started:

- An **instance** is the same thing as an environment name (`.env.d/<name>.env`, the argument of `__main__`).
- **Overlay lookup** for configuration: `config/<instance>/<file>` first, then `config/<file>`. Nothing is meant to
  be shared in practice, but the fallback keeps existing single-instance setups working without a migration.
- **`data/` becomes per instance too**: `data/<instance>/<file>`, and the `-<LOG_NAME>` suffixes go away
  (`state_file`, `teams_conversations-<LOG_NAME>.yml`, ...). The cronjob stack, `crowd_users.yml` and the
  `SHORTCUT_WORDS` files move there as well. None of the files once considered "likely shared"
  (`team_mapping.yml`, `kubernetes_servers.yml`, `crowd_users.yml`, the covid data) should be shared.

Scope:

- One helper (e.g. `config_path(name)` / `data_path(name)`) replacing the hard-coded paths in `plugins.py`
  (`plugins.yml` and the `requires_files` check), `backend/integrations/github_api.py`, `backend/people/email_domains.py`,
  `backend/messaging/email_logging.py`, `backend/teams/team_mapping.py`, `backend/configuration.py` (`read_config`,
  `kubernetes_servers.yml`, `crowd_users.yml`), `backend/secret_store`, `webapp/config.py`,
  `commands/reddit/__init__.py` (`enhanced_crowd_control.yml`, which is also written at runtime),
  `commands/openshift/*` (cert files, cronjob stack, `docker_deploy.py`), `__main__.py` (`SHORTCUT_WORDS`),
  `state_file.py`, `commands/generic/covid19.py` and `chat/teams.py`.
- The scripts that read `config/` (`migrate_permissions.py`, `backfill_jetbrains.py`, `import_provisions.py`)
  need the same helper plus an instance argument.
- `run.sh`, `run.ps1`, the `Dockerfile` and `INSTALLATION.md` (which says everything is read from the repo root).
- Existing inconsistency: `docker_deploy.py` reads `<config>.credentials.yaml`, everything else `.yml`.
- `config/ldap.yml` and `config/users.ldif` are not read by any code (LDAP uses env vars); decide whether to delete.

Open questions:

1. **How does the code know the instance?** Export an env var (e.g. `INSTANCE`) in `__main__` and
   `load_environment` (`LOG_NAME` is being removed, see the logs section). The web UI and REST API processes must
   set it too.
2. **Run without an instance name?** Fall back to plain `config/` and `data/`, or make the name mandatory?
3. **Existing `data/` files**: migrate them (rename `*-<LOG_NAME>.yml` into `data/<instance>/`) with a one-off
   script, or leave a fallback read of the old name?
4. **Files written at runtime** (`enhanced_crowd_control.yml`, the cronjob stack): move the first from `config/` to
   `data/<instance>/`, or keep it in `config/<instance>/`?
5. **Paths given in env vars** (`*_CONFIGURATION`): resolve relative ones through the overlay, and keep absolute
   paths working?
6. **Plugin gating**: should `requires_files` resolve through the same overlay? `python src/plugins.py requirements
   <env-name>` already knows the instance.
7. **Credentials and permissions siblings** (`<name>.credentials.yml`, `<name>.permissions.yml`): resolve each
   through the overlay independently, or together with the main file?
8. **Containers**: mount one `config/<instance>` and `data/<instance>` per container, or the whole folders?

## Per-instance logs

Decided, not started:

- Layout: `logs/<instance>/gyrobot.log` (INFO) and `logs/<instance>/gyrobot.debug.log` (DEBUG). The instance name
  appears only in the folder, never in the file name. The weekly rotation (`LOG_ROLLOVER`, default `W0`) and the
  separate debug file stay as they are.
- The **web UI and REST API get their own log files** in the same folder, named after the app only
  (e.g. `gyrobot-web.log`, `gyrobot-api.log`, plus their `.debug.log`). They never call `setup_logging` today.
- **`LOG_NAME` is removed** (also from the `.env.d` files and the docs); the instance variable from the per-instance
  work replaces it. `state_file` and `chat/teams.py` stop using it too.
- **Old logs are zipped by hand** and the new scheme starts clean; no migration code.
- **Debug log can be disabled** with an environment variable (name to be decided, e.g. `LOG_DEBUG=false`); the
  default stays on.
- Current naming (`setup_logging` in `src/bot_framework/common.py`) depends on how the process is started:
  - `python src/__main__.py <env>`: `sys.argv[0]` is `__main__.py`, so it uses the checkout folder name (one level
    above `src`), giving `<folder>-<instance>.log`. That is the Windows case.
  - `python src` (a directory, presumably how it is started on Linux): `sys.argv[0]` is `src`, the `__main__`
    branch is skipped, and the result is `src-<instance>.log`.
- `setup_logging` is only called from `__main__.py`; `LOG_NAME` is passed to it as the suffix.

Scope:

- `setup_logging` takes an app name (`gyrobot`, `gyrobot-web`, `gyrobot-api`) and a log folder instead of deriving
  the name from `sys.argv[0]` and the folder name; each entry point passes both, and the web UI and API call it.
- The WinSW wrapper logs (`.out.log`, `.err.log`, `.wrapper.log`, see `INSTALLATION.md`) also go to `logs\`;
  decide where they end up in the new structure.
- Update `INSTALLATION.md`, `.github/copilot-instructions.md` (the logging, `LOG_NAME` and `state_file` rows), and
  the logrotate or systemd/journal notes, if any.

Open questions:

1. **Name of the variable that disables the debug log**, and whether it should also allow a level
   (e.g. `LOG_LEVEL`) instead of only on/off.
2. **Where the logging code lives**: depends on the `bot_framework` decision below.

## Dropping the `bot_framework` submodule

Reddit is retiring the Data API and the remaining scripts are being migrated, so the submodule
(`src/bot_framework`, `../bot_framework.git`) may no longer be needed. Not decided. What this repo still takes
from it:

| Used | Where | If the submodule goes |
|---|---|---|
| `yaml_wrapper.yaml` | 11 modules (`state_file`, `plugins`, `backend/*`, `webapp/config`, `secret_store`, `reddit`) | move the shared YAML instance into this repo (e.g. `src/yaml_wrapper.py`) and change the imports |
| `common.setup_logging` | `__main__.py` | rewrite here as part of the per-instance logs work |
| `common.normalize_text` | `__main__.py` (trigger-word matching) | move here; it downloads the Unicode confusables table on first use, so decide whether to vendor the file |
| `praw_wrapper.praw_wrapper` | `__main__.py` (Reddit OAuth) | goes away with the Reddit commands |
| `slack.SlackWrapper` | only used by `common.send_to_slack` | not needed |

Open questions:

1. **Does the Reddit support go away completely** (the `commands/reddit/` package, `praw`, the `.refreshtoken/`
   folder, `REDDIT_*` variables, the `ctx.subreddit` / `ctx.reddit_session` properties, the Reddit rows in the docs),
   or only the parts that need the Data API?
2. **Do the other projects still use `bot_framework`?** If so, only the submodule reference is removed from here;
   the code is copied, not deleted.
3. **Order**: dropping the submodule is simplest after the Reddit decision, and before the logging rewrite, so
   `setup_logging` is written once in its final place.
4. **History**: remove the submodule cleanly (`git submodule deinit`, remove `.gitmodules` and the path), and update
   `INSTALLATION.md` (`git submodule update --init`) and the Docker build.

## Install under `/opt/<company>/`

Wanted, not started: make the bot installable like another internal app, which has a `deploy/` folder with an
Ubuntu install guide (`INSTALL-ubuntu.md`), a systemd unit and an Apache snippet
(`O:\GSchizas\Documents\Source\Python\Eurobank\BookingParking\deploy`). What that app does, as a starting point:

- App in `/opt/<company>/<app>`, a system user with `/opt/<company>` as its home, and `uv sync --frozen --no-dev`
  with `UV_PYTHON_INSTALL_DIR=/opt/<company>/python` so the service does not depend on `/home`.
- Settings in `/etc/<app>.env` (mode 600), read through the systemd `EnvironmentFile`.
- A hardened systemd unit (`NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ProtectHome`) with
  `Restart=on-failure` and `alembic upgrade head` as `ExecStartPre`.
- Apache as the TLS reverse proxy in front of uvicorn on `127.0.0.1`.
- An "Updating" section (`git pull`, `uv sync`, restart).

Open questions:

1. **Company name** to use in the path: decided. `deploy/company.sh` takes `--company`/`$COMPANY`, an existing
   `/opt/<company>`, or the first label of the host's DNS suffix, and accepts only names listed in the untracked
   `deploy/site.env` (`deploy/site.env.example`). `deploy/install_services.sh` uses it.
2. **Several instances**: a systemd template unit (`gyrobot@<instance>`, which `INSTALLATION.md` already mentions)
   with `/etc/<app>/<instance>.env`, and separate units for the bot, the web UI and the REST API?
3. **Writable locations**: with `ProtectSystem=strict`, `config/`, `data/`, `logs/` and `.refreshtoken/` need
   `ReadWritePaths=`, or must move to `/etc`, `/var/lib` and `/var/log`. Which layout?
4. **Instance files** (`config/<instance>/`, `data/<instance>/`): inside the checkout or outside it (e.g.
   `/etc/<app>/<instance>/`, `/var/lib/<app>/<instance>/`)? Depends on the per-instance work above, so do that
   first.
5. **Web UI and API**: reverse proxy through Apache with a root path (like the other app), or one port per
   instance?
6. **Plugin libraries**: `INSTALLATION.md` installs them per instance with `src/plugins.py requirements <env-name>`.
   With one shared virtualenv in `/opt`, how are the instances' libraries installed together, and by whom?
7. **Existing deployment files**: replace the stale `Dockerfile` and `run.*` scripts, or keep both styles?

## Other chat platforms

Mattermost, Discord, Telegram and Teams gaps are tracked in `TODO-chat-platforms.md`.

## Normalize the remaining JSONB lists

The team mappings are done (migration 0012: `team_mapping_targets`, `team_mappings_history_targets`). Still stored as
lists inside JSONB, one table at a time, each with a migration that copies the data (PostgreSQL 9.5 safe) and a history
that is normalized the same way:

- `permission_rules.users` and `permission_rules.channels` (and their `permission_rules_history` snapshots).
- `permission_groups.members`.
- `accounts.metadata['additional_emails']` (an `account_emails` table; `find_account_by_any_email` becomes a join).
- `account_provisions.data` (free-form; at least the GitHub username, which already has an expression index).

Kept as JSON on purpose: `approval_requests.params`/`meta` (payload of the command) and `permission_rules.extra`
(free-form per rule).

## Team admins may request onboarding

Done for the commands that concern teams (per team, see [APPROVALS.md](APPROVALS.md#team-admins)). Still open: how
`approvals list`/`cancel` treat team admins, and the commands without a team (`role-save`, `azdo link`,
`slack unlink`, `github cancel`, `github set-email`).

## Consistent handling of long tables

Long tables are handled differently from page to page (`/onboarding/slack/unlinked`, `/onboarding/github/missing-emails`,
users, reinvite, roles, the account names page and its "Not compared" list). All of them should get the same handling:
client-side paging, a filter per column (`TableFilter`), sorting, state kept in the URL, and only the changed or ticked
rows sent on submit (as one JSON field), so Starlette's limit of 1000 form fields is never reached. Ideally one shared
script/macro instead of a copy per page.

## Several teams per person

Preliminary check and options (primary plus extra teams recommended): [TODO-multiple-teams.md](TODO-multiple-teams.md).
