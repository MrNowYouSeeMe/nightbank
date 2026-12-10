import asyncio
import json
import random
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from night_fixture import FIXTURES, START, Night, rule, rules
from replay import compare

from main import create_app
from nightbank import session as scheduler
from nightbank.compiler import Compiler
from nightbank.contract import Rejected, read_event
from nightbank.english import condition_tree, parts
from nightbank.facts import BUILT_INS, EVENT_PATHS, FEATURES
from nightbank.rules import CompileError, read_condition
from nightbank.session import Sessions

HOLD_RULE = rule('If the amount is at least 7 Taka, hold it for the analysts as an account takeover and keep checking the rest.')


def parsed(payload):
    return read_event(json.dumps(payload).encode())


def body(reply):
    return json.loads(reply.body)


async def submit(sessions, payload, age=0.0):
    return await sessions.answer(parsed(payload), asyncio.get_running_loop().time() - age)


def test_contract_and_catalog():
    assert (len(EVENT_PATHS), len(BUILT_INS), len(FEATURES)) == (36, 8, 49)
    with TestClient(create_app(Compiler(enable_openai=False))) as client:
        response = client.get('/health')
        assert (response.status_code, response.json()) == (200, {'status': 'ok'})
        response = client.post('/decide', content=b'{"amount":1,"amount":2}')
        assert (response.status_code, response.json()) == (400, {'error': 'MALFORMED_JSON'})


def test_cross_type_collision_preserves_processed_response_and_start_validation():
    with TestClient(create_app(Compiler(enable_openai=False))) as client:
        night = Night('cross-type-collision', opening=100)
        start = night.rows[0]['event']
        payment = night.make('TRANSFER', amount=10)
        start_reply = client.post('/decide', json=start)
        payment_reply = client.post('/decide', json=payment)
        assert start_reply.status_code == payment_reply.status_code == 200
        for conflicting in (payment | {'seq': 1}, start | {'seq': 2}):
            result = client.post('/decide', json=conflicting)
            assert (result.status_code, result.json()) == (409, {'error': 'PAYLOAD_MISMATCH'})
        redelivered_at = (night.ts + timedelta(seconds=30)).isoformat()
        start_retry = client.post('/decide', json=start | {'received_at': redelivered_at})
        payment_retry = client.post('/decide', json=payment | {'received_at': redelivered_at})
        assert (start_retry.status_code, start_retry.content) == (200, start_reply.content)
        assert (payment_retry.status_code, payment_retry.content) == (200, payment_reply.content)
        wrong_slot = client.post('/decide', json=start | {'seq': 3})
        assert (wrong_slot.status_code, wrong_slot.json()) == (400, {'error': 'INVALID_FIELD'})
        assert client.post('/decide', json=night.make('TRANSFER', amount=10)).json()['balance_after'] == 80

        unknown = Night('unknown-cross-type')
        unknown_start = unknown.rows[0]['event']
        without_start = client.post('/decide', json=unknown.make('TRANSFER') | {'seq': 1})
        assert (without_start.status_code, without_start.json()) == (400, {'error': 'UNKNOWN_SESSION'})
        invalid_start = client.post('/decide', json=unknown_start | {'seq': 2})
        assert (invalid_start.status_code, invalid_start.json()) == (400, {'error': 'INVALID_FIELD'})
        assert client.post('/decide', json=unknown_start).status_code == 200


