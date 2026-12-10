import asyncio
import os
import time
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from night_fixture import ACK, Night, rule, rules

from main import create_app
from nightbank.compiler import Compiler, validate_model_operands
from nightbank.english import condition_tree, parts
from nightbank.rules import CompileError, Condition

OBSERVE = {
    'f.out_cnt_60m': 'the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the last 60 minutes',
    'f.card_cnt_5m': 'the number of earlier card payments made with this card in the preceding 5 minutes',
    'f.card_txn_15m': 'the number of card payments on this card in the past 15 minutes',
    'f.card_30m': 'the number of previous card payments on this card in the last 30 minutes',
    'f.failed_25m': 'the number of failed login attempts by this customer in the past 25 minutes',
    'f.payers_60m': 'the number of distinct accounts that sent transfers to this payee account in the past 60 minutes, excluding this transfer',
    'f.cp_senders_30m': 'the number of distinct accounts that sent transfers to this payee account in the past 30 minutes, including this transfer',
    'counterparty.mins_since_beneficiary_add': 'the full minutes since the customer last added this transfer’s payee as a beneficiary',
}
PAYEE_NEW = 'If the amount is 5000 Taka or more and the transfer is to a payee this customer has never paid before, hold it for the analysts as an account takeover and keep checking the rest.'
PAYEE_ADDED = 'If the customer added this payee as a beneficiary 10 minutes ago or less, hold it for the analysts as mule activity and keep checking the rest.'
PAYEE_FRAUD = 'If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity and don’t check any further rules.'
T = datetime.fromisoformat('2026-12-10T23:50:00+06:00')


@pytest.fixture(scope='module')
def target():
    if url := os.environ.get('NIGHTBANK_QA_BASE_URL'):
        with httpx.Client(base_url=url, timeout=8) as client:
            yield client
    else:
        with TestClient(create_app(Compiler(enable_openai=False))) as client:
            yield client


def fresh(label, **kwargs):
    return Night(f'reported-{label}-{uuid4().hex[:10]}', **kwargs)


def send(target, event):
    result = target.post('/decide', json=event)
    assert result.status_code == 200, (event['type'], event['seq'], result.status_code, result.text)
    return result.json()


def observer(i, phrase):
    return rule(f'If {phrase} is missing or null, approve it with no fraud reason and keep checking the rest.', id=f'R-{i:02}')


@pytest.mark.parametrize(('fact', 'phrase'), list(OBSERVE.items()))
def test_alternate_wording_produces_exact_feature_key(fact, phrase):
    source = observer(1, phrase)['text']
    text, *_ = parts(source)
    assert condition_tree(text) == {'fact': fact, 'op': 'is_missing', 'value': None}


def test_batched_eight_irregular_facts_have_distinct_boundary_values(target):
    entries = [observer(i, phrase) for i, phrase in enumerate(OBSERVE.values(), start=1)]
    entries.append(rule('invalid disabled prose', id='R-DISABLED', enabled=False))
    night = fresh('keywords', opening=200_000, initial=rules(*entries))
    started = time.monotonic()
    assert send(target, night.rows[0]['event']) == ACK
    print(f'Eight enabled rules and one disabled rule: SESSION_START {time.monotonic() - started:.3f}s')
    history = [
        ('TRANSFER', 3601, 'A-1', {}), ('TRANSFER', 3600, 'A-1', {}),
        ('TRANSFER', 1860, 'A-2', {'counterparty': {'account_id': 'X-2'}}),
        ('CARD_TXN', 1800, 'A-1', {}),
        ('TRANSFER', 1740, 'A-2', {'counterparty': {'account_id': 'X-2'}}),
        ('TRANSFER', 1620, 'A-3', {'counterparty': {'account_id': 'X-2'}}),
        ('LOGIN', 1501, 'A-1', {'success': False}), ('LOGIN', 1500, 'A-1', {'success': False}),
        ('CARD_TXN', 900, 'A-1', {}), ('CARD_TXN', 300, 'A-1', {}),
        ('BENEFICIARY_ADD', 61, 'A-1', {'beneficiary': {'account_id': 'X-2'}}),
    ]
    for kind, delta, account, opts in history:
        send(target, night.make(kind, at=T - timedelta(seconds=delta), account=account, **opts))
    result = send(target, night.make('TRANSFER', at=T, counterparty={'account_id': 'X-2'}))
    assert result['facts'] == {'f.out_cnt_60m': 4, 'f.card_cnt_5m': None, 'f.card_txn_15m': None,
                               'f.card_30m': None, 'f.failed_25m': 1, 'f.payers_60m': 2,
                               'f.cp_senders_30m': 3, 'counterparty.mins_since_beneficiary_add': 1}
    # The one-second boundary shift removes the oldest card from each window.
    result = send(target, night.make('CARD_TXN', at=T + timedelta(seconds=1)))
    assert result['facts'] == {'f.out_cnt_60m': 4, 'f.card_cnt_5m': 0, 'f.card_txn_15m': 1,
                               'f.card_30m': 2, 'f.failed_25m': 0, 'f.payers_60m': None,
                               'f.cp_senders_30m': None, 'counterparty.mins_since_beneficiary_add': None}


