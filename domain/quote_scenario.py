"""按叙事构造“两米蕨纹”工时报价复盘世界并逐步回放。

``seed_story`` 只负责落数据（可被测试与 ``python3 -m app quote-seed`` 复用）；
``demo`` 在两个临时库上分别回放“五天换起点 / 停机待重议”的小班故事和
“64 台机 + 32 筒纱”的性能世界，全部经真实 dispatch 接口，并测量五张报价的
中位用时，返回可直接 ``json.dumps`` 的复盘报告。
"""
import json
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from domain import seed as catalog_seed
from domain import jacquard_motifs, spool_lots, weave_orders, work_quotes
from runtime import dispatch, storage

FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures' / 'quote_day.json'


def story_fixture():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))


def seed_story(conn, *, scale=False, story=True, base_catalog=True):
    """Install the narrative scenario into an open transaction.

    ``story`` controls the small 甲/乙/丙三机班世界；``scale`` controls the
    64 机 + 32 纱性能世界。两个世界可分别落库，避免候选池互相干扰。
    """
    data = story_fixture()
    if base_catalog:
        catalog_seed.seed(conn)  # FERN / OL-07 等基础目录，幂等
    elif jacquard_motifs.pick(conn, 'jacquard_motifs', 'FERN') is None:
        jacquard_motifs.register(conn, {
            'code': 'FERN', 'family': 'botanical', 'ends': 144,
            'thread_um': 320, 'twist': 'S', 'color': 'olive', 'grams_per_m': 41,
        }, 'admin')

    order = data['story_order']
    if story:
        if not base_catalog and spool_lots.pick(conn, 'spool_lots', 'OL-STORY') is None:
            spool_lots.register(conn, {
                'code': 'OL-STORY', 'shade': 'olive', 'spun_um': 324,
                'twist': 'S', 'grams': 220, 'dry': 1, 'shelf': 'S-STORY',
            }, 'admin')
        if weave_orders.pick(conn, 'weave_orders', order['code']) is None:
            weave_orders.register(conn, {
                'code': order['code'],
                'motif': order['motif'],
                'meters': order['meters'],
                'due_by': order['due_minute'],
                'priority': 2,
                'class_group': order['class_group'],
                'hold_cost': order['wait_fee_coef'],
                'wait_fee_coef': order['wait_fee_coef'],
            }, 'admin')

        for machine in data['story_machines']:
            if work_quotes.pick(conn, work_quotes.MACHINE_TABLE, machine['code']) is None:
                work_quotes.register_quote_machine(conn, {
                    'code': machine['code'],
                    'condition_class': machine['condition_class'],
                    'delivery_minute': machine['delivery_minute'],
                    'setup_minutes': machine['setup_minutes'],
                    'note': machine.get('role', ''),
                }, 'admin')

    result = {'story_machines': len(data['story_machines']) if story else 0}

    if scale:
        scale_cfg = data['scale']
        scale_order = scale_cfg['order_code']
        if weave_orders.pick(conn, 'weave_orders', scale_order) is None:
            weave_orders.register(conn, {
                'code': scale_order,
                'motif': 'FERN',
                'meters': 2,
                'due_by': 80,
                'priority': 2,
                'class_group': '五天一班',
                'hold_cost': 20,
                'wait_fee_coef': 20,
            }, 'admin')
        a = scale_cfg['condition_a_count']
        b = scale_cfg['condition_b_count']
        a_pair = scale_cfg['condition_a_pair']
        b_pair = scale_cfg['condition_b_pair']
        added_machines = 0
        for i in range(1, a + 1):
            code = f'QA-A-{i:02d}'
            if work_quotes.pick(conn, work_quotes.MACHINE_TABLE, code) is None:
                work_quotes.register_quote_machine(conn, {
                    'code': code, 'condition_class': 'A',
                    'delivery_minute': a_pair['delivery_minute'],
                    'setup_minutes': a_pair['setup_minutes'],
                }, 'admin')
                added_machines += 1
        for i in range(1, b + 1):
            code = f'QA-B-{i:02d}'
            if work_quotes.pick(conn, work_quotes.MACHINE_TABLE, code) is None:
                work_quotes.register_quote_machine(conn, {
                    'code': code, 'condition_class': 'B',
                    'delivery_minute': b_pair['delivery_minute'],
                    'setup_minutes': b_pair['setup_minutes'],
                }, 'admin')
                added_machines += 1
        added_spools = 0
        for i in range(1, scale_cfg['spool_count'] + 1):
            code = f'QS-{i:02d}'
            if spool_lots.pick(conn, 'spool_lots', code) is None:
                spool_lots.register(conn, {
                    'code': code,
                    'shade': 'olive',
                    'spun_um': 312 + (i % 17),
                    'twist': 'S',
                    'grams': 220,
                    'dry': 1,
                    'shelf': f'S-Q-{i:02d}',
                }, 'admin')
                added_spools += 1
        result.update({'scale_machines_added': added_machines,
                       'scale_spools_added': added_spools,
                       'scale_machine_total': a + b})
    return result


