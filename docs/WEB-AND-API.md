# Web UI and REST API

A FastAPI application with two interfaces over the same commands the chat bot uses. Both drive the real `onboard`
and `offboard` commands, so they go through the same validation, [approval queue](APPROVALS.md) and
[permission rules](PERMISSIONS.md) as chat. Requests are approved in chat. The "new approval request" announcement is
posted to the notify channel in chat, not shown in the web page.

Run with `python src/run_webapp.py <env-name>` (reads `.env.d/<env-name>.env`; the name may be omitted when
`GYROBOT_ENV` is set) or point an ASGI server at
`webapp.main:app`, from the repository root.

| Variable | Purpose |
|---|---|
| `WEBAPP_SESSION_SECRET` | Signs the web session cookie. |
| `WEBAPP_JWT_SECRET` | Signs REST API access tokens. |
| `LDAP_SERVER`, `LDAP_USERNAME_PATTERN`, `LDAP_AUTHENTICATION_TYPE` | LDAP authentication of the web UI: the server, the bind name with `{}` for the username (`DOMAIN\{}`, `{}@domain.corp` or a DN), and `NTLM` (default) or `SIMPLE`. |
| `OAUTH2_CLIENTS_CONFIGURATION` | API client registry (default `config/oauth2_clients.yml`). |
| `WEBAPP_ROOT_PATH`, `WEBAPP_ALLOWED_HOSTS` | URL prefix (default `/eurobot/`) and accepted host names. |
| `DATABASE_URL` | Needed by the underlying commands. |
| Chat platform variables, `BOT_NAME` | Needed so the web process can post notifications to chat. |
| `LOG_NAME`, `LOG_ROLLOVER`, `LOGGING.<logger>` | Logging, see below. |

Requests from the web UI run as the LDAP user in the `$webui` pseudo-channel, and from the API as the OAuth2
`client_id` in `$api`. Grant them access with permission rules.

### Logging

The web application writes `logs/webapp-<LOG_NAME>.log` (INFO) and `logs/webapp-<LOG_NAME>.debug.log` (DEBUG) in
the same format and rotation (`LOG_ROLLOVER`, default `W0`) as the bot, including uvicorn's own server and access
messages. `LOGGING.<logger>=LEVEL` sets the level of one logger (e.g. `LOGGING.webapp.command_runner=DEBUG`).
Logged: start-up, logins (also failed ones, with the client address), logouts, token requests, every command run
from the web or the API (who, which arguments, exit code, duration; the traceback when it fails; the output only
in the debug log) and permission or LDAP problems. Passwords and client secrets are never logged. A queued approval
is just a successful command run; what happens when it is approved is logged by whichever process approves it (the
chat bot), and the result or traceback of an approved request is stored with it (`approvals show <id>`).

## Web UI

Log in with your LDAP credentials at `/login`. End users: see the [user manual](WEB-UI-MANUAL.md).

**Email typeahead.** Every email field (`input[name="email"]`, text) of the web UI suggests people from the directory
as you type (`static/emailsuggest.js`, route `GET /onboarding/ldap/suggest?q=`): address, name and Greek name, with a
warning when the Latin name disagrees with the Greek one. Picking one fills the address and runs the form's
directory check. The search starts after `suggest_min_chars` characters, counted after an account prefix
(`email_prefixes`, e.g. `v-`), so `v-j` waits but `jdoe-d` searches; plain `jd` also finds `v-jd`. Both settings are
in `config/ldap.yml` (see `CROWD.md`).

**Directory check on the other email fields.** The GitHub forms, the bulk move and the missing-emails page also check
each address in the directory (`POST /onboarding/ldap/verify?resource=github|any`), but without blocking: an unknown
address shows a warning, a found one shows the person's name, and the form can be submitted either way.

