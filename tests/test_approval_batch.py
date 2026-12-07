import unittest

from backend.approval_batch import Batch, compress_ids


def row(request_id, channel='C1', summary='onboard github x'):
    return {'id': request_id, 'summary': summary, 'channel_id': channel}


class CompressIdsTest(unittest.TestCase):
    def test_ranges_and_singles(self):
        self.assertEqual(compress_ids([97, 92, 93, 94, 99, 98]), '92-94, 97-99')
        self.assertEqual(compress_ids([5]), '5')
        self.assertEqual(compress_ids([]), '')


class BatchMessagesTest(unittest.TestCase):
    def test_single_request_reads_like_before(self):
        batch = Batch(approver='Ann', approved=[row(7)])
        self.assertEqual(batch.approver_messages(), [(':white_check_mark: Request *#7* approved and executed.', False)])
        self.assertEqual(batch.requester_messages(lambda r: r['channel_id']),
                         {'C1': ':white_check_mark: Your request *#7* (onboard github x) was approved and executed.'})
        self.assertEqual(batch.channel_messages(),
                         [':white_check_mark: Request *#7* (onboard github x) approved by Ann.'])

    def test_several_requests_make_one_message_per_audience(self):
        batch = Batch(approver='Ann', approved=[row(1), row(2), row(3, channel='C2'), row(9)])
        self.assertEqual(len(batch.approver_messages()), 1)
        self.assertIn('4 requests approved and executed: *#1-3, 9*', batch.approver_messages()[0][0])
        texts = batch.requester_messages(lambda r: r['channel_id'])
        self.assertEqual(set(texts), {'C1', 'C2'})
        self.assertIn('Your 3 requests were approved and executed:', texts['C1'])
        self.assertIn('*#9* onboard github x', texts['C1'])
        self.assertEqual(batch.channel_messages(),
                         [':white_check_mark: 4 requests approved by Ann: *#1-3, 9*.'])

    def test_only_failures_have_details(self):
        batch = Batch(approver='Ann', approved=[row(1), row(2)], failed=[(row(3), "ValueError('boom')")],
                      problems=['Request #4 not found.'])
        messages = batch.approver_messages()
        self.assertEqual([is_error for _, is_error in messages], [True, False, True])
        self.assertNotIn('boom', messages[1][0])
        self.assertIn("ValueError('boom')", messages[2][0])

    def test_rejections_carry_the_reason(self):
        batch = Batch(approver='Ann', reason='duplicate', rejected=[row(1), row(2)])
        self.assertIn('2 requests rejected: *#1-2*', batch.approver_messages()[0][0])
        self.assertIn('Reason: duplicate', batch.requester_messages(lambda r: 'C1')['C1'])
        self.assertIn('Reason: duplicate', batch.channel_messages()[0])

    def test_no_channel_means_no_requester_message(self):
        self.assertEqual(Batch(approver='Ann', approved=[row(1)]).requester_messages(lambda r: None), {})