def _call(command, body, path, role='admin'):
    return dispatch.invoke(command, body, role, path)


def candidate_summary(view):
    return {'loom': view['loom'], 'delivery_minute': view['delivery_minute'],
            'setup_minutes': view['setup_minutes']}


def _run_story_world(directory, data, origins):
    """五天换起点 + 停机 + 跨错配替机 + 原号重试（小班三机世界）。"""
    path = Path(directory) / 'story.sqlite3'
    with storage.transaction(path) as conn:
        seed_result = seed_story(conn, scale=False, base_catalog=False)

    expected = data['expected_quote']
    review_expected = data['expected_review_after_downtime']

    five_days = []
    for index, origin in enumerate(origins, start=1):
        response = _call('issue-work-quote', {
            'code': f'Q-DAY-{index}',
            'order': data['story_order']['code'],
            'clock_origin': origin,
        }, path)
        five_days.append({
            'day': index, 'origin': origin, 'quote': response['quote'],
            'loom': response['loom'],
            'delivery_minute': response['delivery_minute'],
            'setup_minutes': response['setup_minutes'],
            'status': response['status'],
        })
    invariant = {
        'same_loom': len({row['loom'] for row in five_days}) == 1,
        'same_pair': len({(row['delivery_minute'], row['setup_minutes']) for row in five_days}) == 1,
        'matches_story': (five_days[0]['loom'], five_days[0]['delivery_minute'],
                          five_days[0]['setup_minutes']) == (
            expected['loom'], expected['delivery_minute'], expected['setup_minutes']),
    }
    if not all(invariant.values()):
        raise RuntimeError(f'origin invariance failed: {invariant} {five_days}')

    quote_body = {'code': 'Q-STORY', 'order': data['story_order']['code'], 'clock_origin': 480}
    quote = _call('issue-work-quote', quote_body, path)
    if (quote['loom'], quote['delivery_minute'], quote['setup_minutes']) != (
            expected['loom'], expected['delivery_minute'], expected['setup_minutes']):
        raise RuntimeError(f'canonical quote mismatch: {quote}')

    downtime = _call('record-loom-downtime', {
        'code': 'D-LJIA-1', 'loom': expected['loom'], 'minute': 14,
        'reason': 'late_report', 'note': '报价发出后补记的晚到停机',
    }, path)

    review = _call('quote-replacements', {'code': 'Q-STORY'}, path)
    review_checks = {
        'status': review['status'] == review_expected['status'],
        'verdict': review['verdict'] == review_expected['verdict'],
        'cross_pattern': review['cross_pattern'] is review_expected['cross_pattern'],
        'delivery_partials': [row['loom'] for row in review['partial_delivery']]
                             == review_expected['partial_delivery_looms'],
        'setup_partials': [row['loom'] for row in review['partial_setup']]
                          == review_expected['partial_setup_looms'],
        'no_dual_match': review['replacements'] == [],
    }
    if not all(review_checks.values()):
        raise RuntimeError(f'replacement review failed: {review_checks}')

    retry = _call('issue-work-quote', quote_body, path)
    with storage.transaction(path, write=False) as conn:
        quote_rows = conn.execute(
            'SELECT COUNT(*) AS n FROM work_quotes WHERE code=?', ('Q-STORY',)).fetchone()['n']
    retry_same = (retry['quote'] == quote['quote']
                  and retry['loom'] == quote['loom']
                  and retry['delivery_minute'] == quote['delivery_minute']
                  and retry['setup_minutes'] == quote['setup_minutes']
                  and quote_rows == 1)
    if not retry_same:
        raise RuntimeError('retry duplicated the quote')

    return {
        'path': str(path),
        'seed': seed_result,
        'five_days': five_days,
        'origin_invariance': invariant,
        'canonical_quote': {k: quote[k] for k in (
            'status', 'quote', 'order', 'loom', 'condition_class',
            'delivery_minute', 'setup_minutes', 'due_minute', 'wait_fee_coef', 'score')},
        'downtime': {'code': downtime['code'], 'loom': downtime['loom'],
                     'status': downtime['status']},
        'review': {
            'status': review['status'], 'verdict': review['verdict'],
            'status_text': review['status_text'], 'cross_pattern': review['cross_pattern'],
            'replacements': [r['loom'] for r in review['replacements']],
            'partial_delivery': [candidate_summary(r) for r in review['partial_delivery']],
            'partial_setup': [candidate_summary(r) for r in review['partial_setup']],
        },
        'review_checks': review_checks,
        'retry': {'same_quote': retry_same, 'quote_rows': quote_rows},
    }


