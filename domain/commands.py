"""Operating permissions and route names for the service."""
from domain import jacquard_motifs, spool_lots, loom_positions, weave_orders, loom_tickets

ALL = ('admin', 'operator', 'viewer')
TEAM = ('admin', 'operator')
ADMIN = ('admin',)

OPERATIONS = {
    'register-loom-motif': (jacquard_motifs.register, TEAM),
    'revise-loom-motif': (jacquard_motifs.revise, TEAM),
    'withdraw-loom-motif': (jacquard_motifs.withdraw, ADMIN),
    'browse-loom-motif': (jacquard_motifs.browse, ALL),
    'revisions-loom-motif': (jacquard_motifs.revisions, TEAM),
    'get-loom-motif': (jacquard_motifs.current, ALL),
    'motif-material': (jacquard_motifs.evaluate, ALL),
    'register-spool': (spool_lots.register, TEAM),
    'revise-spool': (spool_lots.revise, TEAM),
    'withdraw-spool': (spool_lots.withdraw, ADMIN),
    'browse-spool': (spool_lots.browse, ALL),
    'revisions-spool': (spool_lots.revisions, TEAM),
    'get-spool': (spool_lots.current, ALL),
    'eligible-spools': (spool_lots.evaluate, ALL),
    'register-loom': (loom_positions.register, TEAM),
    'revise-loom': (loom_positions.revise, TEAM),
    'withdraw-loom': (loom_positions.withdraw, ADMIN),
    'browse-loom': (loom_positions.browse, ALL),
    'revisions-loom': (loom_positions.revisions, TEAM),
    'get-loom': (loom_positions.current, ALL),
    'loom-change-time': (loom_positions.evaluate, ALL),
    'register-weave-order': (weave_orders.register, TEAM),
    'revise-weave-order': (weave_orders.revise, TEAM),
    'withdraw-weave-order': (weave_orders.withdraw, ADMIN),
    'browse-weave-order': (weave_orders.browse, ALL),
    'revisions-weave-order': (weave_orders.revisions, TEAM),
    'get-weave-order': (weave_orders.current, ALL),
    'suggest-loom-turn': (weave_orders.evaluate, ALL),
    'browse-loom-ticket': (loom_tickets.browse, ALL),
    'revisions-loom-ticket': (loom_tickets.revisions, TEAM),
    'get-loom-ticket': (loom_tickets.current, ALL),
    'reserve-loom-turn': (loom_tickets.evaluate, TEAM),
}

# Mutable evidence, revocations and revisions must be checked on every request.
NO_REPLAY = frozenset(OPERATIONS)
