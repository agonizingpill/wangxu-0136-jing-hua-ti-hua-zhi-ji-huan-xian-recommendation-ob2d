"""经轴当前机位的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class LoomPositionsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-loom', {'code': 'L-N', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-loom', {'code': 'L-N'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'L-N', 'running': 'FERN', 'capacity': 200, 'current_um': 310, 'free_after': 40, 'close_at': 210, 'rate': 0.6}
        payload['code'] = ' bad / internal '
        self.rejected('register-loom', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-loom')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-loom', {'code': 'L-N', 'running': 'FERN', 'capacity': 200, 'current_um': 310, 'free_after': 40, 'close_at': 210, 'rate': 0.6}, 'duplicate_code')
        history = self.call('revisions-loom', {'code': 'L-N'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'L-N')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-loom', {'code': 'L-N', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-loom', {'code': 'L-N'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-loom', {'code': 'L-N', 'if_revision': 1})
        self.assertNotIn('L-N', [row['code'] for row in self.call('browse-loom')['items']])
        changes = self.call('revisions-loom', {'code': 'L-N'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-loom', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-loom', {'running': 'FERN'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'L-N' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-loom', {'code': 'L-N', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-loom', {'code': 'L-N'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-loom', {'code': 'L-N', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-loom', {'code': 'L-N'})['revisions']), 1)

    def test_same_pattern_saves_setup(self):
        result = self.call('loom-change-time', {'code': 'L-N', 'motif': 'FERN', 'meters': 2})
        self.assertEqual(result['finish'], 52)
        self.assertEqual(result['preparation'], 8)

    def test_long_run_would_leave_shift(self):
        result = self.call('loom-change-time', {'code': 'L-N', 'motif': 'FERN', 'meters': 199})
        self.assertEqual(result['status'], 'shift_conflict')
