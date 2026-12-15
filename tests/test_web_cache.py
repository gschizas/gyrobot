"""The per-process cache for slow API listings."""
import os
import unittest

os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@localhost/x')

from webapp import cache


class CachedTest(unittest.TestCase):
    def setUp(self):
        cache.clear()

    def test_loads_once_until_refreshed(self):
        calls = []

        @cache.cached('k')
        def load():
            calls.append(1)
            return [len(calls)]

        self.assertEqual(load(), [1])
        self.assertEqual(load(), [1])
        self.assertEqual(load(refresh=True), [2])
        self.assertEqual(load(), [2])

    def test_keys_are_independent_and_clearable(self):
        values = {'a': 'a', 'b': 'b'}

        @cache.cached('a')
        def load_a():
            return [values['a']]

        @cache.cached('b')
        def load_b():
            return [values['b']]

        self.assertEqual((load_a(), load_b()), (['a'], ['b']))
        values.update(a='a2', b='b2')
        cache.clear('a')
        self.assertEqual((load_a(), load_b()), (['a2'], ['b']))

    def test_a_failed_load_is_not_cached(self):
        state = {'fail': True}

        @cache.cached('k')
        def load():
            if state['fail']:
                raise RuntimeError('down')
            return ['ok']

        with self.assertRaises(RuntimeError):
            load()
        state['fail'] = False
        self.assertEqual(load(), ['ok'])


if __name__ == '__main__':
    unittest.main()
