import logging
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from webapp import logging_setup


class SetupLoggingTest(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger()
        self.saved = list(self.root.handlers), self.root.level
        self._remove_handlers()  # importing webapp.main in other tests has installed them already
        self.cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)

    def _remove_handlers(self):
        for handler in list(self.root.handlers):
            if getattr(handler, logging_setup.HANDLER_MARK, False):
                handler.close()
                self.root.removeHandler(handler)

    def tearDown(self):
        self._remove_handlers()
        self.root.setLevel(self.saved[1])
        os.chdir(self.cwd)
        try:
            self.tmp.cleanup()
        except PermissionError:
            pass

    def test_writes_files_once(self):
        with mock.patch.dict(os.environ, {'LOG_NAME': 'unit'}):
            logging_setup.setup_logging()
            logging_setup.setup_logging()
            marked = [h for h in self.root.handlers if getattr(h, logging_setup.HANDLER_MARK, False)]
            self.assertEqual(len(marked), 2)
            logging.getLogger('webapp.test').info('hello')
            logging.getLogger('webapp.test').debug('detail')
        for handler in marked:
            handler.flush()
        info = pathlib.Path('logs/webapp-unit.log').read_text(encoding='utf-8')
        debug = pathlib.Path('logs/webapp-unit.debug.log').read_text(encoding='utf-8')
        self.assertIn('hello', info)
        self.assertNotIn('detail', info)
        self.assertIn('detail', debug)

    def test_logger_level_override(self):
        with mock.patch.dict(os.environ, {'LOGGING.webapp.noisy': 'ERROR'}):
            logging_setup.setup_logging()
        self.assertEqual(logging.getLogger('webapp.noisy').level, logging.ERROR)
        logging.getLogger('webapp.noisy').setLevel(logging.NOTSET)


if __name__ == '__main__':
    unittest.main()
