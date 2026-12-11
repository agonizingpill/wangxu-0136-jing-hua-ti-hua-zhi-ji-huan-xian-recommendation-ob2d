"""纹样规格的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class JacquardMotifsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-loom-motif', {'code': 'FERN', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-loom-motif', {'code': 'FERN'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'FERN', 'family': 'botanical', 'ends': 144, 'thread_um': 320, 'twist': 'S', 'color': 'olive', 'grams_per_m': 41}
        payload['code'] = ' bad / internal '
        self.rejected('register-loom-motif', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-loom-motif')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-loom-motif', {'code': 'FERN', 'family': 'botanical', 'ends': 144, 'thread_um': 320, 'twist': 'S', 'color': 'olive', 'grams_per_m': 41}, 'duplicate_code')
        history = self.call('revisions-loom-motif', {'code': 'FERN'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'FERN')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-loom-motif', {'code': 'FERN', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-loom-motif', {'code': 'FERN'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-loom-motif', {'code': 'FERN', 'if_revision': 1})
        self.assertNotIn('FERN', [row['code'] for row in self.call('browse-loom-motif')['items']])
        changes = self.call('revisions-loom-motif', {'code': 'FERN'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-loom-motif', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-loom-motif', {'family': 'botanical'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'FERN' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-loom-motif', {'code': 'FERN', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-loom-motif', {'code': 'FERN'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-loom-motif', {'code': 'FERN', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-loom-motif', {'code': 'FERN'})['revisions']), 1)

    def test_estimates_threading_first(self):
        result = self.call('motif-material', {'code': 'FERN', 'meters': 2})
        self.assertEqual(result['grams'], 101)

    def test_zero_length_not_a_loom_job(self):
        self.rejected('motif-material', {'code': 'FERN', 'meters': 0}, 'invalid_field')
