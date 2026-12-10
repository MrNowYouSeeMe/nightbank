"""Real loopback HTTP verification, including arrival capture and load measurements."""

from __future__ import annotations

import asyncio
import json
import math
import random
import socket
import time
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
from statistics import mean
from threading import Thread

import httpx
import pytest
import uvicorn
from feature_fixtures import FEATURES
from night_fixture import FIXTURES, Night, rule, rules
from replay import health, replay, run_raw

from main import create_app
from nightbank.compiler import Compiler


class CaptureOfficialArrivals:
    def __init__(self, app):
        self.app = app
        self.arrivals = defaultdict(list)

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] != '/decide':
            await self.app(scope, receive, send)
            return
        chunks = []

        async def capture():
            message = await receive()
            if message['type'] == 'http.request':
                chunks.append(message.get('body', b''))
                if not message.get('more_body'):
                    try:
                        event = json.loads(b''.join(chunks))
                    except (ValueError, RecursionError):
                        return message
                    if isinstance(event, dict):
                        name = event.get('session_id', '')
                        if isinstance(name, str) and name.startswith(('S-014-', 'qa-renamed-night-')):
                            self.arrivals[name].append(event['seq'])
            return message

        await self.app(scope, capture, send)


@pytest.fixture(scope='module')
def real_api():
    observer = CaptureOfficialArrivals(create_app(Compiler(enable_openai=False)))
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(observer, lifespan='on', log_level='critical', ws='none'))
    worker = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    before = time.perf_counter()
    worker.start()
    base = f'http://127.0.0.1:{port}'
    try:
        health(base)
        print(f'LOOPBACK cold readiness={time.perf_counter() - before:.3f}s')
        yield base, observer
    finally:
        server.should_exit = True
        worker.join(10)
        sock.close()
        assert not worker.is_alive(), 'loopback API did not shut down'


def renamed_night(original):
    variant = deepcopy(original)
    replacements = {'S-014': 'qa-renamed-night', 'A-113': 'A-4041', 'C-113': 'C-4041', 'X-771': 'X-9001'}
    for row in variant['deliveries']:
        event = row['event']
        event['session_id'] = replacements[event['session_id']]
        for name in ('ts', 'received_at'):
            event[name] = (datetime.fromisoformat(event[name]) + timedelta(hours=2)).isoformat()
        if 'config' in event:
            config = event['config']
            for field in ('night_start', 'night_end'):
                config[field] = (datetime.fromisoformat(config[field]) + timedelta(hours=2)).isoformat()
            config['accounts'] = [{'account_id': 'A-4041', 'customer_id': 'C-4041', 'balance': 94_000}]
        if 'customer' in event:
            event['customer']['id'] = 'C-4041'
        if 'account_id' in event:
            event['account_id'] = 'A-4041'
        if 'counterparty' in event:
            event['counterparty']['account_id'] = 'X-9001'
        for entry in event.get('config', event).get('rules', {}).get('rules', []):
            entry['text'] = entry['text'].replace('50000', '60000').replace('the amount is at least 60000 Taka',
                                                                          'the amount is 60000 Taka or more')
        if event['seq'] == 6:
            event['amount'] = 60_000
            # The inclusive threshold now fires the first, stopping rule. It still echoes the second rule's fact.
            row['body'] = {'decision': 'DECLINE', 'reason_codes': ['ACCOUNT_TAKEOVER'], 'matched_rules': ['R-ATO-02'],
                           'actions': [{'type': 'FREEZE', 'account_id': 'A-4041'}], 'balance_after': 94_000,
                           'facts': {'f.mins_since_sim_swap': 15, 'counterparty.is_new': True,
                                     'f.out_count_10m': 0, 'f.failed_logins_45m': 2},
                           'explanation': 'Declined and froze the renamed account.'}
    variant['night'] = 'QA renamed midnight threshold variant'
    return variant


def test_official_and_independently_recalculated_night_over_real_http(real_api):
    base, observer = real_api
    original = json.loads((FIXTURES / 'official' / 'Night_Watch_Night_0.json').read_text(encoding='utf-8'))
    run_raw(base)
    for data, name in ((original, 'S-014'), (renamed_night(original), 'qa-renamed-night')):
        delivered, _ = replay(base, data, 'qa-wire')
        assert delivered == 7
        assert observer.arrivals[name + '-qa-wire'] == [1, 2, 4, 3, 5, 6, 7]


def test_gap_wait_applies_only_to_first_delivery(real_api):
    base, _ = real_api
    night = Night('qa-gap-cached', opening=0)
    start = night.rows[0]['event']
    late_credit = night.make('SALARY_CREDIT', amount=100)
    bill = night.make('BILL_PAY', amount=10)
    top_up = night.make('SALARY_CREDIT', amount=100)
    later_bill = night.make('BILL_PAY', amount=10)
    gap = start['config']['gap_timeout_ms'] / 1000
    with httpx.Client(base_url=base, timeout=8) as client:
        assert client.post('/decide', json=start).status_code == 200
        before = time.perf_counter()
        first = client.post('/decide', json=bill)
        first_elapsed = time.perf_counter() - before
        assert first_elapsed >= gap
        assert (first.status_code, first.json()['decision'], first.json()['balance_after']) == (200, 'DECLINE', 0)
        late = client.post('/decide', json=late_credit)
        assert (late.status_code, late.json()) == (409, {'error': 'STALE_SEQ'})
        credit = client.post('/decide', json=top_up)
        assert (credit.status_code, credit.json()['balance_after']) == (200, 100)
        before = time.perf_counter()
        later_received_at = (night.ts + timedelta(seconds=1)).isoformat()
        duplicate = client.post('/decide', json=bill | {'received_at': later_received_at})
        duplicate_elapsed = time.perf_counter() - before
        assert duplicate_elapsed < gap
        assert (duplicate.status_code, duplicate.content) == (first.status_code, first.content)
        after = client.post('/decide', json=later_bill)
        assert (after.status_code, after.json()['decision'], after.json()['balance_after']) == (200, 'APPROVE', 90)
        assert client.post('/decide', json=night.make('SESSION_END')).status_code == 200
    print(f'LOOPBACK gap first={first_elapsed:.3f}s cached duplicate={duplicate_elapsed:.3f}s')


