"""GitHub Copilot license provisioning (STUB).

Real integration target: GitHub Copilot seat management API
    POST/DELETE /orgs/{org}/copilot/billing/selected_users
See backend/github_sdk.py for an authenticated requests.Session pattern.
"""
from backend.accounts import Provision
from backend.providers.base import ProvisionRequest
from backend.integrations.github_api import GitHubApi
from backend.messaging.outcomes import DONE, NOTHING, Outcome

def provision(ctx, account: ProvisionRequest) -> str:
    # TODO: assign a Copilot seat via the GitHub Copilot billing API.
    ctx.logger.info(f"Sending Invitation to {account.userid}")
    invitation = GitHubApi().invite_by_username(account.userid)
    account.provision_data['invitation_id'] = invitation['id']
    account.provision_data['invited_at'] = invitation['createdAt']
    return Outcome(f"Sent invitation {invitation['id']} at {invitation['createdAt']} to {account.userid}", DONE,
                   'invited', username=account.userid, email=account.email, team=account.team)


def deprovision(ctx, provision: Provision) -> str:
    """Withdraw a pending invitation, or remove an accepted user from the GitHub enterprise."""
    username = provision.data['username']
    api = GitHubApi()

    if provision.status == 'invited':
        keys = [k for k in (provision.data.get('invitation_id'), username) if k]
        invitations = next((found for key in keys if (found := api.find_pending_invitations(key))), [])
        if not invitations:
            return Outcome(f"{username}: no pending invitation (already withdrawn or expired)", NOTHING,
                           'no_invitation', username=username)
        for invitation in invitations:
            api.cancel_invitation(invitation['id'])
        kind, status = 'cancelled_invitation', DONE
        message = f"Cancelled the pending invitation of {username}"
    elif username.lower() in {member['login'].lower() for member in api.get_ent_members()}:
        api.remove_enterprise_member(username)
        kind, status = 'removed', DONE
        message = f"Removed {username} from the GitHub enterprise"
    else:
        kind, status = 'not_member', NOTHING
        message = f"{username} is not a member of the GitHub enterprise (already removed)"
    ctx.logger.info(message)
    return Outcome(message, status, kind, username=username)


def change_team(ctx, provision: Provision, new_team: str) -> str:
    """Move the user to ``new_team`` (an enterprise team slug); updates ``provision.data['team']``."""
    username = provision.data['username']
    old_team = provision.data.get('team')
    if old_team and old_team.lower().removeprefix('ent:') == new_team.lower().removeprefix('ent:'):
        return f"{username} is already in {new_team}"

    if provision.status != 'invited':
        # Add first, so a failure never leaves the user without a team
        api = GitHubApi()
        added = api.add_users_to_ent_team(new_team, [username])
        if isinstance(added, dict) and added.get('message'):
            raise RuntimeError(f"Could not add {username} to {new_team}: {added['message']}")
        if old_team:
            api.remove_users_from_ent_team(old_team, [username])
        message = f"Moved {username} from {old_team or '(none)'} to {new_team}"
    else:
        # Not a member yet: the invitation check will assign the stored team once accepted
        message = f"{username} has a pending invitation; will join {new_team} when accepted"
    provision.data['team'] = new_team
    ctx.logger.info(message)
    return message
