"""按捻向、直径偏差和克数找合格纱批，缺测不得当零损耗。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('shade', 'spun_um', 'twist', 'grams', 'dry', 'shelf')
TABLE = 'spool_lots'


def values_for(conn, body):
    values = {
        'shade': read(body, 'shade', 'code'),
        'spun_um': read(body, 'spun_um', 'int:100:900'),
        'twist': read(body, 'twist', 'choice:S:Z'),
        'grams': read(body, 'grams', 'int:0:100000'),
        'dry': read(body, 'dry', 'flag'),
        'shelf': read(body, 'shelf', 'code'),
    }

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM spool_lots_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO spool_lots_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO spool_lots(code, shade, spun_um, twist, grams, dry, shelf) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE spool_lots SET shade=?, spun_um=?, twist=?, grams=?, dry=?, shelf=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE spool_lots SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM spool_lots WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'shade': 'code', 'spun_um': 'int:100:900', 'twist': 'choice:S:Z', 'grams': 'int:0:100000', 'dry': 'flag', 'shelf': 'code'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain.jacquard_motifs import evaluate as needed
    motif = require(conn,'jacquard_motifs',read(body,'motif','code'),live=True)
    requirement = needed(conn,{'code':motif['code'],'meters':read(body,'meters','real:0.1:200')},role)
    limit = read(body,'tolerance','int:1:150',default=15)
    ready,rejected = [],[]
    for spool in active(conn,TABLE):
        delta = abs(motif['thread_um']-spool['spun_um'])
        failures = [name for name,ok in {'twist':spool['twist']==motif['twist'],'size':delta<=limit,
                     'dry':spool['dry'],'shade':spool['shade']==motif['color'],'mass':spool['grams']>=requirement['grams']}.items() if not ok]
        if failures:
            rejected.append({'spool':spool['code'],'reasons':failures})
        else:
            ready.append({'spool':spool['code'],'delta_um':delta,'spool_revision':spool['revision'],'grams':requirement['grams']})
    return {'status':'matched' if ready else 'shortage','lots':sorted(ready,key=lambda row:(row['delta_um'],row['spool'])),
            'rejected':sorted(rejected,key=lambda row:row['spool'])}