| Page | Description |
|---|---|
| `/onboarding` | Dashboard of the available actions. |
| `/onboarding/github` | GitHub Copilot onboarding. The team is chosen from a tree of the enterprise teams (a plain text field if GitHub cannot be reached). |
| `/onboarding/github/bulk` | Onboard several people at once. Usernames can be validated first. |
| `/onboarding/move/bulk` | Move several people to another team at once (one `onboard move` per row, each queued for approval). Rows are email + team; supports the team tree and pasting from Excel. Needs a permission rule for `commands.onboarding.team:onboard_move` that covers the `$webui` channel. |
| `/onboarding/jetbrains`, `/crowd`, `/slack`, `/offboard` | Forms for the matching commands. The Slack form picks the account (looked up by email, with its data filled in) and its Slack members from searchable controls. |
| `/onboarding/users` | Every gyrobot account with all its provisions (any status); filter box plus resource and status dropdowns. |
| `/onboarding/teams` | Every canonical team (GitHub team tree) with the Crowd/JetBrains team it maps to: direct, inherited from a parent (grey) or unmapped (warning, with a filter for the unmapped ones), plus mappings for teams that no longer exist, the mapping entries and `/onboarding/teams/history`. Anyone logged in may look; adding, editing and deleting entries needs the rule `webapp.routers.teams:manage` (global environment, access `run`, channel `$webui`). Changes are audited in `team_mappings_history`. The edit form picks the resource with radio buttons (Crowd, JetBrains; GitHub needs no mapping) and offers the existing teams of that resource (`/onboarding/teams/options/<resource>`; Crowd groups are cached by the API, JetBrains teams for 10 minutes). |
| `/onboarding/roles` | People and their role per canonical team; filter by team (teams below included) with the standard team picker, only changed rows are queued (`onboard role`). |
| `/onboarding/roles/definitions` | The role definitions (key, name, team admin, active, team prefix); a team filter shows the roles offered for it; changed and new rows are queued (`onboard role-save`). |
| `/onboarding/slack/pending` | Offboarded people whose Slack accounts an administrator still has to deactivate by hand (same list as `onboard slack pending`). |
| `/onboarding/jetbrains/unlinked` | JetBrains license holders no account records, to link to an account (`onboard jetbrains link`). The account is suggested by email, name or the part before the `@`. Paged (50 per page), filterable by text and by whether there is a suggestion; only ticked rows are submitted. Needs the permission rule of `commands.onboarding.jetbrains:jetbrains_link`. |
| `/onboarding/crowd/unlinked` | Crowd users no account holds, to link to an account (`onboard crowd link`). The account is suggested by email or by username = email login. Paged (50 per page), filterable by text and by whether there is a suggestion, with a "Show inactive" toggle; only ticked rows are submitted. Needs the permission rule of `commands.onboarding.crowd:crowd_link`. |
| `/onboarding/slack/unlinked` | Slack members with no account, to link to an account (`onboard slack add`). Paged (50 per page), filterable by email domain, with a "Show deactivated" toggle. Only ticked rows are submitted (Starlette rejects forms with more than 1000 fields). Slack emails outside the allowed domains become secondary emails. The bot token needs the `users:read` and `users:read.email` scopes. |
| `/onboarding/favicon/{domain}` | Icon of an email domain, shown on the unlinked page. Looked up in `data/favicons/<domain>.{png,ico,svg,gif,jpg}` first (drop icons there manually when the service fails); otherwise fetched once, server side, from `FAVICON_SERVICE` (URL template with `{domain}`, default DuckDuckGo's icon service; empty = local files only) and saved there. The browser never contacts the domains. Domains without an icon answer 404 and the page hides the image. Behind a corporate proxy that re-signs TLS certificates the fetch fails with `CERTIFICATE_VERIFY_FAILED` (logged as `No favicon for <domain>`): set `FAVICON_SERVICE=` (empty) and fill the folder with `scripts/fetch_favicons.py <env-name>` instead (`--slack` adds the Slack members' domains, `--ca-bundle FILE` trusts the proxy's CA, `--insecure` skips verification; it lists the domains it could not fetch, for which save an image by hand). |
| `/admin/permissions/groups` | Editor for permission groups (`permission_groups` table): a group is a named list of Slack ids, LDAP usernames or API client ids that rules reference as `@name`. Same access rule as `/admin/permissions`. Run `alembic upgrade head` to create the table. |
| `/admin/permissions` | Permission rule management: list and filter, create, edit, delete, and a change history. A function name ending in `*` (e.g. `commands.onboarding.*`) is a wildcard that covers every function with that prefix, for the same access level and environment; the longest wildcard wins and an exact name overrides it. Gated by the rule `webapp.routers.permissions:manage`. A save that would remove your own access is refused, and the page's own rule cannot be deleted or renamed. The list also shows, below the stored rules, every function that looks up a rule but has none yet (denied until added), each with an "Add" link that pre-fills the form. In the form, users can be picked from Slack members, LDAP users (typeahead on login, name or email; the login is stored) or API client ids, and channels from `$webui`, `$api` and the Slack channels the bot is a member of (the Slack lists need the `users:read`, `channels:read` and `groups:read` bot scopes; if a source is unavailable you can still type the values). |
| Reload permissions | Dashboard action that invalidates the web process's cache. Run `permissions reload` in chat for the bot. |

Table filters are kept in the URL query, so a refresh or a shared link keeps them. The users, reinvite, missing-emails
and permissions pages also have a filter input under each column header (`c<column>` parameters, shared helper
`static/tablefilter.js`); reinvite and missing-emails also keep the page and sort order.

Every route of the web routers requires a login by default: `webapp/auth.py` provides the `current_user` dependency
(anonymous users are redirected to `/login`; JSON endpoints answer 401), applied to whole routers, so only
`web.public_router` (`/`, `/login`, `/logout`) is open. `tests/test_web_auth.py` checks that no web route answers an
anonymous request. The dashboard greys out the actions you have no permission rule for, and hides the administration
links (`webapp/capabilities.py` reuses the real rules); this is only a hint, the commands and pages still enforce.

### Bulk results

The bulk forms (GitHub, Crowd, move, missing emails, reinvite, roles, and the Slack/Crowd/JetBrains link pages) queue
one request per row, which can take a while. Their forms carry `data-stream`: `static/stream_submit.js` posts them
with `fetch` and header `X-Stream: 1`, and `webapp/streaming.py` answers with one JSON line (NDJSON) per row as soon as
it is queued, so the page shows a plain list that grows row by row (✅/❌, the details and what the command said).
The approvers still get one notification and one email for the whole batch, sent after the last row. Without the
header (no JavaScript) the same list is rendered at the end by `bulk_result.html`. Behind a reverse proxy, response
buffering must be off for the streaming to show (the response sends `X-Accel-Buffering: no`).

### Viewing another user's permissions

`/admin/permissions/as` (link on the permissions page; needs the `webapp.routers.permissions:manage` rule) reports
what a given user may do: their groups, every known rule with allowed/denied and why (matching entry, channel, no
rule), their account, team admin teams, sibling teams they may act on and their teams. "View the web UI as X" stores
the user in the session and renders the dashboard and links as that user, with a yellow banner and an Exit button.
It is display only: pages and actions still run and are enforced as the real, logged-in admin.

### Account names

`/admin/account-names` (needs the rule `webapp.routers.account_names:manage`, global environment, access `run`)
compares the names of the accounts with the directory (LDAP), matched by primary email. A selector of buttons chooses
what is listed: **No space** (default: names that are a login or one word, most likely never filled in; also much
faster), **Differing** (every account whose name differs from the proposal), **Everyone** (all accounts, even the ones
that match), **Latin mismatch** (name differs from the Latin directory name) and **Greek mismatch** (name differs from
the romanized Greek one). The proposed name follows the Crowd import rule (the Latin name, or the romanized Greek one
when the two disagree). The table shows the Latin, Greek and romanized names; the proposal is prefilled in an editable final name
column (editing a name ticks its row). The table has paging, a filter per column and sorting; "select all" ticks every
row matching the filters, on all pages. Only the ticked rows are sent, as one JSON field, so long lists do not hit the
form field limit. The final names are validated (trimmed, at most 200 characters, no control characters), and each
change is kept in `account_history`. Accounts not in the
directory, or whose address several people share, are listed but never renamed.

## REST API

Interactive documentation is at `/docs`.

### Authentication

OAuth2 client credentials. Clients are configured in `config/oauth2_clients.yml`.

```sh
curl -X POST <base>/api/oauth/token \
     -d grant_type=client_credentials -d client_id=<id> -d client_secret=<secret>
# {"access_token": "...", "token_type": "bearer", "expires_in": ...}
```

Send the token as `Authorization: Bearer <token>`.

#### Creating a client

Copy `config-examples/oauth2_clients.example.yml` to `config/oauth2_clients.yml` and add one entry per consumer:

```yaml
clients:
  powerbi-directory:
    secret: "<random>"
    description: "Power BI GitHub users report"
    scopes: [directory:read]
```

- **Client id**: the key under `clients:`. Any short, unique, stable string. It is also the username for HTTP Basic
  auth and the user name that permission rules match, so renaming it breaks both.
  - Use one client per consumer (`powerbi-hr-report`, `export-script`) so each has its own scopes and limits and can be
    revoked separately.
  - Use lowercase letters, digits and hyphens. No `:` (it breaks Basic auth) and no spaces.
  - Do not put secrets or private organisation names in it; it appears in logs.
- **Secret**: a long random value (at least 32 bytes). Any of these works:

  ```sh
  python -c "import secrets; print(secrets.token_urlsafe(32))"
  openssl rand -base64 32 | tr '+/' '-_' | tr -d '=\n'
  openssl rand -hex 32
  ```

  PowerShell, without Python or OpenSSL:

  ```powershell
  [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).TrimEnd('=').Replace('+','-').Replace('/','_')
  ```

  Prefer the URL-safe forms (`token_urlsafe`, `-hex`, the translated base64 above): the secret is used in Basic auth
  and in form bodies, where `+`, `/` and `=` can be mangled. Never reuse a secret between clients.
- **Scopes**: `onboarding` allows the write endpoints below, `directory:read` allows `GET /api/odata/*`. A client with
  no `scopes` gets `onboarding` only. Give read-only consumers `directory:read` alone.

The registry is cached for the life of the web process; restart it after editing.

### Endpoints

All are `POST` with a JSON body (except where none is listed). Each returns `success`, `exit_code`, `output`,
`messages` and `error`.

| Endpoint | Body | Runs |
|---|---|---|
| `/api/onboarding/github` | `username`, `email`, `team`, optional `role` (a role key) | `onboard github` |
| `/api/onboarding/github/bulk` | `items`: list of the above | `onboard github` once per item, independently. Returns a list of results. |
| `/api/onboarding/jetbrains` | `email`, `team_name`, optional `given_name`, `surname` | `onboard jetbrains` |
| `/api/onboarding/crowd` | `username` (login or email), `team`, optional `groups` | `onboard crowd` |
| `/api/onboarding/slack` | `email`, `member_ids` | `onboard slack` |
| `/api/onboarding/offboard` | `email`, optional `only` (list of `github`, `crowd`, `jetbrains`, `slack`) | `offboard` |
| `/api/onboarding/github_check` | none | `onboard github check` |
| `/api/admin/permissions/reload` | none | `permissions reload` |

A successful call to an onboarding endpoint means the request was **queued**, not executed.

### GitHub users listing (OData)

`GET /api/odata/GithubUsers` lists GitHub users, one row per person and team membership (people without a membership
appear once, with their main team and an empty role). Read-only; every status is listed (`Status` column).

| Property | Meaning |
|---|---|
| `Id` | `<login>\|<team>`, the entity key |
| `Login`, `GithubId`, `NodeId`, `GlobalId` | GitHub login, numeric id, the legacy node id derived from it (`MDQ6...`), and the stored next-generation global node id (`U_kgDO...`, empty until backfilled) |
| `Email` | primary email |
| `Team`, `Role`, `RoleName` | canonical team, role key and display name |
| `Status` | provision status (`invited`, `active`, `removed`, ...) |
| `LastChanged` | latest change of the account, the GitHub provision or the membership |

Only the **current** login is shown. Someone who lost their GitHub account and was reinvited keeps one row with the
new login (see `docs/TODO.md`, item 15).

Supported query options: `$filter` (`eq ne gt ge lt le`, `and or not`, parentheses, `startswith endswith contains`),
`$orderby`, `$select`, `$top` (default 100, at most 1000), `$skip`, `$count=true`. Anything else returns an OData
error (HTTP 400). Page through the results by following `@odata.nextLink`. `$metadata` is served for Excel and
Power BI. The team prefix is just a filter, or the shortcut `?team_prefix=<prefix>`:

```sh
curl -u <client-id>:<secret> "<base>/api/odata/GithubUsers?\$filter=startswith(Team,'<prefix>')&\$top=100"
```

**Authentication**: a bearer token (as above) or HTTP Basic with the client id and secret (Excel and Power BI cannot
do the client-credentials flow). Basic is refused over plain HTTP unless `WEBAPP_ALLOW_BASIC_HTTP=1` (development
only); behind a proxy, make it send `X-Forwarded-Proto`. The client needs the `directory:read` scope.

**Authorization**: the client also needs a permission rule for function `webapp.routers.odata:list_github_users`,
channel `$api` (implied, no need to list it), with the client id in `users`. Without a rule, access is denied. Optional `extra` limits the teams:

```json
{"team_prefixes": ["platform", "data"]}
```

Rows outside these prefixes are never returned, whatever the `$filter`.

To set it up for a new consumer:

1. Add the client to `config/oauth2_clients.yml` with `scopes: [directory:read]` and restart the web process.
2. In `/admin/permissions`, create a rule:
   - **Function**: `webapp.routers.odata:list_github_users`
   - **Environment**: the global one (blank), **Role**: `run`
   - **Users**: the client id (one per line; `*` allows any client with the scope)
   - **Channels**: leave empty (`$api` is implied)
   - **Extra**: `{"team_prefixes": ["<prefix>"]}`, or empty for all teams
3. Saving refreshes the web process's cache, and the API runs in that process, so it applies at once. Run
   `permissions reload` only if the chat bot should see the rule too.

Without the scope you get 403, and without the rule you get 403.

#### History feed

`GET /api/odata/GithubUserHistory` has the same columns (plus `Event`) and the same query options, but one row per
**recorded change** instead of the current state. It is the union of `account_provision_history` (`Event` =
`Provision`: login, ids and status of that change) and `account_history` (`Event` = `Account`: email and team of that
change), and each row is completed with the other stream's state at that moment (the email/team snapshot in effect,
or the GitHub provision in effect; empty when there was none yet). `Id` is `P<n>` or `A<n>`, `LastChanged` is the
time the change was recorded, and rows are oldest first by default. `IsLatest` (boolean) is `true` on the most recent
row of each person (the latest change in either stream, so it matches the current state); filter with
`$filter=IsLatest eq true` to get one current row per person. The flag is computed over all history, so it does not
change when other filters or team limits hide rows. Because earlier logins are kept in the history,
a reinvited person shows both logins here.