@pytest.mark.parametrize(('kind', 'fields'), [
    ('TRANSFER', {}), ('SALARY_CREDIT', {}), ('BILL_PAY', {}), ('LOGIN', {}),
    ('RULES_UPDATE', {'rules': rules(decision='DECLINE', reason='CARD_TESTING')}),
])
def test_timestamp_only_retry_replays_each_reported_event_type(kind, fields):
    night = Night(f'received-at-retry-{kind}', opening=100)
    with TestClient(create_app(Compiler(enable_openai=False))) as client:
        assert client.post('/decide', json=night.rows[0]['event']).status_code == 200
        event = night.make(kind, **fields)
        original = client.post('/decide', json=event)
        assert original.status_code == 200
        retry = event | {'received_at': (night.ts + timedelta(seconds=10)).isoformat()}
        result = client.post('/decide', json=retry)
        assert (result.status_code, result.content) == (200, original.content)
        changed = client.post('/decide', json=retry | {'ts': retry['received_at']})
        assert (changed.status_code, changed.json()) == (409, {'error': 'PAYLOAD_MISMATCH'})
        invalid = client.post('/decide', json=retry | {'received_at': 'invalid'})
        assert (invalid.status_code, invalid.json()) == (400, {'error': 'INVALID_FIELD'})
        next_payment = client.post('/decide', json=night.make('TRANSFER'))
        expected = {'TRANSFER': 80, 'SALARY_CREDIT': 100, 'BILL_PAY': 80, 'LOGIN': 90, 'RULES_UPDATE': 100}
        assert next_payment.json()['balance_after'] == expected[kind]


def test_pending_start_reports_cross_type_collision_without_activating_session():
    class WaitingCompiler(Compiler):
        def __init__(self):
            super().__init__(enable_openai=False)
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        async def compile(self, config, seconds):
            self.entered.set()
            await self.release.wait()
            return await super().compile(config, seconds)

    async def run():
        night = Night('pending-start-collision', opening=100)
        start = night.rows[0]['event']
        payment = night.make('TRANSFER', amount=10)
        compiler = WaitingCompiler()
        sessions = Sessions(compiler)
        initiating = asyncio.create_task(submit(sessions, start))
        try:
            await asyncio.wait_for(compiler.entered.wait(), timeout=1)
            collision = await submit(sessions, payment | {'seq': 1})
            assert (collision.status, body(collision)) == (409, {'error': 'PAYLOAD_MISMATCH'})
            with pytest.raises(Rejected, match='UNKNOWN_SESSION'):
                await submit(sessions, payment)
            compiler.release.set()
            assert (await initiating).status == 200
            assert body(await submit(sessions, payment))['balance_after'] == 90
        finally:
            compiler.release.set()
            await asyncio.gather(initiating, return_exceptions=True)
            await sessions.close()

    asyncio.run(run())


def test_cancelling_waiter_preserves_pending_duplicate():
    async def run():
        night = Night('cancel-waiter', opening=100)
        earlier = night.make('TRANSFER', amount=10)
        later = night.make('TRANSFER', amount=20)
        sessions = Sessions(Compiler(enable_openai=False))
        try:
            await submit(sessions, night.rows[0]['event'])
            retry = later | {'received_at': (night.ts + timedelta(seconds=30)).isoformat()}
            first = asyncio.create_task(submit(sessions, later))
            surviving = asyncio.create_task(submit(sessions, retry))
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            assert body(await submit(sessions, earlier))['balance_after'] == 90
            original = await surviving
            assert body(original)['balance_after'] == 70
            assert await submit(sessions, later) == original
            assert await submit(sessions, retry) == original
        finally:
            await sessions.close()

    asyncio.run(run())


def test_expired_debit_cannot_mutate_balance_or_history():
    async def run():
        night = Night('expired-debit', opening=100)
        sessions = Sessions(Compiler(enable_openai=False))
        try:
            start = night.rows[0]['event']
            await submit(sessions, start)
            debit = night.make('TRANSFER', amount=50)
            dropped = await submit(sessions, debit, age=scheduler.COMMIT_BUDGET + 0.01)
            assert (dropped.status, body(dropped)) == (409, {'error': 'STALE_SEQ'})
            assert 2 not in sessions.active[start['session_id']].bank.history.by_seq
            credit = night.make('SALARY_CREDIT', amount=1)
            assert body(await submit(sessions, credit))['balance_after'] == 101
        finally:
            await sessions.close()

    asyncio.run(run())


