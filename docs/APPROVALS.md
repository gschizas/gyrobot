# Approval queue

Any command decorated with `requires_approval` (today: `onboard ...` and `offboard`) does not run when issued. It is
validated and queued as a **pending request**, and a designated approver must approve it. Approving re-runs the
original command with the stored parameters. Needs `DATABASE_URL`.

## Life of a request

1. A requester issues the command. The bot checks that they may request it (and in this channel), validates the
   parameters, and replies "Request #N queued for approval".
2. The approvals **notify channel** (always a chat channel, even when the request came from the web UI or API) gets
   "New approval request #N" with the command to approve it, and an email log is sent if configured.
3. An approver runs `approvals approve N`. The command body executes. The result is stored and the requester and the
   notify channel are told. If it fails, the request is marked `failed` with the error.
4. Or an approver runs `approvals reject N`, optionally with a reason.

Requests have the statuses `pending`, `approved`, `executed`, `failed`, `rejected` and `cancelled`.

**Batches.** Several requests queued at once (the bulk pages of the web UI) send one notify-channel message listing
them (`#101-110`) and one request-notice email, instead of one each. Likewise, `approvals approve 92-95` or
`approve all` sends one summary per recipient channel; only failures carry details. The emails are batched too: one
decision digest replaces the per-request `approval` email, and the per-person outcome emails become one digest (all
people for the configured recipients, copying the requesters and the approver; each manager gets only their own
reports). Approving a single request still sends the individual emails.

## `approvals` (alias `approval`)

All subcommands except `cancel` are limited to approvers, in the approve channels. `cancel` works only on requests you
made: the same Slack member id or web/API user id, or the same person through their linked account (email or login).

| Command | Description |
|---|---|
| `approvals list [ids...]` | Pending requests: id, time, requester, command and summary. With ids, those requests whatever their status. |
| `approvals show <id>` | Full detail of one request: status, command, parameters, requester, decision and result. |
| `approvals approve <ids...>` | Approves and executes the requests. |
| `approvals reject <ids...> [-r REASON]` | Rejects pending requests. |
| `approvals cancel <ids...>` | Cancels your own pending requests (status `cancelled`). Open to requesters, not only approvers. |

`ids` accepts numbers (`90`), ranges (`92-95`), comma-separated combinations (`90,92-95,99-100`), several arguments,
or `all` for every pending request. Requests that are not pending are reported and skipped.

You cannot approve your own request, unless self-approval is switched on in the configuration.

## Who may do what

Permissions come from the `permission_rules` table (see [PERMISSIONS.md](PERMISSIONS.md)):

- the rule of each gated command (for example `commands.onboarding.github:onboard_github`) says who may request it
  and from which channels;
- one shared global rule says who may approve, in which channels, whether self-approval is allowed, and which channel
  is the notify channel.

Users accept `*`, a user id, or `@group` (a group in `data/crowd_users.yml`). Channels use the display name including
the `#` or lock prefix, or `*` for any.

### Team admins

Anyone holding a role flagged `is_team_admin` (`onboard role-save --team-admin`) may request the commands that
concern their own teams, even when the command's rule does not list them (the rule must exist, and its channels still
apply). Every team of the request must be one the person administers or below it. The teams come from the
`team` argument (`onboard github|crowd|jetbrains|role`), or from the person's own teams (`offboard`, `onboard slack`,
`onboard github reinvite`; `onboard move` checks both the target and the current teams). Commands without a team
(`onboard role-save`, `onboard azdo link`, `onboard slack unlink`) and people without an account or team stay with
the rules. Approving is not affected. A command opts in with `team_scope=` on `@requires_approval`
(see `backend/team_admin.py`).

**Sibling groups.** Teams on the web page `/onboarding/teams/siblings` (changing them needs the rule
`webapp.routers.teams:manage`) are marked as groups of peers. The admin of a team without sub-teams directly under
a marked team may also request for the other teams without sub-teams directly under it. Nothing is a group until
marked, so unrelated teams (even under the same unmarked parent) stay apart. If the groups or the GitHub team list
cannot be read, only the own teams and below count. Needs migration 0013 (`alembic upgrade head`).

## Writing a gated command

```python
@onboard.command('crowd')
@click.argument('username')
@click.pass_context
@requires_approval(summarize=my_summary, validate=my_validate)
def onboard_crowd(ctx, username):
    ...   # runs only after approval
```

The parameters must be JSON-serialisable. `summarize(params)` returns the one-line description shown to approvers.
`validate(params, ctx)` returns an error text to reject the request before it is queued, and may clean up `params`.
