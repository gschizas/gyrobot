#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import concurrent.futures
import locale
import logging
import os
import re
import signal
import sys
import traceback

import click.testing
import praw
import requests
from backend import bot_identity
from backend.secret_store import environment_name, load_environment

import chat.chat_wrapper
import commands
from backend.messaging.email_logging import send_email_log
from background_tasks import init_background_tasks, shutdown_background_tasks
from bot_framework.common import normalize_text
from bot_framework.common import setup_logging
from bot_framework.praw_wrapper import praw_wrapper
from bot_framework.yaml_wrapper import yaml
from chat import get_chat_wrapper, get_notification_sender, get_notification_table_sender
from chat.chat_wrapper import ChatWrapper, Conversation, Message

locale.setlocale(locale.LC_ALL, os.environ.get('LOCALE', ''))


def do_imports():
    import plugins
    plugins.load_command_plugins()


logger: logging.Logger
chat_obj: ChatWrapper
reddit_session: praw.Reddit = None
bot_reddit_session: praw.reddit.Reddit = None
subreddit: praw.reddit.Subreddit = None
subreddit_name: str | None
trigger_words: list
shortcut_words: dict
bot_name: str
runner: click.testing.CliRunner
executor: concurrent.futures.ThreadPoolExecutor
shutdown_done: bool


def init():
    global chat_obj, logger, subreddit_name, shortcut_words, bot_name, trigger_words, executor
    global reddit_session, bot_reddit_session, subreddit
    global runner
    runner = click.testing.CliRunner()
    runner.mix_stderr = True
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=10)

    trigger_words = bot_identity.trigger_words(required=True)
    bot_name = trigger_words[0]
    if 'SHORTCUT_WORDS' in os.environ:
        with open('data/' + os.environ['SHORTCUT_WORDS']) as sf:
            shortcut_words = dict(yaml.load(sf))
    else:
        shortcut_words = {}

    chat_obj = get_chat_wrapper(logger, trigger_words[0], handle_message)
    from backend.messaging import notifications
    notifications.set_sender(get_notification_sender(bot_name))
    notifications.set_table_sender(get_notification_table_sender(bot_name))
    _init_reddit()


def _init_reddit():
    global subreddit_name, reddit_session, subreddit, bot_reddit_session
    subreddit_name = os.environ.get('SUBREDDIT_NAME')
    if subreddit_name:
        base_user_agent = 'python:gr.terrasoft.reddit.slackmodbot'
        user_agent = f'{base_user_agent}-{subreddit_name}:v0.4 (by /u/gschizas)'
        reddit_session = praw_wrapper(user_agent=user_agent, scopes=['*'])
        subreddit = reddit_session.subreddit(subreddit_name)
        if 'REDDIT_ALT_USER' in os.environ:
            alt_user = os.environ['REDDIT_ALT_USER']
            alt_user_agent = f'{base_user_agent}-{subreddit_name}-as-{alt_user}:v0.4 (by /u/gschizas)'
            bot_reddit_session = praw_wrapper(user_agent=alt_user_agent,
                                              prompt=f'Visit the following URL as {alt_user}:',
                                              scopes=['*'])


def handle_message(message: chat.chat_wrapper.Message):
    global trigger_words, chat_obj

    text_lines = parse_shortcuts(message.text)  # one message may contain multiple commands
    for text_line in text_lines:
        handle_line(text_line, message)


def parse_shortcuts(text):
    global shortcut_words
    text_lines = [text]
    typed_text = normalize_text(text).strip().lower().split()
    if not typed_text:
        return []
    first_word = typed_text[0]
    if first_word in shortcut_words:
        replaced_words = shortcut_words[first_word]
        if all([isinstance(w, str) for w in replaced_words]):  # shortcut definition is a list of all strings
            typed_text = replaced_words + typed_text[1:]
            first_word = typed_text[0]
            text = ' '.join(replaced_words) + ' ' + ' '.join(text.split()[1:])
            text_lines = [text]
        elif all([type(w) is list for w in replaced_words]) and \
                all([all([isinstance(ww, str) for ww in w]) for w in replaced_words]):
            # shortcut definition is a list of lists and each of them is a list of strings
            first_word = replaced_words[0][0]
            text_lines = [' '.join(replaced_words_line) for replaced_words_line in replaced_words]
        else:
            logger.critical(f'Bad format for shortcut {first_word}')
    if not any([first_word == trigger_word for trigger_word in trigger_words]):
        return []
    return text_lines


def handle_line(text, message):
    global chat_obj, trigger_words
    logger.debug(f"Triggerred by {text}")
    line = ' '.join(text.split()[1:])
    line = precmd(line)
    args = line.split()
    if args[0].lower() == 'help':
        args.pop(0)
        args.append('--help')
    commands.gyrobot.name = trigger_words[0]
    context_obj = {
        'chat_wrapper': chat_obj,
        'logger': logger,
        'subreddit': subreddit,
        'reddit_session': reddit_session,
        'bot_reddit_session': bot_reddit_session,
        'message': message
    }
    executor.submit(run_command, runner, args, context_obj)
    # run_command(runner, args, context_obj)