Team memberships have no history, so `Role` and `RoleName` are the person's **current** role in that row's team
(empty if they no longer hold it).

It is authorized separately, by the rule `webapp.routers.odata:list_github_user_history` (same setup and `extra` as
above; the same `directory:read` scope).

**Excel**:

1. *Data > Get Data > From Other Sources > From OData Feed*.
2. URL: `https://<host>/eurobot/api/odata/GithubUsers` (development: `http://localhost:<port>/api/odata/GithubUsers`,
   with `WEBAPP_ALLOW_BASIC_HTTP=1`). A filter can go in the URL, for example `?$filter=startswith(Team,'<prefix>')`.
3. Choose **Basic** authentication; the user name is the client id and the password is the client secret.
4. In the navigator, select **GithubUsers**, then **Load** (or **Transform Data**). Power Query follows
   `@odata.nextLink`, so you get all rows, not just the first 100.

Notes: Excel remembers credentials per URL (change them in *Data > Get Data > Data Source Settings*); it reads
`$metadata` first, so a 403 there means the scope or the rule is missing. **Power BI** is the same: *Get data > OData
feed*, then Basic.

**Excel troubleshooting**:

- **"Access to the resource is forbidden"**: read the real reason with `curl -u <id>:<secret> <url>`. Over plain HTTP
  it is `Basic authentication requires HTTPS` (development: set `WEBAPP_ALLOW_BASIC_HTTP=1`); otherwise the scope
  (`Missing scope`) or the rule (`Not permitted`) is missing.
- **Stale connection after a server fix**: Power Query caches responses, including `@odata.nextLink`, and credentials
  per URL. Clearing credentials (*Data Source Settings > Clear Permissions*) is not enough. Also clear the cache
  (*Data > Get Data > Query Options > Global > Data Load > Clear Cache*, and the same under *Current Workbook >
  Data Load*), then delete the old query and create it again. A symptom is Excel (or a proxy such as Fiddler) asking
  only for URLs without the `/eurobot` prefix.
- **Pinning the OData version**: a blank query with
  `OData.Feed("<base>/api/odata/GithubUsers", null, [Implementation = "2.0"])` makes Excel use the OData v4 reader,
  which follows `@odata.nextLink` as the server returns it.
- **Checking what the server returns**: `@odata.context` and `@odata.nextLink` must start with the public URL, for
  example `https://<host>/eurobot/api/odata/`:

  ```sh
  curl -s -u <id>:<secret> "https://<host>/eurobot/api/odata/GithubUsers?\$top=1" | grep -o '"@odata[^,]*'
  ```