def test_deployed_phrase_new_payee_with_exact_amount_boundary(target):
    night = fresh('new-payee', opening=20_000, initial=rules(rule(PAYEE_NEW)))
    assert send(target, night.rows[0]['event']) == ACK
    below = send(target, night.make('TRANSFER', amount=4999))
    assert (below['decision'], below['facts']) == ('APPROVE', {'counterparty.is_new': True})
    matched = send(target, night.make('TRANSFER', amount=5000))
    assert (matched['decision'], matched['facts'], matched['balance_after']) == ('HOLD', {'counterparty.is_new': True}, 10001)


def test_deployed_phrase_recent_beneficiary_uses_latest_add_and_inclusive_boundary(target):
    night = fresh('beneficiary', opening=100, initial=rules(rule(PAYEE_ADDED)))
    assert send(target, night.rows[0]['event']) == ACK
    result = send(target, night.make('TRANSFER'))
    assert (result['decision'], result['facts']) == ('APPROVE', {'counterparty.mins_since_beneficiary_add': None})
    send(target, night.make('BENEFICIARY_ADD', at=T - timedelta(minutes=14)))
    send(target, night.make('BENEFICIARY_ADD', at=T - timedelta(minutes=10)))
    result = send(target, night.make('TRANSFER', at=T))
    assert (result['decision'], result['facts']) == ('HOLD', {'counterparty.mins_since_beneficiary_add': 10})
    result = send(target, night.make('TRANSFER', at=T + timedelta(minutes=1)))
    assert (result['decision'], result['facts']) == ('APPROVE', {'counterparty.mins_since_beneficiary_add': 11})


@pytest.mark.parametrize('prior_decision', ('APPROVE', 'DECLINE'))
def test_fraud_verdict_marks_payee_for_reported_phrasing(target, prior_decision):
    # An additional unconditional decline applies only to the initial control payment.
    starter = rule('If the amount is equal to 20 Taka, decline it as card testing and keep checking the rest.', id='control')
    night = fresh('fraud', opening=100, initial=rules(rule(PAYEE_FRAUD), *([starter] if prior_decision == 'DECLINE' else [])))
    assert send(target, night.rows[0]['event']) == ACK
    payment = night.make('TRANSFER', amount=20)
    previous = send(target, payment)
    assert (previous['decision'], previous['facts']) == (prior_decision, {'counterparty.confirmed_fraud': False})
    assert send(target, night.make('ANALYST_VERDICT', ref_seq=payment['seq'], verdict='FRAUD')) == ACK
    answer = send(target, night.make('TRANSFER', amount=10))
    assert (answer['decision'], answer['facts']) == ('DECLINE', {'counterparty.confirmed_fraud': True})
    assert answer['balance_after'] == (80 if prior_decision == 'APPROVE' else 100)


