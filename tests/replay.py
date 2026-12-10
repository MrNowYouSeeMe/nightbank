import argparse
import json
import math
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from feature_fixtures import FEATURES
from night_fixture import FIXTURES

BUILT_INS = {'account.balance', 'txn.hour', 'txn.geo_is_home',
             'txn.amount_pct_of_monthly_avg', 'counterparty.is_new',
             'counterparty.first_seen_days', 'counterparty.confirmed_fraud',
             'counterparty.mins_since_beneficiary_add'}
RAW_INVALID_JSON = (
    b'', b'{', b'[]', b'null', b'"not an object"', b'42',
    b'{"amount":NaN}', b'{"amount":Infinity}', b'{"amount":-Infinity}',
    b'{"memo":"\xff"}', b'{"memo":"test",}', b'{} {}',
)


def strict_json(raw):
    def reject_constant(value):
        raise ValueError(f'Invalid JSON constant: {value}')

    return json.loads(raw.decode('utf-8'), parse_constant=reject_constant)


def delivery_groups(fixture):
    rows = fixture['deliveries']
    cursor = 0
    visited = set()
    while cursor < len(rows):
        row = rows[cursor]
        cursor += 1
        if row['wave'] == 'seq':
            yield [row]
            continue
        block = row['block']
        if block in visited:
            raise ValueError(f'Wave {block} appears in disjoint blocks')
        visited.add(block)
        by_seq = defaultdict(deque)
        by_seq[row['event']['seq']].append(row)
        while cursor < len(rows) and rows[cursor].get('block') == block:
            member = rows[cursor]
            by_seq[member['event']['seq']].append(member)
            cursor += 1
        pattern = fixture['waves'][block]
        if pattern['kind'] != 'ooo':
            raise ValueError(f"Unsupported wave kind {pattern['kind']}")
        group = [by_seq[seq].popleft() for seq in pattern['order']]
        if any(by_seq.values()):
            raise ValueError(f'Wave {block} order omits rows')
        yield group
    if visited != set(range(len(fixture['waves']))):
        raise ValueError('Unused wave descriptors')


