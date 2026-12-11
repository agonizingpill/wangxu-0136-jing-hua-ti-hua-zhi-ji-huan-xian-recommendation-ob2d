"""工时报价：凭织单号选定一档机位，报出开班后交样分钟与调机分钟。

设计要点（对应业务复盘）：

* 两项工时都是“相对班头”的分钟数：交样分钟 ``delivery_minute`` 与调机
  占用 ``setup_minutes`` 是互相独立的维度，不依赖任何绝对总钟起点。
  请求里的 ``clock_origin`` 等记时起点只被记录、从不参与排序，因此连着
  五天换起点，同一织单永远得到同一机位和同一对分钟数。
* 排序沿用换线推荐的机会成本思路：调机工时 + 等机费系数 × 交样分钟 /
  交期分钟。系数越大，越早交样的甲档越占优；同分按交样、调机、机位号
  确定性破序，保证结果可复现。
* 报价号是业务幂等键：同号重试直接返回原报价，不新增报价行。
* 停机记录只追加。复核时按当初承诺的两项工时做二维硬约束匹配：
  替机必须同时 ``交样分钟 <= 承诺交样`` 且 ``调机分钟 <= 承诺调机``；
  若只剩“交样够快但调机超支”和“调机够用但交样迟到”两类局部机，
  报价被标记为 ``pending_review``（待重议）。
"""
import json
import math
from collections.abc import Mapping

from runtime.errors import BusinessError
from runtime.records import active, pick, read, require, rows

QUOTE_STATUS_TEXT = {
    'quoted': '已报价',
    'pending_review': '待重议',
    'covered': '已找到可兑现替机',
}

QUOTE_TABLE = 'work_quotes'
MACHINE_TABLE = 'work_quote_machines'
DOWN_TABLE = 'loom_downtime_records'

ORDER_KEYS = ('order', 'order_code', 'order_no', 'weave_order', 'weave_order_code', 'order_id')
QUOTE_CODE_KEYS = ('code', 'quote', 'quote_code', 'quote_no', 'quote_number', 'number')
LOOM_KEYS = ('loom', 'machine', 'loom_code', 'machine_code', 'position', 'loom_position')
ORIGIN_KEYS = ('clock_origin', 'origin', 'time_origin', 'timing_origin', 'shift_origin',
               'base_clock', 'clock_base', 'origin_minute', 'start_origin', 'day_start',
               'clock_offset', 'origin_offset', 'day_offset', 'day', 'date')
DUE_KEYS = ('due_minute', 'due_by', 'due', 'deadline_minute', 'deadline', 'due_minutes',
            'delivery_deadline', 'customer_due', 'delivery_due')
COEF_KEYS = ('wait_fee_coef', 'wait_fee_coefficient', 'wait_coef', 'waiting_fee_coef',
             'waiting_coefficient', 'fee_coefficient', 'wait_fee_factor',
             'waiting_cost_coef', 'coefficient', 'hold_cost', 'wait_fee',
             'waiting_fee', 'wait_fee_rate', 'waiting_fee_rate',
             'machine_wait_fee_coef', 'idle_fee_coef', 'wait_fee_ratio',
             'hold_fee_coef', 'hold_cost_coefficient')
PAIR_DELIVERY_KEYS = ('delivery_minute', 'sample_minute', 'deliver_minute', 'sample_at_minute',
                      'delivery_at_minute', 'quote_delivery_minute', 'quote_delivery')
PAIR_SETUP_KEYS = ('setup_minutes', 'setup', 'adjust_minutes', 'adjustment_minutes',
                   'setup_time', 'change_minutes', 'quote_setup_minutes', 'quote_setup')
CONDITION_KEYS = ('condition_class', 'condition', 'condition_kind', 'kind', 'class_group_codes',
                  'working_condition', 'gongkuang')


# ---------------------------------------------------------------------------
# 输入归一化
# ---------------------------------------------------------------------------

def _first_present(body, keys):
    for key in keys:
        if key in body and body[key] is not None:
            return body[key]
    return None


