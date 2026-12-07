import pathlib
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
import jinja2
from markdownify import markdownify

from backend import bot_identity
from bot_framework.yaml_wrapper import yaml


@dataclass
class EmailConfig:
    mail_server: str
    from_addr: str
    recipients: list[str]
    notify_managers: bool = True


def _load_config():
    config_file = pathlib.Path('config/email.yml')
    if not config_file.exists():
        raise FileNotFoundError(f"{config_file} not found")
    with config_file.open(mode='r', encoding='utf8') as y:
        config = dict(yaml.load(y))
    return EmailConfig(
        mail_server=config['mail_server'],
        recipients=config.get('recipients', []),
        from_addr=config.get('from', 'Gyrobot <gyrobot@localhost>'),
        notify_managers=bool(config.get('notify_managers', True)),
    )


def notify_managers() -> bool:
    """Whether the onboarding/offboarding notices also go to the person's manager (``notify_managers`` in
    ``config/email.yml``, on by default)."""
    try:
        return _load_config().notify_managers
    except FileNotFoundError:
        return False


def configured_recipients() -> list[str]:
    """The log recipients from ``config/email.yml`` (empty if the file or the key is missing)."""
    try:
        return list(_load_config().recipients)
    except FileNotFoundError:
        return []


def send_email_log(template_name, **kwargs):
    """Send a templated email to the configured recipients (or ``to=`` if given)."""
    cfg = _load_config()
    send_email(template_name, to=kwargs.pop('to', cfg.recipients), **kwargs)


def send_email(template_name, to, **kwargs):
    """Send a templated email to ``to`` (address or list). ``subject``, ``from``, ``cc``, ``bcc`` are optional;
    everything else is passed to the template."""
    cfg = _load_config()
    mail_server = cfg.mail_server

    template_loader = jinja2.FileSystemLoader(searchpath="email_templates")
    template_env = jinja2.Environment(loader=template_loader, autoescape=jinja2.select_autoescape(['html']))
    if not template_name.endswith('.html'):
        template_name += '.html'
    template = template_env.get_template(template_name)
    html_part = template.render(**{'bot_name': bot_identity.bot_name(), **kwargs})

    msg = EmailMessage()
    msg['Subject'] = kwargs.get('subject', 'Eurobot Automated Email')
    msg['From'] = kwargs.get('from', cfg.from_addr)
    msg['To'] = to
    for header in ('cc', 'bcc'):
        addresses = kwargs.get(header)
        if addresses:
            msg[header] = addresses if isinstance(addresses, str) else ', '.join(addresses)

    msg.set_content(markdownify(html_part), subtype="plain")
    msg.add_alternative(html_part, subtype="html")

    with smtplib.SMTP(mail_server) as s:
        s.send_message(msg)