def test_gap_does_not_reset_and_late_copy_is_stale():
    async def run():
        night = Night('gap-stability', opening=100)
        start = night.rows[0]['event']
        start['config']['gap_timeout_ms'] = 160
        missing = night.make('TRANSFER')
        next_event = night.make('TRANSFER', amount=20)
        future_event = night.make('TRANSFER', amount=30)
        sessions = Sessions(Compiler(enable_openai=False))
        try:
            await submit(sessions, start)
            first = asyncio.create_task(submit(sessions, next_event))
            await asyncio.sleep(0.11)
            duplicate = asyncio.create_task(submit(sessions, next_event))
            future = asyncio.create_task(submit(sessions, future_event))
            result = await asyncio.wait_for(first, timeout=0.13)
            assert body(result)['balance_after'] == 80
            assert await duplicate == result
            assert body(await future)['balance_after'] == 50
            assert (await submit(sessions, missing)).status == 409
        finally:
            await sessions.close()

    asyncio.run(run())


def test_compiler_timeout_isolated_and_update_does_not_activate(monkeypatch):
    class SlowCompiler(Compiler):
        async def compile(self, config, seconds):
            if config['version'] == 'slow':
                await asyncio.sleep(5)
            return await super().compile(config, seconds)

    async def run():
        monkeypatch.setattr(scheduler, 'MAX_COMPILE_SECONDS', 0.12)
        night = Night('slow-update', opening=100, initial=rules(HOLD_RULE))
        other = Night('healthy', opening=100)
        sessions = Sessions(SlowCompiler(enable_openai=False))
        try:
            await submit(sessions, night.rows[0]['event'])
            change = night.make('RULES_UPDATE', rules=rules(decision='DECLINE', version='slow'))
            compiling = asyncio.create_task(submit(sessions, change))
            await submit(sessions, other.rows[0]['event'])
            payment = await submit(sessions, other.make('TRANSFER', amount=10))
            assert body(payment)['balance_after'] == 90 and not compiling.done()
            failure = await compiling
            assert (failure.status, body(failure)) == (422, {'error': 'COMPILATION_FAILED'})
            assert await submit(sessions, change) == failure
            held = body(await submit(sessions, night.make('TRANSFER', amount=10)))
            assert (held['decision'], held['balance_after']) == ('HOLD', 90)
        finally:
            await sessions.close()

    asyncio.run(run())


def test_typed_rule_operator_edges():
    def matches(op, value, actual):
        return read_condition({'fact': 'event.memo', 'op': op, 'value': value}).matches({'event.memo': actual})

    assert not matches('eq', 1, True)
    assert not matches('neq', 1, True)
    assert not matches('neq', 'Cash', None)
    assert not matches('not_in', [1, 2], None)
    assert matches('not_in', [False], 0)
    assert not matches('is_missing', None, '')
    assert matches('contains_any', ['café', 'টাকা'], 'CAFE\u0301')
    assert not matches('eq', 'cash', 'Cash')


@pytest.mark.parametrize(('source', 'node', 'facts', 'expected'), [
    ('the sum of amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this event is 300 Taka',
     'f.out_sum_30m', {'f.out_sum_30m': 300, 'f.out_sum_30m_inc': 800}, True),
    ('the sum of amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this event, including this event if it qualifies is 300 Taka',
     'f.out_sum_30m_inc', {'f.out_sum_30m': 300, 'f.out_sum_30m_inc': 800}, False),
    ("the full minutes since this customer's latest failed login is 10 or less",
     'f.mins_since_fail', {'f.mins_since_fail': 10, 'f.mins_since_login': 90}, True),
    ("the full minutes since this customer's latest successful login is 10 or less",
     'f.mins_since_login', {'f.mins_since_fail': 10, 'f.mins_since_login': 90}, False),
    ('the memo is equal to " Cash AND টাকা "', 'event.memo', {'event.memo': ' Cash AND টাকা '}, True),
    ('the payment rail used is RTGS', 'event.rail', {'event.rail': 'RTGS'}, True),
    ('the merchant\'s country is none of these: "BD", "SG", and "NP"', 'event.merchant.country',
     {'event.merchant.country': 'SG'}, False),
    ('the amount of this payment is more than 50000 Taka', 'event.amount', {'event.amount': 50000}, False),
    ('the amount of this payment is at least 50000 Taka', 'event.amount', {'event.amount': 50000}, True),
])
def test_english_semantic_parity(source, node, facts, expected):
    condition, decision, reason, freeze, stop = parts(
        f"When {source}, decline it as card testing and don't check any further rules.")
    interpreted = read_condition(condition_tree(condition))
    assert interpreted.references() == {node}
    assert interpreted.matches(facts) is expected
    assert (decision, reason, freeze, stop) == ('DECLINE', 'CARD_TESTING', False, True)