def _normalized(body, aliases):
    """Return a copy where the first alias value is available under canonical key."""
    out = dict(body)
    for canonical, keys in aliases.items():
        if canonical not in out or out[canonical] is None:
            value = _first_present(body, keys)
            if value is not None:
                out[canonical] = value
    return out


def normalize_quote_body(body):
    return _normalized(body, {
        'code': QUOTE_CODE_KEYS,
        'order_code': ORDER_KEYS,
        'loom': LOOM_KEYS,
        'clock_origin': ORIGIN_KEYS,
        'due_minute': DUE_KEYS,
        'wait_fee_coef': COEF_KEYS,
        'delivery_minute': PAIR_DELIVERY_KEYS,
        'setup_minutes': PAIR_SETUP_KEYS,
        'condition_class': CONDITION_KEYS,
    })


def normalize_origin(value):
    """Canonicalize a timing origin to an inert tag; it never affects scheduling."""
    if value is None:
        return None
    if type(value) is int:
        if not -10_000_000 <= value <= 100_000_000:
            raise BusinessError('clock origin is out of range', 400, code='invalid_field')
        return str(value)
    if type(value) is str:
        cleaned = ' '.join(value.strip().split())
        if not 1 <= len(cleaned) <= 200 or not cleaned.isprintable():
            raise BusinessError('clock origin does not match text', 400, code='invalid_field')
        return cleaned
    raise BusinessError('clock origin must be a minute offset or text', 400, code='invalid_field')


def _optional_int(body, key, low, high):
    value = body.get(key)
    if value is None:
        return None
    return read({key: value}, key, f'int:{low}:{high}')


def _optional_real(body, key, low, high):
    value = body.get(key)
    if value is None:
        return None
    return read({key: value}, key, f'real:{low}:{high}')


def effective_terms(body, order):
    """交期分钟与等机费系数：请求覆盖优先，否则取织单上的登记值。"""
    due = _optional_int(body, 'due_minute', 1, 1_000_000)
    if due is None:
        due = order['due_by']
    coef = _optional_real(body, 'wait_fee_coef', 0, 1_000_000)
    if coef is None:
        stored = order['wait_fee_coef'] if 'wait_fee_coef' in order.keys() else 0
        coef = stored if stored else order['hold_cost']
    return int(due), float(coef)


# ---------------------------------------------------------------------------
# 机位候选与纯计算
# ---------------------------------------------------------------------------

def derived_pair(loom, motif, meters):
    """与 loom_positions.evaluate 相同的张力折算，但只返回两项工时。"""
    selector = 6 if loom['running'] == motif['code'] else 19
    setup = selector + math.ceil(abs(loom['current_um'] - motif['thread_um']) / 5)
    run = math.ceil(meters / loom['rate'])
    delivery = loom['free_after'] + setup + run
    return {
        'delivery_minute': int(delivery),
        'setup_minutes': int(setup),
        'run_minutes': int(run),
        'capacity_ok': loom['capacity'] >= motif['ends'],
        'shift_ok': delivery <= loom['close_at'],
        'pair_source': 'loom_tension',
    }


def score_pair(delivery_minute, setup_minutes, coef, due_minute):
    """调机工时（1 分钟计 1）+ 等机费系数对交样等待的机会成本。"""
    return setup_minutes + coef * delivery_minute / max(1, due_minute)


def down_loom_set(conn):
    return {row['loom'] for row in conn.execute(
        f'SELECT DISTINCT loom FROM {DOWN_TABLE}').fetchall()}


