"""按织物长度估算包含固定穿经余耗与累计损耗的毛料。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('family', 'ends', 'thread_um', 'twist', 'color', 'grams_per_m')
TABLE = 'jacquard_motifs'


def values_for(conn, body):
    values = {
        'family': read(body, 'family', 'choice:botanical:geometric:stripe'),
        'ends': read(body, 'ends', 'int:12:2000'),
        'thread_um': read(body, 'thread_um', 'int:100:900'),
        'twist': read(body, 'twist', 'choice:S:Z'),
        'color': read(body, 'color', 'code'),
        'grams_per_m': read(body, 'grams_per_m', 'real:1:300'),
    }

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM jacquard_motifs_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO jacquard_motifs_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO jacquard_motifs(code, family, ends, thread_um, twist, color, grams_per_m) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE jacquard_motifs SET family=?, ends=?, thread_um=?, twist=?, color=?, grams_per_m=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE jacquard_motifs SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM jacquard_motifs WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'family': 'choice:botanical:geometric:stripe', 'ends': 'int:12:2000', 'thread_um': 'int:100:900', 'twist': 'choice:S:Z', 'color': 'code', 'grams_per_m': 'real:1:300'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    motif = require(conn,TABLE,read(body,'code','code'),live=True)
    meters = read(body,'meters','real:0.1:200')
    reserve = read(body,'reserve_percent','real:0:25',default=8)
    threading = math.ceil(motif['ends']/12)
    grams = math.ceil(threading + meters*motif['grams_per_m']*(1+reserve/100))
    return {'status':'estimated','grams':grams,'threading_grams':threading,'motif_revision':motif['revision']}