def _run_scale_world(directory, data, origins):
    """64 台机（甲乙各 32）+ 32 筒合用纱：连开五张报价测中位用时。"""
    scale_cfg = data['scale']
    path = Path(directory) / 'scale.sqlite3'
    with storage.transaction(path) as conn:
        seed_result = seed_story(conn, scale=True, story=False, base_catalog=False)

    timings_ms = []
    scale_results = []
    for index in range(1, scale_cfg['quotes'] + 1):
        body = {'code': f'Q-PERF-{index}', 'order': scale_cfg['order_code'],
                'clock_origin': origins[index - 1]}
        started = time.perf_counter()
        result = _call('issue-work-quote', body, path)
        elapsed_ms = (time.perf_counter() - started) * 1000
        timings_ms.append(round(elapsed_ms, 3))
        scale_results.append({
            'quote': result['quote'], 'loom': result['loom'],
            'delivery_minute': result['delivery_minute'],
            'setup_minutes': result['setup_minutes'],
        })
    median_ms = round(statistics.median(timings_ms), 3)
    scale_invariant = {
        'all_same_machine_and_pair': len({(r['delivery_minute'], r['setup_minutes'])
                                         for r in scale_results}) == 1
        and len({r['loom'] for r in scale_results}) == 1,
        'pair_is_condition_a': (scale_results[0]['delivery_minute'],
                                scale_results[0]['setup_minutes']) == (
            scale_cfg['condition_a_pair']['delivery_minute'],
            scale_cfg['condition_a_pair']['setup_minutes']),
        'median_within_limit': median_ms <= scale_cfg['median_limit_ms'],
    }
    return {
        'path': str(path),
        'machines': seed_result.get('scale_machine_total', 64),
        'spools': scale_cfg['spool_count'],
        'timings_ms': timings_ms,
        'median_ms': median_ms,
        'limit_ms': scale_cfg['median_limit_ms'],
        'results': scale_results,
        'checks': scale_invariant,
    }


def demo():
    data = story_fixture()
    origins = data['timing_origins']
    with TemporaryDirectory(prefix='quote-replay-') as directory:
        story_report = _run_story_world(directory, data, origins)
        scale_report = _run_scale_world(directory, data, origins)

    all_pass = (all(story_report['origin_invariance'].values())
                and all(story_report['review_checks'].values())
                and story_report['retry']['same_quote']
                and scale_report['checks']['all_same_machine_and_pair']
                and scale_report['checks']['pair_is_condition_a'])
    return {'story': {k: v for k, v in story_report.items() if k != 'path'},
            'scale': {k: v for k, v in scale_report.items() if k != 'path'},
            'all_checks_pass': all_pass}


def seed_quote(path=None):
    with storage.transaction(path) as conn:
        return seed_story(conn, scale=True, base_catalog=True)