def test_valid_seven_rule_batch_uses_two_shared_parallel_calls_and_skips_disabled():
    class RecordingCompiler(Compiler):
        def __init__(self):
            super().__init__(enable_openai=False)
            self.calls = []
            self.active = 0
            self.peak = 0

        async def with_provider(self, texts, seconds):
            self.calls.append((texts, seconds))
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0)
            self.active -= 1
            return [('APPROVE', 'NONE', False, False, Condition('is_missing', 'account.balance')) for _ in texts]

    async def run():
        compiler = RecordingCompiler()
        entries = [rule(f'If this customer’s immediately spendable funds are {n} Taka or more, approve it with no fraud reason and keep checking the rest.', id=f'R-{n}') for n in range(1, 8)]
        config = rules(*entries, rule('disabled invalid text', id='R-off', enabled=False))
        first, second = await asyncio.gather(compiler.compile(config, 6.7), compiler.compile(config, 6.7))
        assert first == second and len(first.rules) == 7 and first.references == {'account.balance'}
        ordered = sorted(entry['text'] for entry in entries)
        assert compiler.calls == [(ordered[:4], 6.7), (ordered[4:], 6.7)]
        assert compiler.peak == 2

    asyncio.run(run())


def test_failing_sub_batch_cancels_other_work_and_does_not_cache_partial_results():
    class BrokenCompiler(Compiler):
        def __init__(self):
            super().__init__(enable_openai=False)
            self.started = asyncio.Event()
            self.cancelled = asyncio.Event()

        async def with_provider(self, texts, seconds):
            if 'at least 1 Taka' in texts[0]:
                await self.started.wait()
                raise CompileError('Injected broken sub-batch')
            self.started.set()
            try:
                await asyncio.Future()
            finally:
                self.cancelled.set()

    async def run():
        compiler = BrokenCompiler()
        config = rules(*(rule(f'If spendable money is at least {i} Taka, approve it with no fraud reason and keep checking the rest.',
                              id=f'R-{i}') for i in range(1, 8)))
        with pytest.raises(CompileError, match='broken sub-batch'):
            await asyncio.wait_for(compiler.compile(config, 3), 1)
        assert compiler.cancelled.is_set() and compiler.cache == {}

    asyncio.run(run())


def test_gibberish_cannot_replace_active_rules_even_if_provider_guesses():
    class GuessingCompiler(Compiler):
        def __init__(self):
            super().__init__(enable_openai=False)
            self.called = False

        async def with_provider(self, texts, seconds):
            self.called = True
            return [('APPROVE', 'NONE', False, False, Condition('any')) for _ in texts]

    compiler = GuessingCompiler()
    decline = rule('If the amount is more than 0 Taka, decline it as mule activity and keep checking the rest.')
    night = fresh('gibberish', opening=100, initial=rules(decline))
    with TestClient(create_app(compiler)) as client:
        assert send(client, night.rows[0]['event']) == ACK
        update = night.make('RULES_UPDATE', rules=rules(rule('blib zorb 57 flarg')))
        reply = client.post('/decide', json=update)
        assert (reply.status_code, reply.json()) == (422, {'error': 'COMPILATION_FAILED'})
        assert not compiler.called
        assert client.post('/decide', json=update).content == reply.content
        outcome = send(client, night.make('TRANSFER'))
        assert (outcome['decision'], outcome['balance_after']) == ('DECLINE', 100)


def test_provider_cannot_replace_unmapped_condition_with_an_unannounced_empty_group():
    with pytest.raises(CompileError):
        validate_model_operands({'any': []}, PAYEE_ADDED)


@pytest.mark.parametrize(('expression', 'fact', 'value'), [
    ('the payment memo’s complete text is equal to " Cash, টাকা "', 'event.memo', ' Cash, টাকা '),
    ('the card was used at point of sale', 'event.entry_mode', 'POS'),
    ('this card was used online', 'event.entry_mode', 'ONLINE'),
])
def test_current_memo_and_card_entry_are_not_historical_memo_or_reset_method(expression, fact, value):
    assert condition_tree(expression) == {'fact': fact, 'op': 'eq', 'value': value}