def _candidate_from_loom(loom, motif, meters, coef, due, down):
    explicit_d = loom['quote_delivery_minute'] if 'quote_delivery_minute' in loom.keys() else None
    explicit_s = loom['quote_setup_minutes'] if 'quote_setup_minutes' in loom.keys() else None
    if explicit_d is not None and explicit_s is not None:
        pair = {
            'delivery_minute': int(explicit_d),
            'setup_minutes': int(explicit_s),
            'run_minutes': None,
            'capacity_ok': loom['capacity'] >= motif['ends'],
            'shift_ok': True,
            'pair_source': 'loom_quote_pair',
        }
        condition = ''
    else:
        pair = derived_pair(loom, motif, meters)
        condition = loom['running'] if loom['running'] != motif['code'] else ''
    delivery = pair['delivery_minute']
    setup = pair['setup_minutes']
    return {
        'loom': loom['code'],
        'condition_class': condition,
        'delivery_minute': delivery,
        'setup_minutes': setup,
        'score': score_pair(delivery, setup, coef, due),
        'capacity_ok': pair['capacity_ok'],
        'shift_ok': pair['shift_ok'],
        'due_ok': delivery <= due,
        'available_now': loom['code'] not in down,
        'source': pair['pair_source'],
    }


def _candidate_from_quote_machine(machine, coef, due, down):
    delivery = machine['delivery_minute']
    setup = machine['setup_minutes']
    return {
        'loom': machine['code'],
        'condition_class': machine['condition_class'] or '',
        'delivery_minute': int(delivery),
        'setup_minutes': int(setup),
        'score': score_pair(delivery, setup, coef, due),
        'capacity_ok': True,
        'shift_ok': True,
        'due_ok': delivery <= due,
        'available_now': machine['code'] not in down,
        'source': 'quote_condition',
    }


def build_candidates(conn, order, motif, due_minute, coef=None):
    """一次性装载全部机位并在内存中计算，64 台 × 多工况也只需几条 SQL。"""
    if coef is None:
        coef = order['wait_fee_coef'] if 'wait_fee_coef' in order.keys() and order['wait_fee_coef'] else order['hold_cost']
    down = down_loom_set(conn)
    candidates = {}
    for loom in active(conn, 'loom_positions'):
        candidate = _candidate_from_loom(loom, motif, order['meters'], coef, due_minute, down)
        candidates[candidate['loom']] = candidate
    for machine in active(conn, MACHINE_TABLE):
        candidate = _candidate_from_quote_machine(machine, coef, due_minute, down)
        # 报价工况登记是报价专用的独立工时来源，覆盖同号机位的折算值。
        candidates[candidate['loom']] = candidate
    return list(candidates.values())


def rank_candidates(candidates):
    return sorted(candidates, key=lambda c: (c['score'], c['delivery_minute'],
                                             c['setup_minutes'], c['loom']))


def is_quotable(candidate):
    return (candidate['capacity_ok'] and candidate['shift_ok'] and candidate['due_ok']
            and candidate['available_now'])


def candidate_view(candidate, promised_delivery=None, promised_setup=None):
    view = {
        'loom': candidate['loom'],
        'machine': candidate['loom'],
        'loom_code': candidate['loom'],
        'machine_code': candidate['loom'],
        'position': candidate['loom'],
        'condition': candidate['condition_class'],
        'condition_class': candidate['condition_class'],
        'delivery_minute': candidate['delivery_minute'],
        'sample_minute': candidate['delivery_minute'],
        'deliver_minute': candidate['delivery_minute'],
        'finish': candidate['delivery_minute'],
        'setup_minutes': candidate['setup_minutes'],
        'setup': candidate['setup_minutes'],
        'adjust_minutes': candidate['setup_minutes'],
        'preparation': candidate['setup_minutes'],
        'score': round(candidate['score'], 5),
        'source': candidate['source'],
        'available_now': candidate['available_now'],
    }
    if promised_delivery is not None and promised_setup is not None:
        view['delivery_ok'] = candidate['delivery_minute'] <= promised_delivery
        view['setup_ok'] = candidate['setup_minutes'] <= promised_setup
        view['matches_promise'] = view['delivery_ok'] and view['setup_ok']
    return view


# ---------------------------------------------------------------------------
# 报价台账视图与证据
# ---------------------------------------------------------------------------

