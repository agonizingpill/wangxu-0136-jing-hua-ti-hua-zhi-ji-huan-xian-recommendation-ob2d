"""可配色批卷的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class SpoolLotsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-spool', {'code': 'OL-07', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-spool', {'code': 'OL-07'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'OL-07', 'shade': 'olive', 'spun_um': 329, 'twist': 'S', 'grams': 220, 'dry': 1, 'shelf': 'S-4'}
        payload['code'] = ' bad / internal '
        self.rejected('register-spool', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-spool')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-spool', {'code': 'OL-07', 'shade': 'olive', 'spun_um': 329, 'twist': 'S', 'grams': 220, 'dry': 1, 'shelf': 'S-4'}, 'duplicate_code')
        history = self.call('revisions-spool', {'code': 'OL-07'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'OL-07')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-spool', {'code': 'OL-07', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-spool', {'code': 'OL-07'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-spool', {'code': 'OL-07', 'if_revision': 1})
        self.assertNotIn('OL-07', [row['code'] for row in self.call('browse-spool')['items']])
        changes = self.call('revisions-spool', {'code': 'OL-07'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-spool', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-spool', {'shade': 'olive'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'OL-07' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-spool', {'code': 'OL-07', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-spool', {'code': 'OL-07'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-spool', {'code': 'OL-07', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-spool', {'code': 'OL-07'})['revisions']), 1)

    def test_find_same_twist_and_shade(self):
        result = self.call('eligible-spools', {'motif': 'FERN', 'meters': 2})
        self.assertEqual(result['status'], 'matched')

    def test_respect_mass_including_waste(self):
        result = self.call('eligible-spools', {'motif': 'FERN', 'meters': 12})
        self.assertEqual(result['status'], 'shortage')