@pytest.mark.parametrize(('phrase', 'fact'), [
    ('the kind of event', 'type'), ('the transaction amount', 'amount'),
    ('the sending account ID', 'account_id'), ('the ID of this customer', 'customer.id'),
    ('the segment of this customer', 'customer.segment'), ('the age group of this customer', 'customer.age_band'),
    ('the number of days since the account was opened', 'customer.account_age_days'),
    ('the number of days of inactivity before this night', 'customer.last_active_days'),
    ("the customer's average monthly spend", 'customer.avg_monthly_out'),
    ("the customer's usual city or district", 'customer.home_geo'),
    ('the city or district of this event', 'geo'), ('the ID of the device used', 'device_id'),
    ('the rail of the transfer', 'rail'), ('the note written by the customer', 'memo'),
    ('the receiving account identifier', 'counterparty.account_id'), ('the receiving bank', 'counterparty.bank'),
    ('the name of the receiving party', 'counterparty.name'),
    ('the date the payee was first paid by this customer', 'counterparty.first_seen'),
    ('the ID of the MFS agent', 'agent_id'), ('the payment card identifier', 'card_id'),
    ('the card-payment merchant identifier', 'merchant.id'), ('what the card-payment merchant sells', 'merchant.category'),
    ('the card-payment merchant country', 'merchant.country'), ('the card entry mode', 'entry_mode'),
    ('the kind of bill being paid', 'biller_category'), ('the salary payer', 'source'),
    ('where the remittance came from', 'source_country'), ('whether this login was successful', 'success'),
    ('the device before the change', 'old_device_id'), ('the device after this change', 'new_device_id'),
    ('how the password was reset', 'method'), ('the saved beneficiary account identifier', 'beneficiary.account_id'),
    ('the bank of the saved beneficiary', 'beneficiary.bank'), ('the name of the beneficiary being added', 'beneficiary.name'),
    ('the sequence of the event reviewed by the analyst', 'ref_seq'), ('the verdict of this review', 'verdict'),
])
def test_published_event_field_wording(phrase, fact):
    source = f'If {phrase} is missing or null, approve it with no fraud reason and keep checking the rest.'
    condition, *_ = parts(source)
    assert condition_tree(condition) == {'fact': f'event.{fact}', 'op': 'is_missing', 'value': None}


def test_cache_binds_rule_metadata_per_ruleset():
    async def run():
        compiler = Compiler(enable_openai=False)
        first = await compiler.compile(rules(HOLD_RULE), 1)
        different_id = {**HOLD_RULE, 'id': 'another-id', 'priority': 5}
        second = await compiler.compile(rules(different_id), 1)
        assert first.rules[0].id == 'R-01'
        assert second.rules[0].id == 'another-id'
        assert first.rules[0].condition is second.rules[0].condition
        try:
            await compiler.compile(rules({**HOLD_RULE, 'text': 'unrecognized rule'}), 1)
        except CompileError:
            pass
        else:
            raise AssertionError('Invalid text should fail compilation')
        assert 'unrecognized rule' not in compiler.cache

    asyncio.run(run())


def test_documented_compiler_fault_fixtures_over_http():
    class FailingCompiler(Compiler):
        async def compile(self, config, seconds):
            if config['version'] in ('FAULT-START', 'FAULT-UPDATE'):
                raise CompileError('Injected provider failure')
            return await super().compile(config, seconds)

    with TestClient(create_app(FailingCompiler(enable_openai=False))) as client:
        for path in sorted((FIXTURES / 'fault').glob('*.json')):
            for row in json.loads(path.read_text(encoding='utf-8'))['deliveries']:
                response = client.post('/decide', json=row['event'])
                compare(response.status_code, response.json(), row)


