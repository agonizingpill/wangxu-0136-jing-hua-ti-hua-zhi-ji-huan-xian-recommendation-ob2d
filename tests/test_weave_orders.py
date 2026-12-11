"""待织插单的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class WeaveOrdersTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-weave-order', {'code': 'ORD-2', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-weave-order', {'code': 'ORD-2'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'ORD-2', 'motif': 'FERN', 'meters': 2, 'due_by': 95, 'priority': 2, 'class_group': '重阳下午班', 'hold_cost': 5}
        payload['code'] = ' bad / internal '
        self.rejected('register-weave-order', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-weave-order')['items']), 2)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-weave-order', {'code': 'ORD-2', 'motif': 'FERN', 'meters': 2, 'due_by': 95, 'priority': 2, 'class_group': '重阳下午班', 'hold_cost': 5}, 'duplicate_code')
        history = self.call('revisions-weave-order', {'code': 'ORD-2'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'ORD-2')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-weave-order', {'code': 'ORD-2', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-weave-order', {'code': 'ORD-2'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-weave-order', {'code': 'ORD-2', 'if_revision': 1})
        self.assertNotIn('ORD-2', [row['code'] for row in self.call('browse-weave-order')['items']])
        changes = self.call('revisions-weave-order', {'code': 'ORD-2'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-weave-order', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-weave-order', {'motif': 'FERN'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'ORD-2' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-weave-order', {'code': 'ORD-2', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-weave-order', {'code': 'ORD-2'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-weave-order', {'code': 'ORD-2', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-weave-order', {'code': 'ORD-2'})['revisions']), 1)

    def test_pairs_respect_due_date(self):
        result = self.call('suggest-loom-turn', {'code': 'ORD-2'})
        self.assertEqual(result['status'], 'recommended')