def quote_view(q, **extra):
    status = q['status']
    view = {
        'status': status,
        'state': status,
        'quote_status': status,
        'status_text': QUOTE_STATUS_TEXT.get(status, status),
        'status_label': QUOTE_STATUS_TEXT.get(status, status),
        'quote': q['code'],
        'quote_code': q['code'],
        'quote_no': q['code'],
        'code': q['code'],
        'number': q['code'],
        'order': q['order_code'],
        'order_code': q['order_code'],
        'order_no': q['order_code'],
        'motif': q['motif'],
        'meters': q['meters'],
        'loom': q['loom'],
        'machine': q['loom'],
        'loom_code': q['loom'],
        'machine_code': q['loom'],
        'position': q['loom'],
        'condition': q['condition_class'],
        'condition_class': q['condition_class'],
        'delivery_minute': q['delivery_minute'],
        'sample_minute': q['delivery_minute'],
        'deliver_minute': q['delivery_minute'],
        'finish': q['delivery_minute'],
        'delivery_at_minute': q['delivery_minute'],
        'setup_minutes': q['setup_minutes'],
        'setup': q['setup_minutes'],
        'adjust_minutes': q['setup_minutes'],
        'adjustment_minutes': q['setup_minutes'],
        'preparation': q['setup_minutes'],
        'due_minute': q['due_minute'],
        'due_by': q['due_minute'],
        'wait_fee_coef': q['wait_coef'],
        'wait_coef': q['wait_coef'],
        'coefficient': q['wait_coef'],
        'score': q['score'],
        'spool': q['spool'],
        'clock_origin': q['clock_origin'],
        'revision': q['revision'],
    }
    view.update(extra)
    return view


def remember_quote(conn, code, role, action):
    q = require(conn, QUOTE_TABLE, code)
    snapshot = json.dumps(q, ensure_ascii=False, sort_keys=True)
    conn.execute(
        'INSERT INTO work_quotes_revisions(code, revision, actor_role, action, status, snapshot) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (code, q['revision'], role, action, q['status'], snapshot),
    )
    return q


def transition_quote_status(conn, q, target, role):
    """推进复核状态；状态未变时不新增修订证据（重试保持幂等）。"""
    if q['status'] == target:
        return q, False
    conn.execute(
        'UPDATE work_quotes SET status=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP WHERE code=?',
        (target, q['code']),
    )
    fresh = pick(conn, QUOTE_TABLE, q['code'])
    remember_quote(conn, q['code'], role, 'reviewed')
    return fresh, True


# ---------------------------------------------------------------------------
# 命令：开工时报价
# ---------------------------------------------------------------------------

def issue(conn, body, role):
    if not isinstance(body, Mapping):
        raise BusinessError('Command body must be an object', 400)
    norm = normalize_quote_body(body)
    order_code = read(norm, 'order_code', 'code')
    order = require(conn, 'weave_orders', order_code, live=True)
    motif = require(conn, 'jacquard_motifs', order['motif'], live=True)
    due_minute, wait_coef = effective_terms(norm, order)
    origin_tag = normalize_origin(norm.get('clock_origin'))
    qcode = norm.get('code')
    if qcode is not None:
        qcode = read({'code': qcode}, 'code', 'code')
    else:
        seq = conn.execute(f'SELECT COUNT(*) FROM {QUOTE_TABLE}').fetchone()[0] + 1
        qcode = f'Q{seq:06d}'

    # 同号重试：原号即报价号，直接回原报价，绝不重复出价。
    prior = pick(conn, QUOTE_TABLE, qcode)
    if prior:
        if prior['order_code'] != order_code:
            raise BusinessError('Quote number belongs to a different order', code='quote_conflict')
        return quote_view(prior, idempotent_replay=True)

    candidates = build_candidates(conn, order, motif, due_minute, wait_coef)
    spool = None
    try:
        from domain import spool_lots
        spool = spool_lots.evaluate(conn, {'motif': order['motif'], 'meters': order['meters']}, role)
    except BusinessError:
        spool = {'lots': []}
    compatible_spools = spool.get('lots', []) if spool else []

    feasible = [c for c in candidates if is_quotable(c)]
    if not compatible_spools:
        return {'status': 'shortage', 'quote': qcode, 'order': order_code,
                'reason': 'no_compatible_spool',
                'candidates': [candidate_view(c) for c in rank_candidates(candidates)[:10]]}
    if not feasible:
        return {'status': 'manual_schedule', 'quote': qcode, 'order': order_code,
                'reason': 'no_feasible_loom',
                'candidates': [candidate_view(c) for c in rank_candidates(candidates)[:10]]}

    winner = rank_candidates(feasible)[0]
    best_spool = compatible_spools[0]['spool'] if compatible_spools else None
    conn.execute(
        'INSERT INTO work_quotes(code, revision, withdrawn, order_code, motif, meters, due_minute, wait_coef, '
        'loom, condition_class, delivery_minute, setup_minutes, score, spool, clock_origin, status) '
        'VALUES (?, 1, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "quoted")',
        (qcode, order_code, order['motif'], float(order['meters']), due_minute, wait_coef,
         winner['loom'], winner['condition_class'] or '', winner['delivery_minute'],
         winner['setup_minutes'], round(winner['score'], 5), best_spool, origin_tag),
    )
    q = remember_quote(conn, qcode, role, 'registered')
    return quote_view(q, idempotent_replay=False,
                      ranked=[candidate_view(c) for c in rank_candidates(feasible)[:5]])


