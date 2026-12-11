"""组合机位与纱批，按延误机会成本、设置距离与夹耗推荐。"""
import json
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows


FIELDS = ('motif', 'meters', 'due_by', 'priority', 'class_group', 'hold_cost', 'wait_fee_coef')
TABLE = 'weave_orders'

# 叙事中的“等机费系数”在不同接口里可能使用的字段名，统一落到 wait_fee_coef。
COEF_ALIASES = ('wait_fee_coefficient', 'wait_coef', 'waiting_fee_coef',
                'waiting_coefficient', 'fee_coefficient', 'wait_fee_factor',
                'waiting_cost_coef', 'wait_fee', 'waiting_fee', 'wait_fee_rate',
                'waiting_fee_rate', 'machine_wait_fee_coef', 'idle_fee_coef',
                'wait_fee_ratio', 'hold_fee_coef', 'hold_cost_coefficient')


def normalize_body(body):
    """Map tolerant coefficient aliases onto the canonical field."""
    if not isinstance(body, dict):
        return body
    normalized = dict(body)
    if 'wait_fee_coef' not in normalized:
        for alias in COEF_ALIASES:
            if alias in normalized and normalized[alias] is not None:
                normalized['wait_fee_coef'] = normalized[alias]
                break
    return normalized


def values_for(conn, body):
    body = normalize_body(body)
    values = {
        'motif': read(body, 'motif', 'code'),
        'meters': read(body, 'meters', 'real:0.1:200'),
        'due_by': read(body, 'due_by', 'int:1:1000000'),
        'priority': read(body, 'priority', 'int:1:3'),
        'class_group': read(body, 'class_group', 'text'),
        'hold_cost': read(body, 'hold_cost', 'real:0:50'),
        'wait_fee_coef': read(body, 'wait_fee_coef', 'real:0:1000000', default=0),
    }
    require(conn, 'jacquard_motifs', values['motif'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM weave_orders_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO weave_orders_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
        (code, item['revision'], role, action, snapshot),
    )
    return item


def register(conn, body, role):
    code = read(body, 'code', 'code')
    expect(body, ('code', *FIELDS, *COEF_ALIASES))
    if pick(conn, TABLE, code):
        raise BusinessError('Existing code has its own revision history', code='duplicate_code')
    values = values_for(conn, body)
    conn.execute(
        'INSERT INTO weave_orders(code, motif, meters, due_by, priority, class_group, hold_cost, wait_fee_coef) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (code, *(values[name] for name in FIELDS)),
    )
    return remember(conn, code, role, 'registered')


def checked_revision(conn, body):
    code = read(body, 'code', 'code')
    previous = require(conn, TABLE, code, live=True)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    return previous


def revise(conn, body, role):
    expect(body, ('code', 'if_revision', *FIELDS, *COEF_ALIASES))
    previous = checked_revision(conn, body)
    values = values_for(conn, {**previous, **normalize_body(body)})
    if all(previous[name] == values[name] for name in FIELDS):
        return previous
    conn.execute(
        'UPDATE weave_orders SET motif=?, meters=?, due_by=?, priority=?, class_group=?, hold_cost=?, wait_fee_coef=?, '
        'revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE weave_orders SET withdrawn=1, revision=revision+1 WHERE code=?',
        (previous['code'],),
    )
    return remember(conn, previous['code'], role, 'withdrawn')


def browse(conn, body, role):
    body = normalize_body(body)
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    for column in FIELDS:
        if column in body:
            where.append(column + '=?')
            values.append(values_for_filter(column, body))
    expect(body, ('limit', 'after', *FIELDS, *COEF_ALIASES))
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM weave_orders WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'motif': 'code', 'meters': 'real:0.1:200', 'due_by': 'int:1:1000000', 'priority': 'int:1:3',
                 'class_group': 'text', 'hold_cost': 'real:0:50', 'wait_fee_coef': 'real:0:1000000'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain import loom_positions, spool_lots
    order = require(conn,TABLE,read(body,'code','code'),live=True)
    spool = spool_lots.evaluate(conn,{'motif':order['motif'],'meters':order['meters']},role)
    choices = []
    for loom in active(conn,'loom_positions'):
        span = loom_positions.evaluate(conn,{'code':loom['code'],'motif':order['motif'],'meters':order['meters']},role)
        if span['status']!='available' or span['finish']>order['due_by']:
            continue
        for lot in spool['lots']:
            score = span['preparation']+lot['delta_um']/5+order['hold_cost']*span['finish']/order['due_by']
            choices.append({'loom':loom['code'],'loom_revision':span['loom_revision'],'finish':span['finish'],
                            'cost':round(score,5),'order_revision':order['revision'],**lot})
    choices.sort(key=lambda item:(item['cost'],item['finish'],item['loom'],item['spool']))
    return {'status':'recommended' if choices else 'manual_schedule','pairs':choices}