def test_health_and_thirty_pending_duplicates(real_api):
    async def run():
        base, _ = real_api
        night = Night('qa-thirty-duplicates', opening=100)
        earlier = night.make('SALARY_CREDIT', amount=5)
        duplicate = night.make('TRANSFER', amount=20)
        async with httpx.AsyncClient(base_url=base, timeout=8, limits=httpx.Limits(max_connections=40)) as client:
            latency = []
            await submit(client, night.rows[0]['event'], latency)
            tasks = [asyncio.create_task(submit(client, duplicate, latency)) for _ in range(30)]
            await asyncio.sleep(0.12)
            assert not any(task.done() for task in tasks)
            health_reply = await client.get('/health')
            assert (health_reply.status_code, health_reply.json()) == (200, {'status': 'ok'})
            await submit(client, earlier, latency)
            results = await asyncio.gather(*tasks)
            assert {response.content for response in results} == {results[0].content}
            assert results[0].json()['balance_after'] == 85
            debit = await submit(client, night.make('TRANSFER', amount=85), latency)
            assert (debit.json()['decision'], debit.json()['balance_after']) == ('APPROVE', 0)
            await submit(client, night.make('SESSION_END'), latency)
            assert (await client.get('/health')).json() == {'status': 'ok'}

    asyncio.run(run())


def summary(label, values):
    data = sorted(values)
    percentiles = {f'p{int(p * 100)}': data[math.ceil(len(data) * p) - 1] for p in (0.50, 0.95, 0.99)}
    fields = {'min': data[0], 'mean': mean(data), **percentiles, 'max': data[-1]}
    report = ', '.join(f'{name}={value * 1000:.2f}ms' for name, value in fields.items())
    print(f'{label}: {len(data)} passed, 0 failed, 0 timeout, {report}')


async def submit(client, event, latency):
    before = time.perf_counter()
    reply = await client.post('/decide', json=event)
    elapsed = time.perf_counter() - before
    assert elapsed < 8
    assert reply.status_code == 200, reply.text
    latency.append(elapsed)
    return reply


async def run_rush(client, count, seed, latency):
    night = Night(f'qa-rush-{count}-{seed}', opening=100)
    await submit(client, night.rows[0]['event'], latency)
    events = [night.make('TRANSFER') for _ in range(count)]
    random.Random(seed).shuffle(events)

    async def delayed(event, offset):
        await asyncio.sleep(offset / 1000)
        reply = (await submit(client, event, latency)).json()
        n = event['seq'] - 1
        assert reply['decision'] == ('APPROVE' if n <= 10 else 'DECLINE')
        assert reply['balance_after'] == max(0, 100 - 10 * n)

    await asyncio.gather(*(delayed(event, offset) for offset, event in enumerate(events)))


async def run_isolation(client, count, latency):
    async def isolated(index):
        night = Night(f'qa-parallel-{count}-{index}', opening=100 + index)
        await submit(client, night.rows[0]['event'], latency)
        reply = await submit(client, night.make('TRANSFER', amount=10), latency)
        assert reply.json()['balance_after'] == 90 + index

    await asyncio.gather(*(isolated(i) for i in range(count)))


async def run_history(client, latency):
    conditions = tuple(rule(f'If {item.phrase} is missing or null, approve it with no fraud reason and keep checking the rest.',
                            id=key) for key, item in FEATURES.items())
    night = Night('qa-10000-history', opening=1000, initial=rules(*conditions))
    probes = {}
    await submit(client, night.rows[0]['event'], latency)
    for index in range(1, 10001):
        await submit(client, night.make('LOGIN', success=False), latency)
        if index in (100, 1000, 5000, 10000):
            measured = []
            reply = await submit(client, night.make('TRANSFER'), measured)
            facts = reply.json()['facts']
            assert facts['f.failed_logins_20m'] == min(index, 1200)
            assert set(facts) == FEATURES.keys()
            probes[index] = measured[0]
            latency.extend(measured)
    return probes


def test_rush_isolation_and_long_history_benchmark(real_api):
    async def run():
        base, _ = real_api
        waited = time.perf_counter()
        cpu = time.process_time()
        async with httpx.AsyncClient(base_url=base, timeout=8, limits=httpx.Limits(max_connections=50)) as client:
            rush = []
            for n in (10, 20, 30):
                for seed in (5, 17, 33):
                    await run_rush(client, n, seed, rush)
            summary('LOOPBACK rush 10/20/30 three seeds', rush)
            isolated = []
            for n in (2, 5, 10):
                await run_isolation(client, n, isolated)
            summary('LOOPBACK isolated sessions 2/5/10', isolated)
            history = []
            probes = await run_history(client, history)
            summary('LOOPBACK 10k sequential history', history)
            print('LOOPBACK 49-fact probes ' + ', '.join(f'{count} rows={value * 1000:.2f}ms' for count, value in probes.items()))
        print(f'LOOPBACK benchmark wall={time.perf_counter() - waited:.3f}s, process CPU={time.process_time() - cpu:.3f}s')

    asyncio.run(run())