def current_quote(conn, body, role):
    norm = normalize_quote_body(body)
    qcode = read(norm, 'code', 'code')
    q = require(conn, QUOTE_TABLE, qcode)
    return quote_view(q)


def browse_quotes(conn, body, role):
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    order_code = _first_present(body, ORDER_KEYS)
    if order_code is not None:
        where.append('order_code=?')
        values.append(read({'order_code': order_code}, 'order_code', 'code'))
    loom = _first_present(body, LOOM_KEYS)
    if loom is not None:
        where.append('loom=?')
        values.append(read({'loom': loom}, 'loom', 'code'))
    status_value = body.get('status')
    if status_value is not None:
        status_value = read({'status': status_value}, 'status',
                            'choice:quoted:pending_review:covered')
        where.append('status=?')
        values.append(status_value)
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM {QUOTE_TABLE} WHERE {where_sql} ORDER BY code LIMIT ?',
                   (*values, limit + 1))
    return {'items': [quote_view(dict(item)) for item in matches[:limit]],
            'next': matches[limit - 1]['code'] if len(matches) > limit else None}


def quote_revisions(conn, body, role):
    norm = normalize_quote_body(body)
    qcode = read(norm, 'code', 'code')
    item = require(conn, QUOTE_TABLE, qcode)
    records = rows(conn, """SELECT revision, actor_role, action, status, recorded_at, snapshot
        FROM work_quotes_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for record in records:
        record['snapshot'] = json.loads(record['snapshot'])
    return {'code': item['code'], 'status': item['status'], 'revisions': records}


def withdraw_quote(conn, body, role):
    qcode = read(body, 'code', 'code')
    previous = require(conn, QUOTE_TABLE, qcode)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    conn.execute('UPDATE work_quotes SET withdrawn=1, revision=revision+1 WHERE code=?', (qcode,))
    return remember_quote(conn, qcode, role, 'withdrawn')


# ---------------------------------------------------------------------------
# 命令：机位停机登记（晚到记录，只追加）
# ---------------------------------------------------------------------------

def record_downtime(conn, body, role):
    if not isinstance(body, Mapping):
        raise BusinessError('Command body must be an object', 400)
    norm = normalize_quote_body(body)
    loom = read(norm, 'loom', 'code')
    if pick(conn, 'loom_positions', loom) is None and pick(conn, MACHINE_TABLE, loom) is None:
        raise BusinessError(f'Unknown loom reference {loom}', 404, code='unknown_reference')

    record_code = norm.get('code')
    if record_code is not None:
        record_code = read({'code': record_code}, 'code', 'code')
        if pick(conn, DOWN_TABLE, record_code):
            raise BusinessError('Existing downtime record has its own history', code='duplicate_code')
    else:
        seq = conn.execute(f'SELECT COUNT(*) FROM {DOWN_TABLE}').fetchone()[0] + 1
        record_code = f'DT{seq:06d}'

    minute = _optional_int(norm, 'minute', 0, 1_000_000)
    origin_tag = normalize_origin(norm.get('clock_origin'))
    kind = body.get('record_kind') or body.get('kind') or 'late_stop'
    kind = read({'kind': kind}, 'kind', 'choice:late_stop:stop')
    reason = body.get('reason') or body.get('downtime_reason') or body.get('stop_reason') or 'late_report'
    reason = read({'reason': reason}, 'reason', 'text')
    note = body.get('note') or body.get('detail') or body.get('remark') or body.get('memo')
    if note is not None:
        note = read({'note': note}, 'note', 'text')
    if body.get('late') is False and kind == 'late_stop':
        kind = 'stop'

    conn.execute(
        f'INSERT INTO {DOWN_TABLE}(code, loom, record_kind, minute, clock_origin, reason, note, actor_role) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (record_code, loom, kind, minute, origin_tag, reason, note, role),
    )
    record = pick(conn, DOWN_TABLE, record_code)
    return {'status': 'recorded', 'downtime': record_code, 'code': record_code,
            'record_code': record_code, 'loom': loom, 'minute': minute,
            'record_kind': kind, 'clock_origin': origin_tag, 'record': record}


def get_downtime(conn, body, role):
    code = read(body, 'code', 'code')
    return require(conn, DOWN_TABLE, code)


def browse_downtime(conn, body, role):
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where, values = [], []
    loom = _first_present(body, LOOM_KEYS)
    if loom is not None:
        where.append('loom=?')
        values.append(read({'loom': loom}, 'loom', 'code'))
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''
    matches = rows(conn, f'SELECT * FROM {DOWN_TABLE}{where_sql} ORDER BY code LIMIT ?',
                   (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit - 1]['code'] if len(matches) > limit else None}


# ---------------------------------------------------------------------------
# 命令：凭报价号查当下能同时兑现两项工时的替机，并给出待重议标记
# ---------------------------------------------------------------------------

def evaluate_replacements(conn, body, role):
    if not isinstance(body, Mapping):
        raise BusinessError('Command body must be an object', 400)
    norm = normalize_quote_body(body)
    qcode = read(norm, 'code', 'code')
    q = pick(conn, QUOTE_TABLE, qcode)
    if q is None:
        raise BusinessError(f'Unknown quote {qcode}', 404, code='unknown_reference')
    order = require(conn, 'weave_orders', q['order_code'], live=True)
    motif = require(conn, 'jacquard_motifs', q['motif'], live=True)

    candidates = build_candidates(conn, order, motif, q['due_minute'], q['wait_coef'])
    down = down_loom_set(conn)
    quoted_loom = q['loom']

    pool = [c for c in candidates if c['loom'] != quoted_loom and c['loom'] not in down]
    dual, delivery_only, setup_only, neither = [], [], [], []
    for candidate in rank_candidates(pool):
        view = candidate_view(
            candidate,
            promised_delivery=q['delivery_minute'],
            promised_setup=q['setup_minutes'],
        )
        if view['matches_promise']:
            dual.append(view)
        elif view['delivery_ok']:
            delivery_only.append(view)
        elif view['setup_ok']:
            setup_only.append(view)
        else:
            neither.append(view)

    cross_pattern = bool(delivery_only and setup_only)
    if dual:
        target_status, verdict, label, needs_review = 'covered', 'dual_match', '可找到同时兑现两项工时的替机', False
    elif cross_pattern:
        target_status, verdict, label, needs_review = ('pending_review', 'cross_partial',
                                                       '待重议', True)
    elif delivery_only or setup_only:
        target_status, verdict, label, needs_review = ('pending_review', 'partial_one_side',
                                                       '待重议', True)
    else:
        target_status, verdict, label, needs_review = ('pending_review', 'no_viable_replacement',
                                                       '待重议', True)

    updated, changed = transition_quote_status(conn, q, target_status, role)
    downtime_rows = rows(conn,
        f'SELECT code, loom, record_kind, minute, clock_origin, reason, note, recorded_at '
        f'FROM {DOWN_TABLE} WHERE loom=? ORDER BY recorded_at, code',
        (quoted_loom,),
    )
    return {
        'status': updated['status'],
        'quote_status': updated['status'],
        'review_status': updated['status'],
        'verdict': verdict,
        'status_text': label,
        'label': label,
        'needs_renegotiation': needs_review,
        'pending_review': updated['status'] == 'pending_review',
        'status_changed': changed,
        'quote': q['code'],
        'quote_code': q['code'],
        'order': q['order_code'],
        'order_code': q['order_code'],
        'loom': quoted_loom,
        'machine': quoted_loom,
        'loom_code': quoted_loom,
        'promised_delivery_minute': q['delivery_minute'],
        'promised_setup_minutes': q['setup_minutes'],
        'delivery_minute': q['delivery_minute'],
        'setup_minutes': q['setup_minutes'],
        'promise': {
            'delivery_minute': q['delivery_minute'],
            'setup_minutes': q['setup_minutes'],
        },
        'downtime': downtime_rows,
        'downtime_records': downtime_rows,
        'replacements': dual,
        'dual_matches': dual,
        'partial_delivery': delivery_only,
        'partial_setup': setup_only,
        'delivery_only': delivery_only,
        'setup_only': setup_only,
        'unmatched': neither,
        'cross_pattern': cross_pattern,
        'candidates': dual + delivery_only + setup_only + neither,
    }


# ---------------------------------------------------------------------------
# 报价机位工况登记（独立两项工时的专用台账）
# ---------------------------------------------------------------------------

def remember_machine(conn, code, role, action):
    item = require(conn, MACHINE_TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        'INSERT INTO work_quote_machines_revisions(code, revision, actor_role, action, snapshot) '
        'VALUES (?, ?, ?, ?, ?)',
        (code, item['revision'], role, action, snapshot),
    )
    return item


def register_quote_machine(conn, body, role):
    norm = normalize_quote_body(body)
    code = read(norm, 'code', 'code')
    if pick(conn, MACHINE_TABLE, code):
        raise BusinessError('Existing quote machine has its own revision history', code='duplicate_code')
    condition = norm.get('condition_class') or body.get('condition') or 'A'
    condition = read({'condition_class': condition}, 'condition_class', 'text')
    delivery = read(norm, 'delivery_minute', 'int:1:1000000')
    setup = read(norm, 'setup_minutes', 'int:0:1000000')
    note = body.get('note')
    if note is not None:
        note = read({'note': note}, 'note', 'text')
    conn.execute(
        f'INSERT INTO {MACHINE_TABLE}(code, revision, withdrawn, condition_class, delivery_minute, setup_minutes, note) '
        'VALUES (?, 1, 0, ?, ?, ?, ?)',
        (code, condition, delivery, setup, note),
    )
    return remember_machine(conn, code, role, 'registered')


def current_quote_machine(conn, body, role):
    return require(conn, MACHINE_TABLE, read(body, 'code', 'code'))


def browse_quote_machines(conn, body, role):
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    condition = _first_present(body, CONDITION_KEYS)
    if condition is not None:
        where.append('condition_class=?')
        values.append(read({'condition_class': condition}, 'condition_class', 'text'))
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM {MACHINE_TABLE} WHERE {where_sql} ORDER BY code LIMIT ?',
                   (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit - 1]['code'] if len(matches) > limit else None}


def quote_machine_revisions(conn, body, role):
    code = read(body, 'code', 'code')
    item = require(conn, MACHINE_TABLE, code)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM work_quote_machines_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for record in records:
        record['snapshot'] = json.loads(record['snapshot'])
    return {'code': item['code'], 'revisions': records}


def withdraw_quote_machine(conn, body, role):
    code = read(body, 'code', 'code')
    previous = require(conn, MACHINE_TABLE, code)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    conn.execute(f'UPDATE {MACHINE_TABLE} SET withdrawn=1, revision=revision+1 WHERE code=?', (code,))
    return remember_machine(conn, code, role, 'withdrawn')
