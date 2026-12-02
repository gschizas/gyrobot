import os
import unittest
from unittest import mock

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from webapp import command_runner


class BotNameTest(unittest.TestCase):
    def _bot_name_used(self, **kwargs):
        with mock.patch.dict(os.environ, {'BOT_NAME': 'eurobot bob'}), \
                mock.patch.object(command_runner, 'ensure_commands_imported'), \
                mock.patch.object(command_runner, 'HeadlessConversation') as conversation, \
                mock.patch.object(command_runner._runner, 'invoke') as invoke:
            invoke.return_value = mock.Mock(exit_code=0, exception=None, output='', exc_info=None)
            command_runner.run_bot_command(['version'], user_id='u', channel_name='c', team_name='t', **kwargs)
        return conversation.call_args.kwargs['bot_name']

    def test_defaults_to_the_primary_bot_name(self):
        self.assertEqual(self._bot_name_used(), 'eurobot')

    def test_explicit_name_wins(self):
        self.assertEqual(self._bot_name_used(bot_name='other'), 'other')


if __name__ == '__main__':
    unittest.main()
