# TODO: several teams per person

Preliminary check; nothing here is implemented.

## What already supports several teams

- `team_memberships` (account, team, role) is many-to-many. `onboard role`, the roles pages and
  `storage.list_team_members` use it.
- Team-admin requesting (`storage.get_person_teams`) and the GitHub directory API read memberships, with
  `accounts.team` as the fallback.
- GitHub allows several enterprise teams per user. `GitHubApi.get_ent_team_logins` returns a list per login;
  `onboard github set-email` gives up (leaves the team empty) when there is more than one.

## What assumes a single team

- `accounts.team` is the one canonical team. About 30 places read it:
  - providers: Crowd groups, the JetBrains license team, the GitHub invite team;
  - reports: Azure DevOps sync, `onboard whois`, `onboard github expired`, the account search in the web UI;
  - history: `account_history`, the GitHub history API, `scripts/restore_lost_teams.py`,
    `scripts/fix_missing_canonical_teams.py`.
- Each provision keeps its own `data['team']`: one team per resource.
- Writers set one team: `onboard github|crowd|jetbrains` (through `get_or_create_account`, which only fills an
  empty team), `onboard move` (overwrites it and moves every resource) and `rename_github_team`.

## Decisions needed

1. Is it a primary team plus extra teams, or several equal teams?
2. Does each resource get all the teams? GitHub can have several. Crowd could take the union of the groups.
   JetBrains is one license per person and team, so it would stay on the primary team.
3. What does `move` mean for a person in several teams: replace one team, or all of them?

## Options

### A. Primary team plus extra teams (small, recommended start)

- `accounts.team` stays the primary team; the extra teams are `team_memberships` rows. No migration.
- New `onboard team add|remove <email> <team>` (approval-gated, with a `team_scope`).
- `onboard move` gets `--from <team>` to replace one team; without it, it moves the primary team as today.
- `whois`, `members` and the web users page show all teams.
- `set-email` records every GitHub team as a membership and picks the primary by the deepest-team rule used in
  `fix_missing_canonical_teams.py`, so a person in several teams no longer ends up with none.
- `offboard` and the team-admin scope already look at all memberships.

### B. Memberships are the only source (large)

- Migration moving `accounts.team` into `team_memberships`, then dropping it.
- Every provider, the AzDO and history views, both team scripts and the provision `team` data change.
- Needs a "primary" flag or a rule for the places that still need one team.

### C. Per-resource teams

- Follows what provisions already store (`data['team']`): GitHub and Crowd may hold several, JetBrains one.
- The reports need a rule for "which team is shown".

## Pitfalls

- GitHub membership does not say which team is canonical. Today that is what leaves the team empty.
- Team admin: someone administering one of a person's teams is covered only if all the person's teams are covered.
  Offboarding someone in several teams may need a looser rule.
- Renames and `onboard move` must update memberships too (`rename_github_team` only touches `accounts.team` now).
