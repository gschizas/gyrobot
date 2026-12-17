# Copilot Instructions

## Project Overview

A multi-platform chat bot (Slack/Mattermost) that integrates with Reddit for subreddit moderation. Commands are implemented as Click CLI subcommands and dispatched from incoming chat messages.

## Running and Building

**Install dependencies** (uses [uv](https://docs.astral.sh/uv/)):
```sh
git submodule update --init   # bot_framework is a submodule
uv sync
# plugin-specific libraries are declared by the plugins themselves; install those for the current env:
uv run python src/plugins.py requirements <env-name> | uv pip install -r -   # see docs/INSTALLATION.md
```

**Database schema** is managed by Alembic (`migrations/`, one history for the whole bot database; models live in
`src/backend/models/`, engines come from `backend.database.get_engine(env_var)`). Migrated so far: everything (`kudos`, `permission_rules`, accounts/provisions/approvals):
```sh
uv run alembic -x env=<env-name> upgrade head   # create/upgrade tables (the baseline is idempotent)
uv run alembic -x env=<env-name> check          # model vs. database drift
```

**Run locally** (loads `.env.d/<name>.env`):
```sh
python src/__main__.py <env-name>
```

**Docker build and run:**
```sh
docker build . --tag eurobot
./run.sh <env-file>         # Linux/macOS
./run.ps1 <EnvironmentFile> # Windows
```

There is no test suite.

## Architecture

```
src/
  __main__.py          # Entry point: loads env, init chat + Reddit, dispatches commands
  chat/                # Chat platform abstraction
    chat_wrapper.py    # Abstract base: ChatWrapper, Conversation, Message
    slack.py           # Slack implementation
    mattermost.py      # Mattermost implementation
    __init__.py        # get_chat_wrapper / get_notification_sender (platform chosen by plugins.py)
  commands/            # Click command definitions (all auto-imported at startup)
    __init__.py        # Defines `gyrobot` root group + ClickAliasedGroup, DefaultCommandGroup
    extended_context.py  # Typed click.Context subclass
    reddit/            # Reddit moderation commands
    openshift/         # OpenShift/Kubernetes deployment commands
    generic/           # Utility commands (binary, unicode, version, etc.)
    onboarding/        # Onboard subcommands (github incl. teams/members lookups, crowd, jetbrains) — package, not a single file
  bot_framework/       # Shared utilities — GIT SUBMODULE (../bot_framework.git)
    common.py          # Logging setup, normalize_text
    praw_wrapper.py    # Reddit OAuth wrapper
    yaml_wrapper.py    # Configured ruamel.yaml instance
  backend/
    configuration.py   # Config/credentials/permissions loading; check_security decorator
    github_api.py       # GitHub API client (GitHubApi class; REST + GraphQL)
    github_provisioning.py  # Pending-invitation check + auto team assignment
    account_storage.py # PostgreSQL persistence for onboarding accounts/provisions
    accounts.py         # Account/Provision dataclasses
    approval.py         # Generic command-approval queue (requires_approval decorator)
    providers/          # Provisioning stubs (github_copilot, jetbrains, crowd, slack_provision)
  state_file.py        # Persistent YAML state context manager
```

**Command dispatch flow:** Chat message → `handle_message()` → `parse_shortcuts()` → `handle_line()` → `click.testing.CliRunner.invoke(gyrobot, args)` (in a thread pool, `max_workers=10`).

**CWD requirement:** Must be run from the **repo root** (not from `src/`). `plugins.py` scans `src/chat` and `src/commands`, and commands read config from `config/`, `data/`, etc. relative to CWD.

**`help` keyword rewriting:** When the first argument after the trigger word is `help`, it is moved to the end as `--help`. So `bot help command` is equivalent to `bot command --help`.

**Platform selection** (`plugins.py`): each `chat/<name>.py` declares its own env vars (`PLUGIN['requires']`) and `priority`; `chat: auto` (default, `config/plugins.yml`) picks the first available by priority, or name one explicitly. A platform module exposes `setup(logger, message_handler)` and `CONVERSATION_CLASS`.

**Command self-registration:** `do_imports()` in `__main__.py` calls `plugins.load_command_plugins()`, which imports each command module that declares a `PLUGIN` dict whose requirements are met; the module-level `@gyrobot.command(...)` decorators then register the commands.

## Key Conventions

### Writing a new command

Register a command by decorating a function with `@gyrobot.command(...)` in any `commands/**/*.py` file. It is auto-discovered at startup.

```python
from commands import gyrobot
from commands.extended_context import ExtendedContext
import click

@gyrobot.command('mycommand', aliases=['mc'])
@click.argument('arg1')
@click.pass_context
def my_command(ctx: ExtendedContext, arg1: str):
    """Short description shown in help"""
    ctx.chat.send_text(f"Result: {arg1}")
```

Use `ExtendedContext` (not plain `click.Context`) for typed access:

| Property | Type | Description |
|---|---|---|
| `ctx.chat` | `Conversation` | Current channel — use for sending responses |
| `ctx.chat.channel_id` | `str` | Channel ID (use for routing responses) |
| `ctx.chat.channel_name` | `str` | Channel display name (used by `check_security`) |
| `ctx.chat.user_id` | `str` | Triggering user's ID |
| `ctx.message` | `Message` | Triggering message (`.text`, `.permalink`, `.timestamp`) |
| `ctx.logger` | `Logger` | Standard Python logger |
| `ctx.subreddit` | `praw.reddit.Subreddit` | Reddit subreddit (may be `None`) |
| `ctx.reddit_session` | `praw.Reddit` | Mod account Reddit session |
| `ctx.bot_reddit_session` | `praw.Reddit` | Alt Reddit account session |

### Sending responses

```python
ctx.chat.send_text("message")                        # plain text
ctx.chat.send_text("error", is_error=True)           # error styling
ctx.chat.send_file(data_bytes, filename="f.txt")     # file upload
ctx.chat.send_code(text)                             # fenced block; sent as <command>.<YYYYMMDD-HHMM>.txt if too long
ctx.chat.send_table("Title", list_of_dicts)          # table (auto-formats)
ctx.chat.send_tables("Title", {"Sheet": list_of_dicts}, send_as_excel=True)
ctx.chat.send_fields("header", [{"color": "#f00", "text": "..."}])
```

Output written to `stdout` (e.g., `print()`) is automatically sent back as a code block via `send_code`, named after the command (e.g. `github-teams.20261029-2006.txt`) and sent as a file if it exceeds the platform's `MAX_TEXT_LENGTH` (Slack/Discord/Telegram; Mattermost and Teams have no limit). Use `send_text` instead of `print` for output that shouldn't be fenced; over-long `send_text` also falls back to a file.

### Plugins (`PLUGIN` declaration)

`plugins.py` knows nothing about individual plugins. A command module (or package `__init__`) or chat platform opts in with a **literal** dict at the top of the file, read via `ast` without importing it:

```python
PLUGIN = {
    'requires': ['SUBREDDIT_NAME'],                 # all env vars must be set
    'requires_any': ['WEGO_EXE', 'WEATHER_URL'],    # at least one
    'requires_files': ['config/github.yml'],        # files that must exist (relative to the repo root)
    'requires_tables': ['kudos'],                   # tables that must exist in the DATABASE_URL database
    'dependencies': ['yfinance>=0.2.43'],           # pip libs private to this plugin
    'priority': 10,                                 # chat platforms only (chat: auto order)
}
```

Submodules inherit their parent package's declaration. Files without `PLUGIN` are helpers. `config/plugins.yml` can set `chat:` and `commands: {enable: [...], disable: [...]}` (a name covers its submodules). Libraries used by only one plugin belong in its `dependencies`, not `pyproject.toml`. The old in-module `ImportError` env checks are now redundant with `requires`.

### Persistent state

Use the `state_file` context manager for per-bot-instance YAML persistence (stored at `data/{path}-{LOG_NAME}.yml`):

```python
from state_file import state_file

with state_file('my-feature') as data:
    data['key'] = 'value'
```

### YAML

Always use `from bot_framework.yaml_wrapper import yaml` (a pre-configured `ruamel.yaml` safe-load instance). Do not instantiate `YAML()` directly unless building new infrastructure.

### Security / permissions

Use the `check_security` decorator from `backend.configuration` to gate commands by user/channel permissions read from `config/*.permissions.yml`.

**Allowed email domains** (`backend/people/email_domains.py`): one shared list, `allowed_email_domains` in `config/organization.yml` (`config/github.yml` is the fallback), used by GitHub onboarding validation and `scripts/backfill_jetbrains.py` (empty = no restriction). Accounts can carry extra addresses in `accounts.metadata['additional_emails']` (`account_storage.find_account_by_any_email` / `add_additional_email`); the JetBrains backfill attaches licenses held by outside-domain emails to an account through `--map external_email,account_email` CSV rows and never creates accounts for them. `--write-email-map FILE` / `--write-team-map FILE` write fresh files to fill in by hand (unmapped outside-domain emails as CSV; JetBrains teams no canonical team maps to as a `jetbrains:` YAML section), refusing to overwrite existing files. `--report-misplaced CSV` lists holders whose canonical team maps to a different JetBrains team than the one they hold a license in (plus canonical teams with no mapping), as console output and a new CSV; report only.

**Web UI rule management** (`/admin/permissions`, `webapp/routers/permissions.py`, `backend/permissions/admin.py`): list/filter, create, edit and delete `permission_rules` rows (users and channels one per line, `extra` as JSON), plus a change history (`permission_rules_history`, migration 0004). Access is governed by the rule `webapp.routers.permissions:manage` (global environment, access `run`, channel `$webui`; seeded by `scripts/migrate_permissions.py` — set the admin user there first). Denies when the rule is missing. The page refuses edits that would remove the acting user's own access and cannot delete or rename its own rule. Saving invalidates only the web process's cache; run `permissions reload` for the chat bot. Re-running `migrate_permissions.py --to-db` overwrites that rule from the script.

### Team selection in the web UI

Wherever a page or form selects a team, use the standard picker (as in onboarding and bulk onboarding): a `<div class="team-cell">` with a text input `class="team-input"` bound to the `team-datalist` (from `_github_team_tree()` + `GitHubApi.flatten_team_tree`), plus a `🌳 .browse-team` button opening the tree modal. Include `_bulk_grid.html` and call `attachTeamPicker(container, options)`; `options` takes `tree` (another tree, e.g. the Crowd one), `multiple: true` (tick several teams, confirm with Done; joined with ", " by default) and `apply(values, input)` for custom handling. Use `multiple` wherever a field holds a list of teams. If the tree can't load, render a plain text input and show `team_tree_error`. Filters use the same picker, and a team filter includes the teams below it (`team_mapping.is_under`).

### Pickers instead of plain text in the web UI

Whenever a field takes its value from something else (a directory, an API, a database table, a fixed set), use a picker, not a plain text input. A plain `<input type="text">` is acceptable only for free-form values with no source to draw from, and it should still carry validation (pattern, blur check) where possible. If a source cannot be loaded, fall back to a text input and show the error (never a dead field). Fetch option lists server-side, cache them (reuse the API's cache or a short TTL), and keep the markup/JS in templates and static files, not inline strings in Python.

Cases that already apply (follow them in every new page):

| Field | Picker |
|---|---|
| Canonical/GitHub team (onboarding form, bulk github/move, roles, role definitions, team mapping form) | Team picker: `team-datalist` + 🌳 tree modal (see "Team selection in the web UI") |
| Crowd group (onboard crowd, bulk crowd) | Same tree picker, fed by `_crowd_group_tree()` |
| Email address (every email field) | LDAP typeahead (`data-email-suggest`, `_ldap_verify.html`) with a directory check; non-blocking (`blocking: false`) where the address need not be a Crowd/JetBrains user (github, bulk move, missing emails) |
| Slack account / members | `_slack_picker.html` (accounts datalist, member filter list) |
| JetBrains team (onboard jetbrains) | `jetbrains_team` field type (list of existing teams) |
| Resource of a team mapping | Radio buttons (fixed set), never text |
| Crowd/JetBrains team a canonical team maps to | Picker of existing teams from `/onboarding/teams/options/<resource>` (cached), appended to the textarea; for Crowd also the group tree (multi-select) |
| Permission rule function, users and channels | Datalists of known functions, users and channels (`permission_form.html`) |
| Fixed choices (role, resource, access) | `<select>` or radio buttons |

Known gaps (still plain text; convert when touched): "Extra Crowd groups" in onboard crowd, GitHub username (only validated on blur), `environment` in the permission form.

**New field types:** before adding a field, ask what the value comes from. If it comes from an existing source, reuse that row's picker; if it comes from a new source, add a picker (a cached `options` route + a datalist or modal, as in the team mapping form), and add a row to this table in the same change. Only fall back to plain text when the value is genuinely free-form.

### Command groups and aliases

- Use `cls=ClickAliasedGroup` for groups that need aliased subcommands.
- Use `cls=DefaultCommandGroup` for groups with a fallback default command.
- Pass `aliases=[...]` to `@group.command(...)` to register shorthand names.

## Reddit Commands (`commands/reddit/`)

Requires `SUBREDDIT_NAME` in env (modules raise `ImportError` at load time otherwise).

### Key helpers (`commands/reddit/common.py`)

Always use these when accepting user input — they handle Slack's link formatting (e.g. `<https://reddit.com/u/foo|foo>`) automatically:

```python
from commands.reddit.common import extract_username, extract_real_thread_id

username = extract_username(raw_arg)       # returns bare username or None if invalid
thread_id = extract_real_thread_id(raw_arg)  # returns bare Reddit base-36 ID
```

`extract_real_thread_id` also resolves Reddit share URLs (`/s/`) by following the redirect.

### Reddit command catalogue

| Command / Group | Env guard | Description |
|---|---|---|
| `modqueue [posts\|comments\|grouped\|length]` | `SUBREDDIT_NAME` | Inspect modqueue; `length` is default subcommand |
| `usernotes <user> [short\|long]` | `SUBREDDIT_NAME` | Show Toolbox usernotes (reads `wiki/usernotes` + `wiki/toolbox`) |
| `nuke thread <id>` | `SUBREDDIT_NAME` | Remove all non-distinguished comments + lock post; stores undo state in `state_file('nuke_thread')` |
| `nuke thread_undo <id>` | `SUBREDDIT_NAME` | Approve comments saved by `nuke thread` |
| `nuke user <username> [timeframe] [-s]` | `SUBREDDIT_NAME` | Remove user's recent comments; uses `bot_reddit_session`; `-s`/`-p` includes posts |
| `nuke ghosts <thread_id>` | `SUBREDDIT_NAME` | Remove comments from deleted accounts |
| `archive <username>` | `SUBREDDIT_NAME` | Submit user profile + all posts/comments to archive.is |
| `history <username>` | `SUBREDDIT_NAME` | Fetch comment history from Pushshift |
| `comment_source <id_or_url>` | `SUBREDDIT_NAME` | Return raw Markdown source of a comment |
| `deleted_comment_source <id...>` | `SUBREDDIT_NAME` | Return source of deleted comments via Pushshift |
| `configure_enhanced_crowd_control` (`order66`) | `SUBREDDIT_NAME` | Manage monitored threads list (`config/enhanced_crowd_control.yml`) |
| `add_domain_tag <url> <#color>` | `SUBREDDIT_NAME` | Tag a domain in Toolbox wiki |
| `add_policy <title>` | `SUBREDDIT_NAME` | Append policy change to mod policy wiki page |
| `youtube_post_info <url>` | `SUBREDDIT_NAME` | Get YouTube channel from a Reddit post |
| `unicode_post <thread_id>` | `SUBREDDIT_NAME` | Dump Unicode codepoints of a post title |
| `make post <thread_id\|NEW> <wiki_page>` | `REDDIT_ALT_USER` | Create/update a post from a wiki page using the alt account |
| `make sticky <thread_id> <wiki_page>` | `REDDIT_ALT_USER` | Create/update a stickied mod comment from a wiki page |

### Reddit-specific patterns

- **Always use `bot_reddit_session`** (alt account) for actions taken *as a mod* on user content (e.g. `nuke user`). Use `reddit_session` (primary mod account) for read-only modqueue/usernote access.
- **Toolbox usernotes** are stored in `wiki/usernotes` as base64-encoded zlib-compressed JSON. The `wiki/toolbox` page holds the color/label config.
- **`configure_enhanced_crowd_control`** stores its state in `config/enhanced_crowd_control.yml` (not `state_file`), keyed by subreddit name. The group's body sets up `ctx.obj['monitored_threads']` for subcommands.
- **`make post`/`make sticky`** wiki page format: first line must be `# Title`, second line blank, rest is body.

---

## OpenShift / Kubernetes Commands (`commands/openshift/`)

### `KubernetesConnection` (`commands/openshift/api.py`)

The standard context manager for all K8s operations. Supports both OpenShift (static bearer token) and Azure AKS (service-principal OAuth2 flow):

```python
from commands.openshift.api import KubernetesConnection

with KubernetesConnection(ctx, namespace) as k8s:
    k8s.apps_v1_api    # AppsV1Api
    k8s.batch_v1_api   # BatchV1Api
    k8s.core_v1_api    # CoreV1Api
    k8s.project_name   # project/namespace name (may differ from env key)
    k8s.port_forward() # context manager for pod port-forwarding
```

Config is read from `ctx.obj['config']['environments'][namespace]`. Set `url: azure` to use AKS auth; otherwise a static bearer token in `credentials` is used. The cert CA file is in `config/<cert>` if `cert` key is present.

### `OpenShiftNamespace` param type (`commands/openshift/common.py`)

Use as `type=` on namespace arguments to validate and normalise against config:

```python
from commands.openshift.common import OpenShiftNamespace

@mygroup.command('do')
@click.argument('namespace', type=OpenShiftNamespace(my_config))
```

Strips `omni-` prefix automatically. Returns lowercase (or uppercase if `force_upper=True`).

### Security pattern for K8s commands

Every secured command follows this exact pattern — set `security_text` in the group body, then decorate the leaf command:

```python
@gyrobot.group('mygroup')
@click.pass_context
def mygroup(ctx: ExtendedContext):
    ctx.ensure_object(dict)
    ctx.obj['config'] = _my_config          # loaded at module level via read_config('MY_ENV_VAR')
    ctx.obj['security_text'] = {'do': 'do the thing', 'list': 'list things'}

@mygroup.command('do')
@click.argument('namespace', type=OpenShiftNamespace(_my_config))
@click.pass_context
@check_security                             # MUST come after @click.pass_context
def do_the_thing(ctx: ExtendedContext, namespace):
    with KubernetesConnection(ctx, namespace) as k8s:
        ...
```

### OpenShift/K8s command catalogue

| Command / Group | Env guard | Description |
|---|---|---|
| `deployment list\|pause\|resume <ns>` | `OPENSHIFT_DEPLOYMENT` | List/pause/resume all Deployments in a namespace |
| `cronjob list\|pause\|resume\|disable\|enable <ns> [name]` | `OPENSHIFT_CRONJOB` | Manage CronJobs; `pause`/`resume` use a stack in `data/cronjob-stack-<ns>.yml` |
| `scaledown [do] <ns>` | `OPENSHIFT_SCALEDOWN` | Scale all Deployments + StatefulSets to 0 replicas |
| `deploy <ms> <ver> <src> <tgt> <dry>` | `DOCKER_DEPLOY_CONFIGURATION` | Docker image promotion (stub — currently returns "Not implemented") |

### Cronjob pause/resume stack

`cronjob pause` pushes the list of currently-running cronjob names onto a YAML stack at `data/cronjob-stack-<namespace>.yml`. `cronjob resume` pops the most recent entry and re-enables only those. This preserves pre-existing suspensions.

### Cron descriptor localisation

`cronjob.py` patches `cron_descriptor.ExpressionDescriptor.get_month_description` to support Greek accusative month names. Cron descriptions use 24-hour time. Locale is detected from `locale.getlocale()`.

### `rangify` utility (`commands/openshift/common.py`)

Merges sorted lists of indexed Kubernetes resource names into range notation (e.g. `pod[0], pod[1], pod[2]` → `pod[0-2]`). Useful when reporting batch results.

### OpenShift `mock` command (`commands/openshift/mock.py`)

Manages microservice mock status by running `oc set env` via subprocess. Config (`MOCK_CONFIGURATION`) defines environments, valid status names, env-var shortcuts, and `vartemplate` string-substitution variables. Uses `api_obsolete_3.do_login/do_logout` for OpenShift CLI auth (not `KubernetesConnection`). Passwords in env-var output are automatically masked.

### OpenShift `actuator` command (`commands/openshift/refresh_actuator.py`)

Reaches Spring Boot Actuator endpoints inside pods via Kubernetes port-forward (using the `<pod-name>.pod.<project>.kubernetes` DNS trick from `KubernetesConnection.PortForward`). Calls `/actuator/env` before and after `/actuator/refresh` and diffs the results. Requires `OPENSHIFT_ACTUATOR_REFRESH`.

---

## Generic Commands (`commands/generic/`)

No env guards — always loaded.

| Command | Description |
|---|---|
| `binary` (`b`) | Decode space-separated 8-bit binary strings to text |
| `unicode <text>` | Dump Unicode codepoints of text to a file |
| `version` | Show `git describe --all --long` output |
| `path` | Show `PATH` environment variable |
| `uptime` | Show server and process uptime via `psutil` |
| `disk_space` | Show disk usage with a Unicode block progress bar |
| `disk_space_ex` | Show disk usage via `duf` (must be installed) |
| `fortune` | Run `/usr/games/fortune` |
| `joke` | Fetch a dad joke from icanhazdadjoke.com (respects `ALT_PROXY` env var) |
| `urban_dictionary` (`ud`) | Look up first Urban Dictionary definition |
| `youtube_info <url>` | Fetch YouTube oEmbed metadata |
| `covid` (`covid19`, `covid_19`) | COVID-19 stats from local `data/owid-covid-data.json`; country lookup via `countries.json` |
| `stocks` (`stock`, `stonk`) | Stock info via `yfinance`; uses Slack mid-dot `·` for ticker dots |
| `crypto <symbol...>` | Crypto price from cryptocompare.com |

---

## Other Commands

### `weather` / `w` (`commands/weather.py`)

Env guard: `WEGO_EXE` or `WEATHER_URL` (raises `ImportError` if neither present).

Remembers last location per user in `state_file('weather')`. Two rendering modes:
- **`WEGO_EXE`**: runs the `wego` binary, captures ANSI terminal output, renders it to a PNG via `pyte` (terminal emulator) + Pillow. Requires `WEATHER_FONT` env var pointing to a TTF font file.
- **`WEATHER_URL`** (default `http://wttr.in/`): fetches a pre-rendered PNG directly.

Easter eggs: `brexit`/`pompeii` → sends `img/weather/lava.png`.

### `convert <value> <from> to <to>` (`commands/convert.py`)

Unit conversions use `convert.json` (ratio table relative to a standard unit). Currency conversions fall through to cryptocompare.com. Handles feet/inches shorthand (`5'10"` → inches).

### `roll` group (`commands/roll.py`)

Dice rolling with NdS+B notation (e.g. `roll 2d6+3`). Subcommands: `magic8` (Magic 8-Ball), `statline [drop1]` (4d6 drop-lowest × 6 for RPG stats). `cointoss` is a separate top-level command.

### `kudos` group (`commands/kudos.py`)

Env guard: `DATABASE_URL` (PostgreSQL via SQLAlchemy; model `backend/models/kudos.py`).

- **`kudos @user [reason]`** (default): records kudos in DB, randomly appends an emoji gift (75% chance). Parses Slack `<@USER_ID|name>` mentions via `EXTRACT_SLACK_ID` regex.
- **`kudos view [days] [channel] [-g] [-t|-x|-v|-i]`**: leaderboard for last N days (default 14). Output formats: text table, Excel, PNG image, or MP4 video (retro arcade high-score animation using imageio + Pillow + Amstrad CPC464 font from `img/kudos/`).

Assets required: `img/kudos/wallpaper.jpg`, `img/kudos/amstrad_cpc464.ttf`.

### Approval queue (`backend/approval.py`, `commands/onboarding/`, `commands/approvals.py`)

Env guard: `DATABASE_URL` (PostgreSQL via SQLAlchemy; the schema is created by `alembic upgrade head`). Permissions come from the `permission_rules` table, so there is no separate approvals config file.

A generic **command-approval queue**. Decorate any command with `@requires_approval` (placed *below* `@click.pass_context`) to make invoking it enqueue a pending request instead of running. Designated approvers act on the queue via the `approvals` group; approval re-invokes the original command body.

```python
from backend.approval import requires_approval

@onboard.command('crowd')
@click.argument('username')
@click.argument('team')
@click.pass_context
@requires_approval(summarize=my_summary_fn, validate=my_validate_fn)
def onboard_crowd(ctx, username, team):
    ...  # only runs after approval
```

- The decorator sets `ctx.obj['_approved_execution']` during approved re-invocation; otherwise it serializes `ctx.params` (must be **JSON-serializable**) into the `approval_requests` table.
- `summarize(params) -> str` builds the human-readable one-liner; `validate(params) -> str|None` rejects bad requests before queuing.
- `execute_approved(approver_ctx, row)` rebuilds a `click.Context` for the stored command and invokes the real body, returning a result string stored on the request.

`commands/onboarding/` is a **package** (`__init__.py` + `crowd.py`, `github.py`, `jetbrains.py`), not a single file. `onboard` is a group; each resource has its own subcommand with its own positional args (no `--flag` selection):

| Command / Group | Description |
|---|---|
| `onboard github [add] <username> <email> <team> [--role <role>]` | Queue a GitHub Copilot license invite + team assignment; optional `--role` (a key from the `roles` table) is stored in `team_memberships`; `add` is the default subcommand of the `onboard github` group; `validate` checks the GitHub user/team exist, the role and the email domain |
| `onboard github check` | Manually reconcile pending GitHub invitations: auto-assigns accepted users to their team (also the target of a scheduled/manual re-check, not gated by approval); hidden alias `onboard github_check` |
| `onboard github cancel <login\|email\|invitation_id>` | Queue withdrawal of a pending GitHub invitation (approval-gated); hidden alias `onboard github_cancel` |
| `onboard github expired [team_prefix] [-x]` | List invitations that expired unaccepted (read from the database, since GitHub no longer has them); not gated by approval |
| `onboard github whois <username>` | Reverse lookup: GitHub provisions (any status) for a username, with the account each belongs to; not gated by approval |
| `onboard github set-email <username> <email>` | Record the email of a GitHub member unknown to the bot (account + `active` provision); approval-gated; also driven by the web UI page `/onboarding/github/missing-emails` |
| `onboard role <email> <team> <role\|none>` | Queue setting (or clearing, with `none`) the role of a person in a canonical team; validates the role is offered for the team |
| `onboard role-save <key> <name> [--team-admin] [--active/--retired] [--prefix P]` | Queue creating/updating a role definition; a `--prefix` limits it to that canonical team and the teams below it |
| `onboard whois <email>` | Show everything stored about a person (account, provisions, history); aliases `info`, `show`, `lookup`; not gated by approval |
| `onboard crowd <username> <team>` | Queue a Crowd entry |
| `onboard jetbrains <email> <team_name>` | Queue a JetBrains IntelliJ IDEA license; `team_name` is a canonical team (mapped via the team mapping) or a JetBrains team name/slug/id; validation checks the team has a free license |
| `jetbrains teams` / `jetbrains members [team] [-x]` | List JetBrains teams / the licenses (assigned and free, with a status column) of a team or of all teams; JetBrains has no invitations |
| `onboard slack <email> <member_id...>` | Queue Slack workspace membership |
| `offboard <email>` | Queue removal of all active provisions for the account (looked up by email) **and** Slack deactivation |
| `onboard azdo report [-x]` / `onboard azdo users [team]` / `onboard azdo whois <email>` / `onboard azdo link <azdo email> <account email>` | Azure DevOps reporting (aliases `onboard devops`, `onboard azuredevops`; `commands/onboarding/azdo.py`, plugin needs `config/azdo.yml`, config in `config/azdo.yml` + `.credentials.yml`, see `docs/AZURE_DEVOPS.md`): users per canonical team and access level (+ cost), read via `backend/integrations/azdo_api.py` (PAT or Entra service principal), matched to accounts by email in `backend/integrations/azdo_sync.py`, which also stores an `onboard azdo` provision snapshot per account (resource key `onboard azdo`; its provider does nothing, users come from Entra ID). `link` adds an additional email and is approval-gated. `onboard ado` is a joke command about ActiveX Data Objects |
| `approvals list` | List pending requests (approvers only) |
| `approvals show <id>` | Full detail of one request |
| `approvals approve <id...>` / `approvals approve all` | Approve + execute requests (self-approval blocked unless `allow_self` in config) |
| `approvals reject <id...> [-r reason]` / `approvals reject all` | Reject pending requests |

Account/provisioning state is persisted to PostgreSQL via `backend/accounts/storage.py` (`ProvisionRequest`/`Provision` dataclasses defined in `backend/accounts.py`): `create_account`, `get_account(_by_email)`, `set_provision_status`, `get_active_provisions`, `get_pending_provisions`. This is what backs `offboard`'s "all active provisions" lookup and `github_check`'s invite-status polling.

Provisioning itself is delegated to providers in `backend/providers/` (`github_copilot`, `jetbrains`, `crowd`, `slack_provision`), each exposing `provision/deprovision` (or `deactivate` for Slack) via `PROVIDERS` (keys `github`/`jetbrains`/`crowd`/`slack`) and `RESOURCE_LABELS`. Most are still stubs (`# TODO` marking the real integration), but `github_copilot.provision` now performs a **real** GitHub invite via `GitHubApi.invite_by_username`, and `github_provisioning.check_github_invitations()` performs real polling/team-assignment via the GitHub GraphQL API. `jetbrains` is real too, via `backend/integrations/jetbrains_api.py` (`JetBrainsApi`): `provision` assigns a free license of the team, `deprovision` revokes the user's licenses (JetBrains refuses within 30 days of assignment, so `offboard` reports FAILED and can be re-run), `change_team` transfers the licenses. Assignment sends empty first/last names for now.

**Security (database-driven, like `check_security`).** All permissions come from the `permission_rules` table (edited on `/admin/permissions`; seeded by `scripts/migrate_permissions.py`). Approval-queue rules use the access levels `run` (rule keyed by the gated command's `module:function`; the same access `check_security` uses) and `approve` (rule keyed by the sentinel `backend.approval:_global`, which also governs `approvals list/show/approve/reject`; migration 0008 renamed the former `default`/`requester`/`approver` roles, migration 0009 renamed the column `role` to `access` so it is not confused with the roles people hold in a team). A rule's function name may end in `*` (wildcard; the longest match wins, an exact name overrides it), and `@name` in `users` refers to a group from the `permission_groups` table (`/admin/permissions/groups`). Each rule has `users` + `channels` (who may act and where; `$webui`/`$api` are implied, see `permissions.channel_allowed`); the approver rule's `extra` holds `notify_channel` (where new pending requests are announced) and `meta.allow_self`. Users accept `*` / Slack id / LDAP username / API client id / `@group` (via `user_allowed`); channels use the display name incl. `#`/`🔒` prefix, or `*` for any. The helpers are `security_check(ctx, access, function_name, action)` and the `@check_approval_security(access=...)` decorator (access is `ACCESS_REQUEST`/`ACCESS_APPROVE`; reads the action label from `ctx.obj['security_text']`, like `check_security`). The decorators register their functions in `permissions.KNOWN_RULES`, so `/admin/permissions` lists the ones that still have no rule.

---

## Backend (`backend/`, `bot_framework/`)

### `backend/configuration.py` — config loading and security

`read_config(env_var)` is called at **module load time** (not per-request), so config is cached for the process lifetime. Restart the bot to pick up config file changes.

`read_config(env_var)` loads a composite config from four sources and merges them into one dict:

| Source | Path pattern | Contents |
|---|---|---|
| Core config | `config/$ENV_VAR` or absolute path | `environments:` dict keyed by env name |
| Credentials | `<config>.credentials.yml` | Per-environment credentials |
| Permissions | `<config>.permissions.yml` | Per-environment `users:` and `channels:` lists |
| Kubernetes servers | `config/kubernetes_servers.yml` | Per-environment `url:`, `cert:`, `project_name:` |

`user_allowed(team_name, user_id, allowed_users)` checks against:
- `'*'` — allow all
- Literal user ID — direct match
- `@group` prefix — checks membership in `data/crowd_users.yml` (loaded lazily, re-read when file mtime changes)

`check_security` decorator reads `ctx.obj['security_text'][ctx.command.name]` for the human-readable action name, then validates both user and channel before calling the wrapped function.

### `backend/integrations/github_api.py` — GitHub API client (`GitHubApi` class)

Lazy-initialised `requests.Session` configured from `config/github.yml` (GitHub App signing key, client id/secret, enterprise, organization, personal access token). Mixes REST (v2022-11-28) and GraphQL calls. Key methods:
- `get_org_teams()` / `get_ent_teams()` — org-level vs. enterprise-level teams
- `get_org_team_members(team)` / `get_ent_team_members(team)` — members of a specific team
- `get_org_members()` / `get_ent_members()` — all org/enterprise members
- `get_org_invitations()` / `get_pending_invitations()` — pending invitations
- `get_user_details(username)` / `get_sso_identity(username)` — user lookup + SSO identity
- `list_enterprise_members()` / `build_member_query(...)` / `extract_verified_emails(...)` — GraphQL enterprise member listing with verified emails
- `add_users_to_ent_team(team_name, usernames)` — assign accepted users to an enterprise team
- `invite_by_username(username)` / `invite_by_email(email)` — send enterprise invitations (via GraphQL mutation `_run_invite_mutation`)

Used by `commands/onboarding/github.py` (`onboard github teams` renders the enterprise team hierarchy as a tree; also validate + invite) and `backend/github_provisioning.py` (poll invitations, auto-assign teams).

### `backend/github_provisioning.py` — GitHub invitation polling

`check_github_invitations()` reads `invited`-status provisions from `account_storage`, checks each against `GitHubApi.get_pending_invitations()`, and once accepted (user appears in `get_ent_members()`), calls `add_users_to_ent_team` and flips the provision status to `assigned`. Returns a summary dict (`total_pending`, `accepted_and_assigned`, `failed`, `errors`) consumed by the `onboard github_check` command.

### `backend/accounts/storage.py` / `backend/accounts.py` — onboarding persistence

`account_storage.py` is a SQLAlchemy-backed store (models in `backend/models/accounts.py`, env: `DATABASE_URL`) for the `ProvisionRequest`/`Provision` dataclasses defined in `accounts.py`. Key functions: `create_account`, `get_account`, `get_account_by_email`, `get_or_create_account`, `update_account`, `set_provision_status`, `get_provision`, `get_pending_provisions(resource, status)`, `get_account_provisions`, `get_active_provisions`. Used throughout `commands/onboarding/` and `github_provisioning.py` to track multi-stage provisioning (invited → accepted → assigned / active).

### `bot_framework/praw_wrapper.py` — Reddit OAuth

Handles the OAuth2 authorization-code flow on first run, then persists the refresh token to `.refreshtoken/<user_agent_key>.refresh_token`. On subsequent runs it loads the token from file and constructs an authenticated `praw.Reddit` instance without prompting. The key is derived from the second `:`-delimited segment of the user-agent string.

Env vars: `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`. First-run requires interactive browser visit.

### `bot_framework/common.py` — logging and text utilities

`setup_logging(extra_name, when)` creates two rotating log handlers (`.log` at INFO, `.debug.log` at DEBUG) under `logs/`, plus a coloured stdout handler when running in a TTY. Log level per-logger is overridden by `LOGGING.<logger_name>` env vars.

`normalize_text(text)` applies Unicode NFKD normalisation, strips combining diacritics (U+0300–U+0380), then applies the Unicode confusables table (downloaded from `ftp.unicode.org` on first use to `confusables.txt`) to map lookalike characters to their ASCII equivalents. Used in trigger-word matching so that Unicode lookalike characters can't be used to bypass the bot prefix.

### `bot_framework/yaml_wrapper.py`

A single shared `ruamel.yaml` YAML (safe, Unicode, non-flow) instance exported as `yaml`. **Always import this** rather than creating a new `YAML()` instance — unless you're writing infrastructure code that needs different settings (e.g. `cronjob.py` and `mock.py` use their own instances for round-trip preservation).

### `commands/openshift/api_obsolete_3.py` — legacy OC CLI auth

Used only by `mock.py`. Invokes the `oc` and `az` CLI binaries via `subprocess` instead of the Kubernetes Python client. `do_login` returns `(is_azure, prefix, project_name, result_text, should_exit)`. Always call `do_logout` after to clean up the oc session.

---

## Chat Platform Implementations (`chat/`)

### `chat/slack.py` — Slack (production)

Uses `slack-bolt` with Socket Mode (`SLACK_APP_TOKEN` + `SLACK_BOT_TOKEN`). The `app` object is module-level — imported once at startup.

**In-process caches** (module-level dicts, not invalidated):
- `users_cache[user_id]` — user info from `users.info`
- `teams_cache[team_id]` — team info from `team.info`
- `channels_cache[team_id][channel_id]` — channel display name

Channel names are prefixed: `#` for public, `🔒` for private, `🧑` for DMs (with full participant list).

**`send_table`**: sends as Excel if `send_as_excel=True` **or** if `SEND_TABLES_AS_EXCEL` env var is truthy — a global override for environments where file uploads of `.txt` are unwanted.

**`send_ephemeral`**: only visible to the triggering user. Currently unused by any command.

**`send_fields`**: uses Slack legacy `attachments` API (colored sidebar blocks). Used by `usernotes` for color-coded notes.

**Filtered event subtypes**: `message_deleted`, `message_replied`, `file_share`, `bot_message`, `slackbot_response` are silently ignored.

### `chat/mattermost.py` — Mattermost (partial)

Uses `mattermostdriver` with WebSocket event loop (`init_websocket`). Requires `MATTERMOST_API_URL` + `MATTERMOST_API_TOKEN`.

**Incomplete implementation** — `send_file`, `send_fields`, `send_blocks`, `get_user_info`, `get_team_info` are stubs (`pass`). Tables are sent as Markdown pipe format inline (not as file uploads). `send_ephemeral` uses the Mattermost ephemeral post API (text only, no blocks). Permalink is always empty string.

The hardcoded `"eurobot test"` message triggers a test table response (development artifact, not a real command).

---

## Configuration Files

All runtime config lives outside the repo under mounted volumes:

| Path | Purpose |
|---|---|
| `config/<name>.yml` | Main config (environments, etc.) |
| `config/<name>.credentials.yml` | Credentials per environment |
| `config/<name>.permissions.yml` | User/channel permissions per environment |
| `config/kubernetes_servers.yml` | Kubernetes cluster URLs |
| `data/crowd_users.yml` | User directory for group-based permissions |
| `.env.d/<name>.env` | Environment variables for a bot instance |

## Environment Variables

**Core / startup:**

| Variable | Purpose |
|---|---|
| `BOT_NAME` | Trigger word(s) (space-separated; first is primary) |
| `LOCALE` | Locale string passed to `locale.setlocale` at startup (e.g. `el_GR.UTF-8`) |
| `LOG_NAME` | Suffix for log filenames and `state_file` paths |
| `LOG_ROLLOVER` | Log rotation interval passed to `TimedRotatingFileHandler` (default `W0`) |
| `SHORTCUT_WORDS` | YAML filename under `data/` with command shortcuts |
| `DEBUG` | Show full tracebacks in chat error responses |
| `PERSONAL_DEBUG` | Channel ID to DM full error tracebacks to |
| `LOGGING.<name>` | Override log level for a named logger (e.g. `LOGGING.kubernetes=WARNING`) |

**Chat platforms:**

| Variable | Purpose |
|---|---|
| `SLACK_APP_TOKEN` + `SLACK_BOT_TOKEN` | Activates Slack platform |
| `SEND_TABLES_AS_EXCEL` | If truthy, all `send_table` calls send `.xlsx` instead of `.txt` |
| `MATTERMOST_API_TOKEN` + `MATTERMOST_API_URL` | Activates Mattermost platform |

**Reddit:**

| Variable | Purpose |
|---|---|
| `REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET` | Reddit OAuth app credentials |
| `SUBREDDIT_NAME` | Subreddit to moderate (enables all `commands/reddit/` modules) |
| `REDDIT_ALT_USER` | Enables alt mod account (`bot_reddit_session`); used for `make post/sticky` |
| `REDDIT_POLICY_SUBREDDIT` | Subreddit for `add_policy` (default: `SUBREDDIT_NAME`) |
| `REDDIT_POLICY_PAGE` | Wiki page for `add_policy` (default: `mod_policy_votes`) |

**OpenShift / Kubernetes:**

| Variable | Purpose |
|---|---|
| `OPENSHIFT_DEPLOYMENT` | Config file path for `deployment` commands |
| `OPENSHIFT_CRONJOB` | Config file path for `cronjob` commands |
| `OPENSHIFT_SCALEDOWN` | Config file path for `scaledown` commands |
| `OPENSHIFT_ACTUATOR_REFRESH` | Config file path for `actuator` commands |
| `MOCK_CONFIGURATION` | Config file path for `mock` commands |
| `DOCKER_DEPLOY_CONFIGURATION` | Config file path for `deploy` command |
| `NO_PROXY` | Passed to `kubernetes.client.Configuration.no_proxy` |
| `AZ_CLI_EXECUTABLE` | Path to `az` binary (default: `az`) |

**Other commands:**

| Variable | Purpose |
|---|---|
| `WEGO_EXE` | Path to `wego` binary for `weather` (enables ANSI→PNG rendering) |
| `WEATHER_URL` | Base URL for `weather` PNG fetch (default: `http://wttr.in/`) |
| `WEATHER_FONT` | Path to TTF font file used by the ANSI→PNG renderer |
| `ALT_PROXY` | HTTP proxy for `joke` command |
| `MIGRATIONS_DATABASE_URL` | Optional DSN (another database role that owns the tables) used by Alembic instead of `DATABASE_URL` |
| `DATABASE_URL` | PostgreSQL DSN for the whole bot database (SQLAlchemy): `kudos`, the approval queue, accounts/provisions and `permission_rules`; used at runtime by `onboard`/`offboard`/`approvals` (not a plugin gate for `onboard`). `MIGRATIONS_DATABASE_URL` optionally overrides it for Alembic |
