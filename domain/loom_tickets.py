"""事务内根据实时推荐扣减毛纱并占用机位，重试使用同一锁纱单。"""
import json
from runtime.errors import BusinessError
from runtime.records import expect, pick, read, require, rows


FIELDS = ('order_code', 'loom', 'spool', 'held_grams', 'expected_order', 'expected_spool', 'finish')
TABLE = 'loom_tickets'


def values_for(conn, body):
    values = {
        'order_code': read(body, 'order_code', 'code'),
        'loom': read(body, 'loom', 'code'),
        'spool': read(body, 'spool', 'code'),
        'held_grams': read(body, 'held_grams', 'int:1:100000'),
        'expected_order': read(body, 'expected_order', 'int:1:1000000'),
        'expected_spool': read(body, 'expected_spool', 'int:1:1000000'),
        'finish': read(body, 'finish', 'int:1:1000000'),
    }
    require(conn, 'weave_orders', values['order_code'], live=True)
    require(conn, 'loom_positions', values['loom'], live=True)
    require(conn, 'spool_lots', values['spool'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM loom_tickets_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO loom_tickets_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
        (code, item['revision'], role, action, snapshot),
    )
    return item


def register(conn, body, role):
    code = read(body, 'code', 'code')
    expect(body, ('code', *FIELDS))
    if pick(conn, TABLE, code):
        raise BusinessError('Existing code has its own revision history', code='duplicate_code')
    values = values_for(conn, body)
    conn.execute(
        'INSERT INTO loom_tickets(code, order_code, loom, spool, held_grams, expected_order, expected_spool, finish) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (code, *(values[name] for name in FIELDS)),
    )
    return remember(conn, code, role, 'registered')


def browse(conn, body, role):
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
    expect(body, ('limit', 'after', *FIELDS))
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM loom_tickets WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'order_code': 'code', 'loom': 'code', 'spool': 'code', 'held_grams': 'int:1:100000', 'expected_order': 'int:1:1000000', 'expected_spool': 'int:1:1000000', 'finish': 'int:1:1000000'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain import weave_orders, loom_positions, spool_lots
    expect(body, ('code', 'order', 'if_order'))
    code = read(body,'code','code')
    order = read(body,'order','code')
    revision = read(body,'if_order','int:1:1000000')
    prior = pick(conn,TABLE,code)
    if prior:
        if (prior['order_code'], prior['expected_order']) != (order, revision) or prior['withdrawn']:
            raise BusinessError('Ticket code belongs to a different turn',code='ticket_conflict')
        return {'status':'reserved','ticket':code,'grams':prior['held_grams'],'finish':prior['finish']}
    if conn.execute('SELECT 1 FROM loom_tickets WHERE order_code=?', (order,)).fetchone():
        return {'status':'order_already_reserved','ticket':None}
    candidates = weave_orders.evaluate(conn,{'code':order},role)['pairs']
    if not candidates:
        return {'status':'needs_new_slot','ticket':None}
    match = candidates[0]
    if revision != match['order_revision']:
        return {'status':'order_changed','ticket':None}
    spool = require(conn,'spool_lots',match['spool'],live=True)
    spool_lots.revise(conn,{'code':spool['code'],'if_revision':spool['revision'],'grams':spool['grams']-match['grams']},role)
    loom_positions.revise(conn,{'code':match['loom'],'if_revision':match['loom_revision'],'free_after':match['finish']},role)
    register(conn,{'code':code,'order_code':order,'loom':match['loom'],'spool':match['spool'],
                  'held_grams':match['grams'],'expected_order':match['order_revision'],'expected_spool':spool['revision'],
                  'finish':match['finish']},role)
    return {'status':'reserved','ticket':code,'grams':match['grams'],'finish':match['finish']}
