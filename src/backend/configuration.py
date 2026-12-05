import functools
import os
import pathlib

from ruamel.yaml import YAML

from backend import permissions
from backend.accounts import identities

# Cache for data/crowd_users.yml used by user_allowed() when resolving '@group'
# permissions. Initialised here so the global lookup in user_allowed never hits an
# unbound name on first use.
all_users: list = []
all_users_last_update: float = 0


def truthy_env(var_name: str) -> bool:
    return os.environ.get(var_name, '').lower() in ['true', '1', 't', 'y', 'yes']


def read_config(env_var):
    config, config_file = _read_config_core(env_var)
    credentials = _read_config_credentials(config_file)
    kubernetes_servers = _read_config_kubernetes()
    _inject_config_extras(config, credentials, kubernetes_servers)
    return config


def _inject_config_extras(config: dict, credentials, servers):
    for env_name, env_cfg in config.get('environments', {}).items():
        if env_cfg is None:
            env_cfg = config['environments'][env_name] = {}
        if env_name in credentials:
            credentials_object = credentials[env_name]
            if isinstance(credentials_object, str):
                credentials_object = credentials_object.replace('\n', '')
            env_cfg['credentials'] = credentials_object
        if env_name in servers:
            env_cfg['url'] = servers[env_name].get('url')
            env_cfg['cert'] = servers[env_name].get('cert')
            env_cfg['project_name'] = servers[env_name].get('project_name')


def _read_config_kubernetes() -> dict:
    with (pathlib.Path('config') / 'kubernetes_servers.yml').open(encoding='utf8') as f:
        servers = yaml.load(f)
    return servers


def _read_config_credentials(config_file) -> dict:
    with config_file.with_suffix('.credentials.yml').open(encoding='utf8') as f:
        credentials = yaml.load(f)
    return credentials


def _read_config_core(env_var) -> tuple[dict, pathlib.Path]:
    if os.environ[env_var].startswith('/'):
        config_file = pathlib.Path(os.environ[env_var])
    else:
        config_file = pathlib.Path('config') / os.environ[env_var]
    with config_file.open(encoding='utf8') as f:
        config: dict = yaml.load(f)
    return config, config_file


def user_allowed(chat_team_name, chat_user_id, allowed_users):
    """Whether ``chat_user_id`` matches ``allowed_users`` (ids, ``*``, ``@group``); a Slack member id also matches
    through the email or login of the account it is linked to (see :mod:`backend.accounts.identities`)."""
    if _id_allowed(chat_team_name, chat_user_id, allowed_users):
        return True
    return any(_id_allowed(chat_team_name, alias, allowed_users) for alias in identities.slack_aliases(chat_user_id))


def _id_allowed(chat_team_name, chat_user_id, allowed_users):
    global all_users, all_users_last_update
    if '*' in allowed_users:
        return True
    if chat_user_id in allowed_users:
        return True
    allowed_groups = [g[1:] for g in allowed_users if g.startswith('@')]
    if not allowed_groups:
        return False
    if permissions.user_in_groups(chat_user_id, allowed_groups):
        return True

    all_users_file = pathlib.Path('data/crowd_users.yml')
    if not all_users_file.exists():
        return False
    if not all_users or all_users_file.stat().st_mtime != all_users_last_update:
        with all_users_file.open(encoding='utf8') as f:
            all_users = yaml.load(f)
        all_users_last_update = all_users_file.stat().st_mtime
    crowd_users = [user for user in all_users if _get_chat_user_id(user, chat_team_name) == chat_user_id]
    if len(crowd_users) != 1:
        return False
    crowd_user = crowd_users[0]
    user_groups = crowd_user['groups']
    if set(allowed_groups).intersection(user_groups):
        return True
    return False


def check_security(func=None):
    """Gate a click command using the ``permission_rules`` table (see
    ``backend/permissions.py`` and ``scripts/migrate_permissions.py``).

    Looks up the rule for ``func`` (keyed by ``func.__module__:func.__name__``)
    and the command's ``namespace`` argument if it has one (falls back to
    ``permissions.GLOBAL_ENVIRONMENT`` for commands with no per-namespace
    axis), access ``'run'``. Denies by default (fails closed) when no rule
    is configured, rather than silently allowing everyone.
    """
    if func is None:
        return functools.partial(check_security)

    function_name = permissions.function_full_name(func)
    permissions.register_known(function_name)

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        ctx = args[0]
        action_name: str = ctx.obj['security_text'][ctx.command.name]
        action_name_proper = action_name.capitalize()
        environment = kwargs.get('namespace', permissions.GLOBAL_ENVIRONMENT)

        rule = permissions.get_rule(function_name, environment)
        if rule is None:
            ctx.logger.warning(
                f"No permission_rules row for {function_name!r} environment={environment!r} "
                f"access={permissions.DEFAULT_ACCESS!r} - denying by default.")
            ctx.chat.send_text(
                f"No permission rule configured for this command in environment "
                f"`{environment}`; denying by default. Ask an administrator to add one.",
                is_error=True)
            return
        if not user_allowed(ctx.chat.team_name, ctx.chat.user_id, rule['users']):
            ctx.chat.send_text(f"You don't have permission to {action_name}.", is_error=True)
            return
        allowed_channels = rule['channels']
        channel_name = ctx.chat.channel_name
        if not permissions.channel_allowed(allowed_channels, channel_name):
            ctx.chat.send_text(f"{action_name_proper} commands are not allowed in {channel_name}", is_error=True)
            return
        ctx.obj['security_access'] = permissions.DEFAULT_ACCESS
        return ctx.invoke(func, *args, **kwargs)

    return wrapper


yaml = YAML()


def _get_chat_user_id(user, chat_team_name):
    return user.get(f'$slack-user-id.{chat_team_name}', user.get('$slack-user-id'))

