import unittest
from unittest import mock
from backend.approval_batch import (
    Batch, QueueBatch, QueuedRequest, active_queue_batch, ResultTables, compress_ids, queue_batch
)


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

def queued(request_id, summary='onboard github x'):
    return QueuedRequest(request_id, summary, {}, None, 'Ann', 'bot', True)


class QueueBatchTest(unittest.TestCase):
    def test_flushes_once_and_nests(self):
        flushed = []
        with queue_batch(flushed.append):
            with queue_batch(flushed.append) as inner:
                inner.requests.append(queued(1))
            self.assertIsNotNone(active_queue_batch())
            active_queue_batch().requests.append(queued(2))
        self.assertIsNone(active_queue_batch())
        self.assertEqual([r.request_id for r in flushed[0].requests], [1, 2])
        self.assertEqual(len(flushed), 1)

    def test_empty_batch_is_not_flushed(self):
        flushed = []
        with queue_batch(flushed.append):
            pass
        self.assertEqual(flushed, [])

    def test_channel_message(self):
        with queue_batch(lambda b: None) as batch:
            batch.requests.append(queued(5, 'one'))
            self.assertIn('New approval request *#5*: one', batch.channel_message())
            batch.requests.append(queued(6, 'two'))
            text = batch.channel_message()
        self.assertIn('2 new approval requests *#5-6*', text)
        self.assertIn('approvals approve 5-6', text)

    def test_channel_table_and_header(self):
        with queue_batch(lambda b: None) as batch:
            batch.requests.extend([queued(5, 'one'), queued(6, 'two')])
            rows, header = batch.channel_rows(), batch.channel_header()
        self.assertEqual([(r['ID'], r['Summary'], r['Requested by']) for r in rows],
                         [(5, 'one', 'Ann'), (6, 'two', 'Ann')])
        self.assertEqual(list(rows[0]), ['ID', 'When', 'Requested by', 'Command', 'Summary'])
        self.assertIn('2 new approval requests *#5-6*', header)
        self.assertIn('approvals approve 5-6', header)

    def test_channel_table_lists_every_request(self):
        batch = QueueBatch([queued(i, f'r{i}') for i in range(1, 41)])
        self.assertEqual(len(batch.channel_rows()), 40)
        self.assertNotIn('not listed', batch.channel_header())

    def test_announce_sends_a_table_or_falls_back_to_text(self):
        from backend import approval
        batch = QueueBatch([queued(5, 'one')])
        with mock.patch.object(approval.notifications, 'send_table', return_value=True) as table, \
                mock.patch.object(approval.notifications, 'send') as send:
            approval.announce_requests('C1', batch)
        table.assert_called_once()
        self.assertIn('new approval request *#5*', send.call_args.args[1])
        with mock.patch.object(approval.notifications, 'send_table', return_value=False), \
                mock.patch.object(approval.notifications, 'send') as send:
            approval.announce_requests('C1', batch)
        self.assertIn('New approval request *#5*: one', send.call_args.args[1])

class ResultTablesTest(unittest.TestCase):
    def test_resource_result_tables_are_merged(self):
        class Conversation:
            def __init__(self):
                self.sent = []

            def send_table(self, title, table, *args, **kwargs):
                self.sent.append((title, table))

        real = Conversation()
        tables = ResultTables(real)
        for label, person in (('#1', 'Ann'), ('#2', 'Bob')):
            tables.label = label
            tables.send_table(f'Onboarded {person}', [{'Resource': 'GitHub', 'Result': 'Invited'}])
        tables.send_table('Other', [{'A': 1}])
        self.assertEqual(real.sent, [('Other', [{'A': 1}])])
        tables.flush()
        title, rows = real.sent[1]
        self.assertEqual(title, 'Results')
        self.assertEqual([r['Request'] for r in rows], ['#1: Onboarded Ann', '#2: Onboarded Bob'])

class DigestTest(unittest.TestCase):
    def test_digest_rows_only_failures_have_details(self):
        batch = Batch(approver='Ann', approved=[row(2)], failed=[(row(1), 'boom')])
        rows = batch.digest_rows()
        self.assertEqual([(r['id'], r['decision'], r['detail']) for r in rows],
                         [(1, 'Failed', 'boom'), (2, 'Approved', '')])

    def test_templates_render(self):
        import jinja2

        from backend.messaging.onboard_text import digest_context
        env = jinja2.Environment(loader=jinja2.FileSystemLoader('email_templates'), autoescape=True)
        contexts = [{'person': 'Ann', 'email': 'a@x.org', 'done': ['Invited'], 'not_done': ['No licence']},
                    {'person': 'Bob', 'email': 'b@x.org', 'done': [], 'not_done': ['Skipped']}]
        html = env.get_template('outcome_digest.html').render(**digest_context(contexts))
        self.assertIn('Ann', html)
        self.assertIn('Skipped', html)
        html = env.get_template('approval_batch.html').render(approver='Ann', rows=Batch(
            approver='Ann', approved=[row(2)]).digest_rows())
        self.assertIn('Approved', html)
