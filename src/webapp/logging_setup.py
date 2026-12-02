"""File logging for the web application, in the same layout as the chat bot's (``bot_framework.common``).

Writes ``logs/webapp-<LOG_NAME>.log`` (INFO) and ``logs/webapp-<LOG_NAME>.debug.log`` (DEBUG), rotated like the bot's
logs (``LOG_ROLLOVER``, default ``W0``). ``LOGGING.<logger>=LEVEL`` environment variables set per-logger levels.
Safe to call repeatedly (the server may import the application more than once, e.g. with ``--reload``).
"""
import logging
import logging.handlers
import os
import pathlib

FORMAT = '%(asctime)s - %(levelname)s - %(filename)s:%(funcName)s:%(lineno)s %(message)s'
HANDLER_MARK = '_webapp_log_handler'
# uvicorn does not propagate these to the root logger, so the handlers must be attached to them directly
SERVER_LOGGERS = ('uvicorn', 'uvicorn.error', 'uvicorn.access')


def log_name() -> str:
    suffix = os.environ.get('LOG_NAME')
    return f'webapp-{suffix}' if suffix else 'webapp'


def setup_logging() -> None:
    root = logging.getLogger()
    if any(getattr(h, HANDLER_MARK, False) for h in root.handlers):
        return
    root.setLevel(logging.DEBUG)
    for key, value in os.environ.items():
        if key.upper().startswith('LOGGING.'):
            level = logging.getLevelName(value.upper())
            if isinstance(level, int):
                logging.getLogger(key[8:].lower()).setLevel(level)

    logs_path = pathlib.Path('logs')
    logs_path.mkdir(exist_ok=True)
    when = os.environ.get('LOG_ROLLOVER') or 'W0'
    formatter = logging.Formatter(FORMAT)
    handlers = []
    for suffix, level in (('.log', logging.INFO), ('.debug.log', logging.DEBUG)):
        handler = logging.handlers.TimedRotatingFileHandler(
            str(logs_path / f'{log_name()}{suffix}'), when=when, encoding='utf-8')
        handler.setLevel(level)
        handler.setFormatter(formatter)
        setattr(handler, HANDLER_MARK, True)
        handlers.append(handler)

    for handler in handlers:
        root.addHandler(handler)
    for name in SERVER_LOGGERS:
        server_logger = logging.getLogger(name)
        if not server_logger.propagate:
            for handler in handlers:
                server_logger.addHandler(handler)