def run_command(a_runner, args, context_obj: dict):
    result = a_runner.invoke(commands.gyrobot, args=args, obj=context_obj, catch_exceptions=True)
    current_message: Message = context_obj['message']
    current_chat: Conversation = current_message.conversation
    channel_id = current_chat.channel_id
    if result.exception:
        logger.error(f"Error while running command {args}: {result.exception!r}")
        if 'DEBUG' in os.environ:
            error_text = ''.join(traceback.format_exception(*result.exc_info))
        elif 'PERSONAL_DEBUG' in os.environ:
            error_text = str(result.exception)
            exception_full_text = ''.join(traceback.format_exception(*result.exc_info))
            current_chat.send_file(filename='error.txt', file_data=exception_full_text.encode(),
                                   channel=os.environ['PERSONAL_DEBUG'])
            current_chat.send_text(f"Exception caused by {current_message.permalink}", is_error=True,
                                   channel=os.environ['PERSONAL_DEBUG'])
        else:
            error_text = str(result.exception)
        if len(error_text) < 2 ** 9:
            current_chat.send_text(f"```\n:::Error:::{error_text}```\n", is_error=True, channel=channel_id)
        else:
            current_chat.send_file(filename='error.txt', file_data=error_text.encode(), channel=channel_id)

    if result.output != '':
        current_chat.send_code(result.output.strip(), name=_command_name(args), channel=channel_id)


def _command_name(args: list[str]) -> str:
    """Name of the command in ``args`` for file names, e.g. ``['github', 'teams', 'corp']`` -> ``github-teams``."""
    names, command = [], commands.gyrobot
    for arg in args:
        command = getattr(command, 'commands', {}).get(arg)
        if command is None:
            break
        names.append(arg)
    return '-'.join(names) or (args[0] if args else '')


def precmd(line):
    """Convert the beginning part of the input string line to lowercase.
    The “beginning part” is defined as the longest prefix composed only of alphanumeric characters and underscores.
    The rest of the string will remain unchanged."""
    match = re.match('^[_A-Za-z0-9]*', line)
    if match:
        matched_part = match.group(0)
        return matched_part.lower() + line[len(matched_part):]
    else:
        return line


def default(line):
    instant_answer_page = requests.get("https://api.duckduckgo.com/", params={'q': line, "format": "json"})
    instant_answer = instant_answer_page.json()
    if isinstance(instant_answer["Answer"], str) and instant_answer["Answer"]:
        chat_obj.send_text(instant_answer["Answer"])
        if 'Image' in instant_answer:
            chat_obj.send_text(instant_answer['Image'])
    elif instant_answer["AbstractText"]:
        chat_obj.send_text(instant_answer["AbstractText"])
        if 'Image' in instant_answer:
            chat_obj.send_text(instant_answer['Image'])
    elif instant_answer['RelatedTopics']:
        topic = instant_answer['RelatedTopics'][0]
        chat_obj.send_text(topic['Text'])
        if 'Icon' in topic:
            chat_obj.send_text(topic['Icon']['URL'])
    else:
        chat_obj.send_text(
            f"```I don't know what to do with {line}.\nTry one of the following commands:\n```",
            is_error=True)


def do_exit():
    global shutdown_done
    if shutdown_done:
        return
    shutdown_done = True
    logger.warning("Stopping...")
    shutdown_background_tasks()
    send_email_log("stopping", bot_name=bot_name)


def do_kill(signum, frame):
    logger.warning(f"Received signal {signum}. Stopping...")
    raise SystemExit(0)  # let it unwind through main()'s finally instead of calling do_exit() here too


def main():
    global logger
    global shutdown_done
    shutdown_done = False
    logger = setup_logging(os.environ.get('LOG_NAME', 'unknown'), when=os.environ.get('LOG_ROLLOVER'))
    init()
    signal.signal(signal.SIGINT, do_kill)
    signal.signal(signal.SIGTERM, do_kill)
    if hasattr(signal, 'SIGBREAK'):  # Windows Ctrl+Break
        signal.signal(signal.SIGBREAK, do_kill)
    try:
        logger.debug(f"Listening for {','.join(trigger_words)}")
        send_email_log("starting", bot_name=bot_name)
        # Initialize background tasks (GitHub checks, etc.)
        init_background_tasks()
        chat_obj.start()
    except (KeyboardInterrupt, SystemExit) as e:
        logger.warning(f"Exiting due to {e!r}")
        print("Program terminated. Running cleanup...")
    finally:
        do_exit()


if __name__ == '__main__':
    load_environment(environment_name(sys.argv[1] if len(sys.argv) > 1 else None))
    do_imports()
    main()
