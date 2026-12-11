"""A lock ticket must be issued with its stock debit and queue reservation."""
from concurrent.futures import ThreadPoolExecutor

from app import seed
from tests.setup_case import Scenario


class LoomTicketsTests(Scenario):
    def hold(self, code='T-NEW', order='ORD-2', revision=1):
        return self.call('reserve-loom-turn', {'code':code,'order':order,'if_order':revision})

    def test_reservation_persists_grams_and_finish(self):
        held = self.hold()
        saved = self.call('get-loom-ticket', {'code':'T-NEW'})
        self.assertEqual(held, {'status':'reserved','ticket':'T-NEW','grams':101,'finish':52})
        self.assertEqual(saved['held_grams'],held['grams'])
        self.assertEqual(saved['finish'],held['finish'])
        self.assertEqual(saved['loom'],'L-N')

    def test_retry_has_no_second_spool_withdrawal(self):
        first = self.hold()
        replay = self.hold()
        self.assertEqual(first,replay)
        spool = self.call('get-spool',{'code':'OL-07'})
        loom = self.call('get-loom',{'code':'L-N'})
        self.assertEqual((spool['grams'],spool['revision'],loom['free_after']),(119,2,52))

    def test_projection_does_not_hold_fiber_when_order_changed(self):
        self.call('revise-weave-order',{'code':'ORD-2','if_revision':1,'meters':3})
        result = self.hold()
        self.assertEqual(result['status'],'order_changed')
        self.assertEqual(self.call('get-spool',{'code':'OL-07'})['grams'],220)
        self.assertEqual(self.call('get-loom',{'code':'L-N'})['free_after'],40)
        self.assertEqual(len(self.call('browse-loom-ticket')['items']),1)

    def test_concurrent_competing_tickets_only_lock_one_order(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            issued = list(pool.map(self.hold, ('T-NEW','T-ALT')))
        self.assertEqual(sorted(item['status'] for item in issued),['order_already_reserved','reserved'])
        rows = self.call('browse-loom-ticket', {'order_code':'ORD-2'})['items']
        self.assertEqual(len(rows),1)
        self.assertEqual(self.call('get-spool',{'code':'OL-07'})['grams'],119)

    def test_retry_with_changed_order_revision_is_a_conflict(self):
        self.hold()
        self.rejected('reserve-loom-turn',{'code':'T-NEW','order':'ORD-2','if_order':2},'ticket_conflict')
        self.assertEqual(self.call('get-spool',{'code':'OL-07'})['grams'],119)
        self.assertEqual(self.call('get-loom-ticket',{'code':'T-NEW'})['expected_order'],1)

    def test_desk_cannot_write_bare_ticket(self):
        for operation in ('register-loom-ticket','revise-loom-ticket','withdraw-loom-ticket'):
            with self.subTest(operation=operation):
                self.rejected(operation,{},'business_rule','operator')
        self.assertEqual(self.call('get-loom',{'code':'L-N'})['free_after'],40)
        self.assertEqual(self.call('get-spool',{'code':'OL-07'})['grams'],220)

    def test_finished_reservation_survives_seed(self):
        self.hold()
        seed(self.path)
        projected = self.call('get-loom-ticket', {'code':'T-NEW'},'viewer')
        history = self.call('revisions-loom-ticket', {'code':'T-NEW'},'operator')['revisions']
        self.assertEqual(projected['held_grams'],101)
        self.assertEqual([(row['revision'],row['action']) for row in history],[(1,'registered')])

    def test_viewer_cannot_place_hold(self):
        self.rejected('reserve-loom-turn',{'code':'T-VIEW','order':'ORD-2','if_order':1},'forbidden','viewer')
        self.assertEqual(len(self.call('browse-loom-ticket')['items']),1)

    def test_dirty_ticket_code_leaves_inputs_available(self):
        self.rejected('reserve-loom-turn',{'code':'../../DOC','order':'ORD-2','if_order':1},'invalid_field')
        self.assertEqual(self.hold()['grams'],101)

    def test_database_rejects_rewriting_committed_ledger(self):
        import sqlite3
        from contextlib import closing
        from runtime.storage import connect

        self.hold()
        attempts = (
            "UPDATE loom_tickets SET held_grams=0 WHERE code='T-NEW'",
            "UPDATE loom_tickets_revisions SET snapshot='{}' WHERE code='T-NEW'",
            "DELETE FROM loom_tickets_revisions WHERE code='T-NEW'",
            "DELETE FROM loom_tickets WHERE code='T-NEW'",
        )
        with closing(connect(self.path)) as conn:
            for statement in attempts:
                with self.subTest(statement=statement):
                    with self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(statement)
        self.assertEqual(self.hold()['grams'],101)
        self.assertEqual(self.call('get-spool', {'code':'OL-07'})['grams'],119)