@pytest.mark.parametrize(('minutes', 'fact'), [
    (20, 'f.failed_logins_20m'), (25, 'f.failed_25m'), (30, 'f.failed_logins_30m'),
    (45, 'f.failed_logins_45m'), (60, 'f.failed_logins_60m'), (17, '__unknown_fact__'),
])
def test_failed_login_count_predicate_uses_published_window_key(minutes, fact):
    for wording in (
        f'the customer has failed to log in 2 or more times in the {minutes} minutes before this event',
        f'this customer has failed to log in at least 2 times in the last {minutes} minutes',
    ):
        assert condition_tree(wording) == {'fact': fact, 'op': 'gte', 'value': 2}


def test_failed_25m_predicate_locally_matches_exact_boundary(target):
    source = ('If the customer has failed to log in 2 or more times in the 25 minutes before this event, '
              'hold it for the analysts as an account takeover and keep checking the rest.')
    night = fresh('failed-25m-predicate', opening=100, initial=rules(rule(source)))
    assert send(target, night.rows[0]['event']) == ACK
    for before, succeeded, account in ((1501, False, 'A-1'), (1500, False, 'A-1'), (120, True, 'A-1'),
                                        (80, False, 'A-2'), (60, False, 'A-1')):
        assert send(target, night.make('LOGIN', at=T - timedelta(seconds=before), account=account,
                                       success=succeeded)) == ACK
    matched = send(target, night.make('TRANSFER', at=T, amount=30))
    assert (matched['decision'], matched['facts'], matched['balance_after']) == ('HOLD', {'f.failed_25m': 2}, 70)
    missed = send(target, night.make('TRANSFER', at=T + timedelta(seconds=1), amount=10))
    assert (missed['decision'], missed['facts'], missed['balance_after']) == ('APPROVE', {'f.failed_25m': 1}, 60)


def test_zero_hold_capacity_downshifts_to_approve(target):
    holding = rule('If the amount is at least 1 Taka, hold it for the analysts as mule activity and keep checking the rest.')
    night = fresh('zero-capacity', opening=100, cap=0, initial=rules(holding))
    assert send(target, night.rows[0]['event']) == ACK
    answer = send(target, night.make('TRANSFER', amount=50, rail='INTERNAL', counterparty={'account_id': 'A-2'}))
    assert (answer['decision'], answer['reason_codes'], answer['matched_rules'], answer['balance_after']) == (
        'APPROVE', ['HOLD_CAPACITY_EXCEEDED'], ['R-01'], 50)
    receiver = send(target, night.make('BILL_PAY', account='A-2', amount=110))
    assert (receiver['decision'], receiver['balance_after']) == ('APPROVE', 40)


def test_customer_profile_and_seq_time_strictness_do_not_consume_seq(target):
    night = fresh('consistent-profile', opening=100)
    start = night.rows[0]['event']
    send(target, start)
    login = night.make('LOGIN')
    reply = target.post('/decide', json=login | {'ts': start['ts'], 'received_at': start['received_at']})
    assert (reply.status_code, reply.json()) == (400, {'error': 'INVALID_FIELD'})
    assert send(target, login) == ACK
    payment = night.make('TRANSFER')
    modified = payment | {'customer': payment['customer'] | {'avg_monthly_out': 7000}}
    reply = target.post('/decide', json=modified)
    assert (reply.status_code, reply.json()) == (400, {'error': 'INVALID_FIELD'})
    assert send(target, payment)['balance_after'] == 90


def test_mixed_none_reason_is_an_explicitly_undocumented_local_policy(target):
    outcomes = (
        ('M-APP', 'approve it with no fraud reason'), ('M-HLD1', 'hold it for the analysts as mule activity'),
        ('M-DEC', 'decline it as mule activity'), ('M-HLD2', 'hold it for the analysts as card testing'),
    )
    entries = [rule(f'If the amount is more than 0 Taka, {outcome} and keep checking the rest.', id=id_, priority=index)
               for index, (id_, outcome) in enumerate(outcomes)]
    night = fresh('none-mix', opening=100, initial=rules(*entries))
    send(target, night.rows[0]['event'])
    answer = send(target, night.make('TRANSFER'))
    assert answer['matched_rules'] == [id_ for id_, _ in outcomes]
    assert answer['decision'] == 'DECLINE'
    # The handout does not settle filtering NONE from multiple matched reasons.
    assert answer['reason_codes'] == ['NONE', 'MULE_ACTIVITY', 'CARD_TESTING']