def json_equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(json_equal(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(json_equal(a, b) for a, b in zip(actual, expected))
    return actual == expected


def payload_fingerprint(event):
    return json.dumps({key: value for key, value in event.items() if key != 'received_at'},
                      sort_keys=True, ensure_ascii=False)


def compare(status, actual, expected):
    assert status == expected['status'], f'HTTP {status}, expected {expected["status"]}: {actual!r}'
    body = expected['body']
    if status != 200:
        assert json_equal(actual, body), f'error body {actual!r}, expected {body!r}'
        return
    assert isinstance(actual, dict), f'expected response object: {actual!r}'
    for key in ('decision', 'reason_codes', 'matched_rules', 'actions'):
        assert key in actual and json_equal(actual[key], body[key]), f'{key}: {actual.get(key)!r}, expected {body[key]!r}'
    if 'balance_after' in body:
        assert json_equal(actual.get('balance_after'), body['balance_after']), f'balance_after: {actual.get("balance_after")!r}, expected {body["balance_after"]!r}'
        assert isinstance(actual.get('explanation'), str) and actual['explanation'].strip(), 'missing money explanation'
    else:
        assert actual.get('balance_after') is None, f'non-money balance: {actual.get("balance_after")!r}'
    received_facts = actual.get('facts', {})
    if 'facts' in body:
        assert isinstance(received_facts, dict), f'facts must be an object: {received_facts!r}'
        for name, value in body['facts'].items():
            assert name in received_facts and json_equal(received_facts[name], value), f'{name}: {received_facts.get(name)!r}, expected {value!r}'
        extras = {k for k in received_facts.keys() - body['facts'].keys()
                  if k in BUILT_INS or k in FEATURES or k.startswith('event.') or received_facts[k] is not None}
        assert not extras, f'unexpected facts: {sorted(extras)}'
    else:
        assert received_facts == {}, f'pre-rule/non-money facts: {received_facts!r}'


def call(base, path, data=None, timeout=8):
    req = Request(base.rstrip('/') + path, data=data, headers={'Content-Type': 'application/json'})
    start = time.monotonic()
    try:
        response = urlopen(req, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        result = response.status, strict_json(response.read())
    elapsed = time.monotonic() - start
    assert elapsed < timeout, f'{path} took {elapsed:.3f}s (limit {timeout}s)'
    status, payload = result
    return status, payload, elapsed


def health(base):
    deadline = time.monotonic() + 90
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status, body, _ = call(base, '/health', timeout=min(3, remaining))
            if status == 200 and body == {'status': 'ok'}:
                return
        except (OSError, ValueError, AssertionError):
            pass
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    raise AssertionError('GET /health did not return expected response within 90s')


def run_raw(base):
    for raw in RAW_INVALID_JSON:
        status, body, _ = call(base, '/decide', raw)
        compare(status, body, {'status': 400, 'body': {'error': 'MALFORMED_JSON'}})


def replay(base, fixture, token, late_wait=4.1):
    fixture = deepcopy(fixture)
    if token:
        for row in fixture['deliveries']:
            event = row['event']
            if 'session_id' in event:
                event['session_id'] += '-' + token
    first = {}
    latencies = []

    def send(row, delay=0.0):
        if delay:
            time.sleep(delay)
        data = json.dumps(row['event'], ensure_ascii=False).encode('utf-8')
        return call(base, '/decide', data)

    for group in delivery_groups(fixture):
        if len(group) == 1:
            row = group[0]
            if row['body'].get('error') == 'STALE_SEQ':
                time.sleep(late_wait)
            results = [send(row)]
        else:
            gap = min(0.025, 0.080 / (len(group) - 1))
            with ThreadPoolExecutor(max_workers=len(group)) as pool:
                futures = [pool.submit(send, row, i * gap) for i, row in enumerate(group)]
                results = [future.result() for future in futures]
        for row, (status, body, elapsed) in zip(group, results):
            event = row['event']
            latencies.append(elapsed)
            try:
                compare(status, body, row)
                if status in (200, 422):
                    fingerprint = payload_fingerprint(event)
                    if fingerprint in first:
                        assert json_equal(body, first[fingerprint]), 'duplicate must return the first actual response'
                    first[fingerprint] = body
            except AssertionError as error:
                raise AssertionError(f"{fixture['night']} seq={event.get('seq')} {event.get('type')}: {error}") from error
    return len(fixture['deliveries']), latencies


def main():
    parser = argparse.ArgumentParser(description='Replay Night Watch official-format JSON against a service')
    parser.add_argument('base_url', help='HTTP(S) URL of the service you want to test')
    parser.add_argument('--only', default='', help='case-insensitive substring of fixture filenames')
    parser.add_argument('--parallel', type=int, default=3, help='number of concurrent nights')
    parser.add_argument('--literal-session-ids', action='store_true')
    parser.add_argument('--skip-raw', action='store_true', help='skip the non-object/malformed HTTP tests')
    parser.add_argument('--fault-injection', action='store_true', help='run only cases for a service with controlled compiler failures')
    args = parser.parse_args()
    directories = ('fault',) if args.fault_injection else ('official', 'synthetic')
    paths = sorted(p for directory in directories for p in (FIXTURES / directory).glob('*.json')
                   if args.only.lower() in p.name.lower())
    if not paths or args.parallel < 1:
        parser.error('Select at least one fixture and set --parallel to a positive number')
    token = None if args.literal_session_ids else uuid4().hex[:10]
    health(args.base_url)
    if not args.skip_raw:
        run_raw(args.base_url)
        print(f'PASS raw HTTP malformed/non-object cases ({len(RAW_INVALID_JSON)})')
    passed = count = 0
    samples = []
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        running = {pool.submit(replay, args.base_url, json.loads(path.read_text(encoding='utf-8')), token): path
                   for path in paths}
        for future in as_completed(running):
            path = running[future]
            try:
                rows, latencies = future.result()
                count += rows
                samples.extend(latencies)
                passed += 1
                print(f'PASS {path.stem}: {rows} deliveries, max {max(latencies):.3f}s')
            except (OSError, ValueError, AssertionError) as error:
                print(f'FAIL {path.stem}: {error}')
    samples.sort()
    summary = ', '.join(f'{name} {samples[math.ceil(len(samples) * q) - 1]:.3f}s'
                        for name, q in [('p50', 0.5), ('p95', 0.95), ('p99', 0.99), ('max', 1)]) if samples else 'no passing latency samples'
    print(f'{passed}/{len(paths)} nights passed, {count} deliveries in passing nights, {summary}')
    return 0 if passed == len(paths) else 1


if __name__ == '__main__':
    raise SystemExit(main())