def test_provider_fallback_http_contract_with_fake_provider():
    text = "If this account's immediately spendable balance is at least 75 Taka, decline it as an account takeover and keep checking the rest."
    expected = {'when': {'fact': 'account.balance', 'op': 'gte', 'value': 75}, 'decision': 'DECLINE',
                'reason': 'ACCOUNT_TAKEOVER', 'freeze': False, 'stop': False}
    calls = []

    def mock(request):
        assert request.url.path == '/v1/responses'
        payload = json.loads(request.content)
        calls.append(payload)
        assert json.loads(payload['input']) == [text] and payload['store'] is False
        assert payload['text']['format']['strict'] is True
        return httpx.Response(200, json={
            'id': 'test-response', 'status': 'completed', 'object': 'response', 'created_at': 0,
            'model': 'test-model', 'output': [{'id': 'test-message', 'type': 'message', 'status': 'completed',
                'role': 'assistant', 'content': [{'type': 'output_text', 'text': json.dumps({'rules': [expected]}),
                                                 'annotations': []}]}],
        })

    compiler = Compiler(enable_openai=False)
    compiler.client = httpx.AsyncClient(base_url='https://provider.test/v1/', transport=httpx.MockTransport(mock))
    with TestClient(create_app(compiler)) as client:
        for fixture_name in ('provider-fallback', 'provider-cache'):
            night = Night(fixture_name, opening=100, initial=rules(rule(text)))
            assert client.post('/decide', json=night.rows[0]['event']).status_code == 200
            result = client.post('/decide', json=night.make('TRANSFER', amount=10)).json()
            assert (result['decision'], result['balance_after'], result['facts']) == (
                'DECLINE', 100, {'account.balance': 100})
    assert len(calls) == 1


def test_seeded_ledger_against_book_and_reservation_model():
    rng = random.Random(2407)
    night = Night('seeded-ledger', opening=500, cap=3, initial=rules(HOLD_RULE))
    book = {'A-1': 500, 'A-2': 500, 'A-3': 500}
    holds = {}
    used = {}
    net_external = 0

    def available(account):
        return book[account] - sum(amount for sender, _, amount in holds.values() if account == sender)

    with TestClient(create_app(Compiler(enable_openai=False))) as client:
        assert client.post('/decide', json=night.rows[0]['event']).status_code == 200
        for index in range(1, 151):
            at = START + timedelta(minutes=2 * index)
            account = rng.choice(list(book))
            other = rng.choice([name for name in book if name != account])
            amount = rng.randint(1, 45)
            action = rng.choice(('credit', 'wire', 'bill', 'verdict'))
            if action == 'verdict' and holds:
                ref = rng.choice(list(holds))
                account, receiver, amount = holds.pop(ref)
                verdict = rng.choice(('LEGIT', 'FRAUD'))
                if verdict == 'LEGIT':
                    book[account] -= amount
                    if receiver is not None:
                        book[receiver] += amount
                    else:
                        net_external -= amount
                event = night.make('ANALYST_VERDICT', at=at, ref_seq=ref, verdict=verdict)
                assert client.post('/decide', json=event).json()['decision'] == 'ACK'
                continue
            if action == 'credit':
                event = night.make('SALARY_CREDIT', at=at, account=account, amount=amount)
                book[account] += amount
                net_external += amount
                expected = 'APPROVE'
            else:
                recipient = other if action == 'wire' else None
                event = (night.make('TRANSFER', at=at, account=account, amount=amount, rail='INTERNAL',
                                    counterparty={'account_id': other}) if recipient else
                         night.make('BILL_PAY', at=at, account=account, amount=amount))
                hour = at.date(), at.hour
                if amount > available(account):
                    expected = 'DECLINE'
                elif amount >= 7 and used.get(hour, 0) < 3:
                    expected = 'HOLD'
                    holds[event['seq']] = account, recipient, amount
                    used[hour] = used.get(hour, 0) + 1
                else:
                    expected = 'APPROVE'
                    book[account] -= amount
                    if recipient:
                        book[recipient] += amount
                    else:
                        net_external -= amount
            reply = client.post('/decide', json=event)
            assert (reply.status_code, reply.json()['decision'], reply.json()['balance_after']) == (
                200, expected, available(account))
            if index % 5 == 0:
                assert client.post('/decide', json=event).content == reply.content
            assert sum(book.values()) == 1500 + net_external and all(available(name) >= 0 for name in book)
