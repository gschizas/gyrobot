"""The Jinja environment shared by the web UI routers."""
import json
import pathlib

from fastapi.templating import Jinja2Templates

from backend.bot_identity import bot_name
from webapp.capabilities import can, required_permission

templates = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / 'templates'))
templates.env.filters['tojson'] = json.dumps
templates.env.globals['can'] = can
templates.env.globals['required_permission'] = required_permission
templates.env.globals['bot_name'] = bot_name
