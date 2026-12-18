import unittest
from unittest import mock

from commands import approvals


class ParseIdSpecTest(unittest.TestCase):
    def test_single_range_and_combination(self):
        self.assertEqual(approvals._parse_id_spec('90'), [90])
        self.assertEqual(approvals._parse_id_spec('92-94'), [92, 93, 94])
        self.assertEqual(approvals._parse_id_spec('90, 92-93,,99'), [90, 92, 93, 99])

    def test_reversed_range_is_rejected(self):
        with self.assertRaises(ValueError):
            approvals._parse_id_spec('95-92')

    def test_garbage_is_rejected(self):
        with self.assertRaises(ValueError):
            approvals._parse_id_spec('abc')


class ResolveIdsTest(unittest.TestCase):
    def test_tokens_are_combined_and_deduplicated_in_order(self):
        self.assertEqual(approvals._resolve_ids(('3,1-2', '2', '5')), [3, 1, 2, 5])

    def test_invalid_token_gives_none(self):
        self.assertIsNone(approvals._resolve_ids(('1', 'x')))

    def test_all_means_every_pending_request(self):
        with mock.patch.object(approvals, 'list_pending', return_value=[{'id': 7}, {'id': 9}]):
            self.assertEqual(approvals._resolve_ids(('ALL',)), [7, 9])


if __name__ == '__main__':
    unittest.main()
