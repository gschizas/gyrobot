import logging

import click
import praw

from chat.chat_wrapper import ChatWrapper, Message, Conversation


class ExtendedContext(click.Context):

    @property
    def chat_wrapper(self) -> ChatWrapper:
        return self.obj['chat_wrapper']

    @property
    def chat(self) -> Conversation:
        return self.obj['message'].conversation

    @property
    def message(self) -> Message:
        return self.obj['message']

    @property
    def logger(self) -> logging.Logger:
        return self.obj['logger']

    @property
    def security_access(self) -> str | None:
        """The permission access level matched for the current command ('run' or 'approve'),
        set by check_security/check_approval_security
        on successful authorization. None if the command isn't permission-gated
        or hasn't been authorized yet."""
        return self.obj.get('security_access')

    @property
    def subreddit(self) -> praw.reddit.Subreddit:
        return self.obj['subreddit']

    @property
    def reddit_session(self) -> praw.reddit.Reddit:
        return self.obj['reddit_session']

    @property
    def bot_reddit_session(self) -> praw.reddit.Reddit:
        return self.obj['bot_reddit_session']
