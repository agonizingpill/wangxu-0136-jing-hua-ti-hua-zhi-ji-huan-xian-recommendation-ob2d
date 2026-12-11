"""把已装经轴的张力距离折算成调整工时，容量不够则不占排产队列。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('running', 'capacity', 'current_um', 'free_after', 'close_at', 'rate')
TABLE = 'loom_positions'


def values_for(conn, body):
    values = {
        'running': read(body, 'running', 'code'),
        'capacity': read(body, 'capacity', 'int:12:2200'),
        'current_um': read(body, 'current_um', 'int:100:900'),
        'free_after': read(body, 'free_after', 'int:0:1000000'),
        'close_at': read(body, 'close_at', 'int:1:1000000'),
        'rate': read(body, 'rate', 'real:0.05:10'),
    }
    require(conn, 'jacquard_motifs', values['running'], live=True)
    if values['free_after'] > values['close_at']:
        raise BusinessError('Loom shift closes before machine is free')
    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM loom_positions_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO loom_positions_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO loom_positions(code, running, capacity, current_um, free_after, close_at, rate) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
    expect(body, ('code', 'if_revision', *FIELDS))
    previous = checked_revision(conn, body)
    values = values_for(conn, {**previous, **body})
    if all(previous[name] == values[name] for name in FIELDS):
        return previous
    conn.execute(
        'UPDATE loom_positions SET running=?, capacity=?, current_um=?, free_after=?, close_at=?, rate=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE loom_positions SET withdrawn=1, revision=revision+1 WHERE code=?',
        (previous['code'],),
    )
    return remember(conn, previous['code'], role, 'withdrawn')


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
    matches = rows(conn, f'SELECT * FROM loom_positions WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'running': 'code', 'capacity': 'int:12:2200', 'current_um': 'int:100:900', 'free_after': 'int:0:1000000', 'close_at': 'int:1:1000000', 'rate': 'real:0.05:10'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    loom = require(conn,TABLE,read(body,'code','code'),live=True)
    motif = require(conn,'jacquard_motifs',read(body,'motif','code'),live=True)
    meters = read(body,'meters','real:0.1:200')
    if loom['capacity'] < motif['ends']:
        return {'status':'capacity_conflict'}
    selector = 6 if loom['running']==motif['code'] else 19
    preparation = selector + math.ceil(abs(loom['current_um']-motif['thread_um'])/5)
    run = math.ceil(meters / loom['rate'])
    finish = loom['free_after']+preparation+run
    return {'status':'available' if finish<=loom['close_at'] else 'shift_conflict','preparation':preparation,
            'finish':finish,'loom_revision':loom['revision'],'run':run}
