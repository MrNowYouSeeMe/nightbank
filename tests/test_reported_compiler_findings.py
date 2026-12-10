import asyncio
import json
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
NEW_PAYEE_HOLD = ("If all of these: whether the payee is new is equal to true; "
          "the number of calendar days in Dhaka since this customer first paid this payee is missing or null; "
          "the sum of amounts of earlier transfers of the same account to payees whose first-paid date is "
          "missing or null in the 90 minutes before this event is equal to 1000; "
          "the largest amount of earlier transfers of the same account in the 60 minutes before this event "
          "is equal to 2000, then hold it as mule activity, and don't check any further rules.")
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


@pytest.mark.parametrize('rail', ('NPSB', 'BEFTN', 'RTGS', 'INTERNAL'))
@pytest.mark.parametrize('subject', ('the transfer is', 'this transfer was', 'it was', ''))
def test_sent_by_rail_compiles_to_published_enum(rail, subject):
    source = f"If {subject + ' ' if subject else ''}sent by {rail}, then hold it as mule activity, and don't check any further rules."
    text, *outcome = parts(source)
    assert condition_tree(text) == {'fact': 'event.rail', 'op': 'eq', 'value': rail}
    assert outcome == ['HOLD', 'MULE_ACTIVITY', False, True]


@pytest.mark.parametrize('verdict', ('LEGIT', 'FRAUD'))
def test_internal_rail_hold_settlement(target, verdict):
    source = "If the transfer is sent by INTERNAL, then hold it as mule activity, and don't check any further rules."
    night = fresh('internal-rail-settlement', balances={'A-1': 1000, 'A-2': 80_000},
                  initial=rules(rule(source, id='R-EDGE')))
    assert send(target, night.rows[0]['event']) == ACK
    transfer = night.make('TRANSFER', amount=1000, rail='INTERNAL', counterparty={'account_id': 'A-2'})
    held = send(target, transfer)
    assert (held['decision'], held['reason_codes'], held['matched_rules'], held['actions'], held['balance_after']) == (
        'HOLD', ['MULE_ACTIVITY'], ['R-EDGE'], [], 0)
    before = send(target, night.make('TRANSFER', account='A-2', amount=81_000))
    assert (before['decision'], before['balance_after']) == ('DECLINE', 80_000)
    assert send(target, night.make('ANALYST_VERDICT', ref_seq=transfer['seq'], verdict=verdict)) == ACK
    receiver = send(target, night.make('TRANSFER', account='A-2', amount=81_000))
    sender = send(target, night.make('TRANSFER', amount=1000))
    if verdict == 'LEGIT':
        assert (receiver['decision'], receiver['balance_after']) == ('APPROVE', 0)
        assert (sender['decision'], sender['balance_after']) == ('DECLINE', 0)
    else:
        assert (receiver['decision'], receiver['balance_after']) == ('DECLINE', 80_000)
        assert (sender['decision'], sender['balance_after']) == ('APPROVE', 0)


def test_new_payee_rule_has_exact_compiled_conditions():
    text, *outcome = parts(NEW_PAYEE_HOLD)
    assert condition_tree(text) == {'all': [
        {'fact': 'counterparty.is_new', 'op': 'eq', 'value': True},
        {'fact': 'counterparty.first_seen_days', 'op': 'is_missing', 'value': None},
        {'fact': 'f.out_new_sum_90m', 'op': 'eq', 'value': 1000},
        {'fact': 'f.tr_max_60m', 'op': 'eq', 'value': 2000},
    ]}
    assert outcome == ['HOLD', 'MULE_ACTIVITY', False, True]


@pytest.mark.parametrize('boundary_probes', (False, True))
def test_new_payee_sum_in_same_version_rules_update(target, boundary_probes):
    original = rule('If the amount is more than 0 Taka, approve it with no fraud reason and keep checking the rest.',
                    id='R-ORIGINAL')
    night = fresh('same-version-new-payee', opening=20_000, initial=rules(original, version='V1'))
    assert send(target, night.rows[0]['event']) == ACK
    now = T + timedelta(minutes=20)
    if boundary_probes:
        send(target, night.make('TRANSFER', at=now - timedelta(seconds=5401), amount=250))
    earlier = now - timedelta(minutes=90 if boundary_probes else 45)
    prior = send(target, night.make('TRANSFER', at=earlier, amount=1000))
    assert (prior['decision'], prior['matched_rules']) == ('APPROVE', ['R-ORIGINAL'])
    send(target, night.make('TRANSFER', at=now - timedelta(minutes=30), amount=2000,
                            counterparty={'first_seen': '2026-12-10'}))
    if boundary_probes:
        send(target, night.make('TRANSFER', at=now - timedelta(minutes=25), amount=3000, account='A-2'))
        send(target, night.make('MFS_CASHOUT', at=now - timedelta(minutes=20), amount=2500))
    update = night.make('RULES_UPDATE', at=now - timedelta(seconds=1),
                        rules=rules(rule(NEW_PAYEE_HOLD, id='R-UPDATE', priority=20), version='V1'))
    assert send(target, update) == ACK
    result = send(target, night.make('TRANSFER', at=now, amount=1000))
    assert (result['decision'], result['matched_rules'], result['balance_after']) == (
        'HOLD', ['R-UPDATE'], 13_250 if boundary_probes else 16_000)
    assert result['facts'] == {'counterparty.is_new': True, 'counterparty.first_seen_days': None,
                               'f.out_new_sum_90m': 1000, 'f.tr_max_60m': 2000}
    assert send(target, night.make('SESSION_END')) == ACK


@pytest.mark.parametrize('prefix', ('three things', 'three things come together', 'all of these'))
def test_spoken_group_keeps_history_qualifier_together(prefix):
    source = (f'{prefix}: the largest card payment amount on the same card in the 120 minutes before this event, '
              'including this event if it qualifies is at least 20 Taka, '
              'the card payment entry mode is ONLINE, and the amount is at least 10 Taka')
    assert condition_tree(source) == {'all': [
        {'fact': 'f.card_max_120m', 'op': 'gte', 'value': 20},
        {'fact': 'event.entry_mode', 'op': 'eq', 'value': 'ONLINE'},
        {'fact': 'event.amount', 'op': 'gte', 'value': 10},
    ]}


@pytest.mark.parametrize('phrase', (
    ('the sum of amounts of earlier transfers of the same account to payees whose first-paid date is missing '
     'or null in the 89 minutes before this event'),
    'the largest amount of earlier transfers of the same account in the 59 minutes before this event',
))
def test_transfer_history_paraphrase_does_not_alias_unpublished_window(phrase):
    assert condition_tree(f'{phrase} is missing or null') == {
        'fact': '__unknown_fact__', 'op': 'is_missing', 'value': None,
    }


@pytest.mark.parametrize('condition', (
    "the customer's age band is 60 or more",
    'the customer is aged 60 or more',
    'aged 60 or more',
))
def test_spoken_age_band_matches_only_60_plus(target, condition):
    text = f'If {condition}, hold it as mule activity and keep checking the rest.'
    assert condition_tree(condition) == {'fact': 'event.customer.age_band', 'op': 'eq', 'value': '60+'}
    night = fresh('spoken-age-band', opening=100, initial=rules(rule(text)))
    assert send(target, night.rows[0]['event']) == ACK
    older = send(target, night.make('TRANSFER', customer={'age_band': '60+'}))
    younger = send(target, night.make('TRANSFER', account='A-2', customer={'age_band': '46-59'}))
    assert (older['decision'], older['matched_rules']) == ('HOLD', ['R-01'])
    assert (younger['decision'], younger['matched_rules']) == ('APPROVE', [])


@pytest.mark.parametrize(('fact', 'description', 'bound'), [
    ('f.dev_big_60m', (
        'the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 Taka '
        'in the 60 minutes before this event'
    ), 10000),
    ('f.small_card_10m', (
        'the number of earlier card payments of the same card whose amount is 100 Taka or less '
        'in the 10 minutes before this event'
    ), 100),
    ('f.small_card_10m', (
        'the number of earlier card payments of the same card whose amount is no more than 100 Taka '
        'in the 10 minutes before this event'
    ), 100),
])
def test_provider_distinguishes_count_boundary_from_history_amount_filter(fact, description, bound):
    fallback_description = description.replace('the number of', 'the count of', 1)

    def source(comparison):
        return f'If {fallback_description} {comparison}, hold it as mule activity and keep checking the rest.'

    for comparison, op, value in (
        ('equals 2', 'eq', 2),
        ('does not equal 2', 'neq', 2),
        ('is one of these: 2, 3', 'in', [2, 3]),
        ('is at least 2', 'gte', 2),
        ('is 2 or less', 'lte', 2),
    ):
        validate_model_operands({'fact': fact, 'op': op, 'value': value}, source(comparison))
    with pytest.raises(CompileError, match='changed an explicit numeric boundary'):
        validate_model_operands({'fact': fact, 'op': 'gt', 'value': 2}, source('is at least 2'))
    with pytest.raises(CompileError, match='invented a numeric value'):
        validate_model_operands({'fact': fact, 'op': 'eq', 'value': bound}, source('equals 2'))


def test_rules_update_keeps_historical_payee_sum_inside_negation(target):
    age = 'the full minutes since this customer last added this payee as a beneficiary'
    sum_canonical = ('the sum of amounts of earlier transfers from the same account to payees the customer had '
                     'never paid before, in the 90 minutes before this event')
    sum_paraphrase = ('the sum of earlier transfer amounts from this account in the last 90 minutes to payees '
                      'the customer has never paid before')
    positive = (f'If both {age} is equal to 5 and {sum_canonical} is equal to 733, '
                'hold it as mule activity and keep checking the rest.')
    negative = (f'If both {age} is equal to 5 and it is not the case that {sum_paraphrase} equals 764, '
                'hold it as mule activity and keep checking the rest.')
    night = fresh('negated-payee-history', opening=10_000, initial=rules(version='V1'))
    assert send(target, night.rows[0]['event']) == ACK
    send(target, night.make('BENEFICIARY_ADD', at=T - timedelta(seconds=330)))
    send(target, night.make('TRANSFER', at=T - timedelta(seconds=300), amount=733))
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(positive), version='V1'))) == ACK
    held = night.make('TRANSFER', at=T - timedelta(seconds=20), amount=31)
    result = send(target, held)
    assert (result['decision'], result['facts']) == (
        'HOLD', {'counterparty.mins_since_beneficiary_add': 5, 'f.out_new_sum_90m': 733})
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(negative), version='V1'))) == ACK
    result = send(target, night.make('TRANSFER', at=T, amount=37))
    assert (result['decision'], result['matched_rules'], result['facts']) == (
        'APPROVE', [], {'counterparty.mins_since_beneficiary_add': 5, 'f.out_new_sum_90m': 764})
    assert send(target, night.make('ANALYST_VERDICT', ref_seq=held['seq'], verdict='FRAUD')) == ACK
    result = send(target, night.make('BILL_PAY', amount=19))
    assert (result['decision'], result['balance_after'], result['facts']) == (
        'APPROVE', 9211, {'counterparty.mins_since_beneficiary_add': None, 'f.out_new_sum_90m': 801})


def test_rules_update_compiles_negated_inclusive_sender_count(target):
    cash_max = 'the largest earlier MFS cash-out amount from the same account in the 45 minutes before this event'
    senders = ('the number of distinct sending accounts for transfers to this payee account in the 30 minutes '
               'before this event, including this event if it qualifies')
    positive = (f'If both {cash_max} is equal to 509 and {senders} is equal to 2, '
                'hold it as mule activity and keep checking the rest.')
    negative = ('If both the largest amount of earlier MFS cash-outs of this account in the past 45 minutes '
                'equals 509 and it is not the case that the number of distinct accounts that sent transfers '
                'to this payee account in the past 30 minutes, including this transfer equals 2, '
                'hold it as mule activity and keep checking the rest.')
    night = fresh('negated-sender-count', opening=10_000)
    assert send(target, night.rows[0]['event']) == ACK
    send(target, night.make('MFS_CASHOUT', amount=509))
    send(target, night.make('TRANSFER', account='A-2', amount=20))
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(positive, id='R-POS')))) == ACK
    result = send(target, night.make('TRANSFER'))
    assert (result['decision'], result['matched_rules'], result['facts']) == (
        'HOLD', ['R-POS'], {'f.cash_max_45m': 509, 'f.cp_senders_30m': 2})
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(negative, id='R-NEG')))) == ACK
    same_payee = send(target, night.make('TRANSFER'))
    assert (same_payee['decision'], same_payee['matched_rules'], same_payee['facts']) == (
        'APPROVE', [], {'f.cash_max_45m': 509, 'f.cp_senders_30m': 2})
    send(target, night.make('LOGIN'))
    new_payee = send(target, night.make('TRANSFER', counterparty={'account_id': 'X-2'}))
    assert (new_payee['decision'], new_payee['matched_rules'], new_payee['facts']) == (
        'HOLD', ['R-NEG'], {'f.cash_max_45m': 509, 'f.cp_senders_30m': 1})


@pytest.mark.parametrize('other_fact', ('amount', 'payee'))
def test_reported_bare_new_payee_phrase_preserves_xor_truth_table(target, other_fact):
    new = 'whether this is a transfer to a payee the customer has never paid before'
    other = 'the amount equals 77' if other_fact == 'amount' else 'the payee\'s account identifier is equal to "X-999"'
    both = f"If both {new} and {other}, decline it as mule activity and don't check any further rules."
    xor = (f'If either both {new} and it is not the case that {other} or '
           f'both it is not the case that {new} and {other}, hold it as mule activity and keep checking the rest.')
    night = fresh('new-payee-xor', opening=800_000, initial=rules(
        rule(both, id='R-BOTH', priority=10), rule(xor, id='R-XOR', priority=20)))
    assert send(target, night.rows[0]['event']) == ACK
    balance = 800_000
    for is_new, is_other, expected, matches in (
        (False, False, 'APPROVE', []),
        (True, False, 'HOLD', ['R-XOR']),
        (False, True, 'HOLD', ['R-XOR']),
        (True, True, 'DECLINE', ['R-BOTH']),
    ):
        amount = 77 if other_fact == 'amount' and is_other else 76
        payee = 'X-999' if other_fact == 'payee' and is_other else 'X-771'
        result = send(target, night.make('TRANSFER', amount=amount, counterparty={
            'account_id': payee, 'first_seen': None if is_new else '2026-12-09',
        }))
        if expected != 'DECLINE':
            balance -= amount
        assert (result['decision'], result['matched_rules'], result['facts'], result['balance_after']) == (
            expected, matches, {'counterparty.is_new': is_new}, balance)


@pytest.mark.parametrize(('fact', 'condition', 'kind', 'amounts', 'count'), [
    ('f.dev_big_60m', (
        'the number of earlier transfers or MFS cash-outs of the same device whose amount is at least '
        '10000 Taka in the 60 minutes before this event equals 1'
    ), 'TRANSFER', (10_000, 9999), 1),
    ('f.small_card_10m', (
        'the number of earlier card payments of the same card whose amount is 100 Taka or less '
        'in the 10 minutes before this event equals 2'
    ), 'CARD_TXN', (100, 99, 101), 2),
])
def test_reported_filtered_count_rules_compile_without_provider(target, fact, condition, kind, amounts, count):
    text = f'If {condition}, hold it as mule activity and keep checking the rest.'
    night = fresh('filtered-count-wording', opening=40_000)
    assert send(target, night.rows[0]['event']) == ACK
    for amount in amounts:
        send(target, night.make(kind, amount=amount))
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(text)))) == ACK
    result = send(target, night.make(kind, amount=amounts[0]))
    assert (result['decision'], result['matched_rules'], result['facts']) == ('HOLD', ['R-01'], {fact: count})


def test_provider_cannot_drop_negated_history_or_change_boolean_type():
    source = ('If all of these: whether this is a transfer to a payee the customer has never paid before; '
              'it is not the case that the sum of earlier transfer amounts from this account in the last '
              '90 minutes to payees the customer has never paid before equals 1, '
              'hold it as mule activity and keep checking the rest.')
    parsed = condition_tree(parts(source)[0])
    expected = {'all': [
        {'fact': 'counterparty.is_new', 'op': 'eq', 'value': True},
        {'not': {'fact': 'f.out_new_sum_90m', 'op': 'eq', 'value': 1}},
    ]}
    assert parsed == expected
    validate_model_operands(expected, source)
    with pytest.raises(CompileError, match='independently recognized condition'):
        validate_model_operands({'all': expected['all'][:1]}, source)
    with pytest.raises(CompileError, match='independently recognized condition'):
        validate_model_operands({'all': [
            {'fact': 'counterparty.is_new', 'op': 'eq', 'value': 1}, expected['all'][1],
        ]}, source)


@pytest.mark.parametrize(('support_kind', 'support_fields', 'subject', 'value', 'key'), [
    ('BENEFICIARY_ADD', {}, 'the full minutes since this customer last added this payee as a beneficiary',
     5, 'counterparty.mins_since_beneficiary_add'),
    ('SIM_SWAP', {}, "the full minutes since this customer's latest sim swap", 5, 'f.mins_since_sim_swap'),
    ('LOGIN', {'success': True}, "the full minutes since this customer's latest successful login",
     5, 'f.mins_since_login'),
    ('PASSWORD_RESET', {'method': 'CALL_CENTER'}, "the method of this customer's latest password reset",
     'CALL_CENTER', 'f.last_reset_method'),
    ('MFS_CASHOUT', {'amount': 509}, 'the largest amount of earlier MFS cash-outs from this account in the past 45 minutes',
     509, 'f.cash_max_45m'),
    ('BILL_PAY', {'amount': 51}, 'the number of previous bill payments of this account during the last 20 minutes',
     1, 'f.bills_20m'),
])
def test_history_sum_paraphrases_preserve_both_ruleset_updates(target, support_kind, support_fields, subject, value, key):
    old_wording = ('the total amount of earlier transfers from this account in the past 90 minutes to payees '
                   'whose first payment date was missing or null')
    new_wording = ('the sum of earlier transfer amounts from the same account to new payees in the preceding '
                   '90 minutes')
    expected_support = json.dumps(value)
    base_condition = f'{subject} equals {expected_support}'
    positive = (f'If both ({base_condition}) and ({old_wording} equals 733), '
                'hold it as mule activity and keep checking the rest.')
    negative = (f'If both ({base_condition}) and it is not the case that ({new_wording} equals 764), '
                'hold it as mule activity and keep checking the rest.')
    night = fresh('paired-history-paraphrases', opening=800_000, initial=rules(version='V1'))
    assert send(target, night.rows[0]['event']) == ACK
    send(target, night.make(support_kind, at=T - timedelta(seconds=330), **support_fields))
    send(target, night.make('TRANSFER', at=T - timedelta(seconds=300), amount=733))
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(positive, id='R-POS'), version='V1'))) == ACK
    held = night.make('TRANSFER', at=T - timedelta(seconds=20), amount=31)
    result = send(target, held)
    assert (result['decision'], result['matched_rules'], result['facts']) == (
        'HOLD', ['R-POS'], {key: value, 'f.out_new_sum_90m': 733})
    assert send(target, night.make('RULES_UPDATE', rules=rules(rule(negative, id='R-NEG'), version='V1'))) == ACK
    result = send(target, night.make('TRANSFER', at=T, amount=37))
    assert (result['decision'], result['matched_rules'], result['facts']) == (
        'APPROVE', [], {key: value, 'f.out_new_sum_90m': 764})
    assert send(target, night.make('ANALYST_VERDICT', ref_seq=held['seq'], verdict='FRAUD')) == ACK
    result = send(target, night.make('BILL_PAY', at=T + timedelta(minutes=2), amount=19))
    later_value = None if support_kind == 'BENEFICIARY_ADD' else 7 if key.startswith('f.mins_since_') else value
    later_decision, later_matches = ('HOLD', ['R-NEG']) if later_value == value else ('APPROVE', [])
    assert (result['decision'], result['matched_rules'], result['facts'], result['balance_after']) == (
        later_decision, later_matches, {key: later_value, 'f.out_new_sum_90m': 801},
        799_211 - support_fields.get('amount', 0))


@pytest.mark.parametrize(('other', 'false_fields', 'true_fields'), [
    ('the amount equals 77', {'amount': 76}, {'amount': 77}),
    ('the receiving account identifier equals "X-999"', {'account_id': 'X-771'}, {'account_id': 'X-999'}),
    ('the memo contains any of these, ignoring case: "Cash", "টাকা"',
     {'memo': 'regular'}, {'memo': 'return CASH'}),
])
def test_compound_priority_with_parenthesized_booleans(target, other, false_fields, true_fields):
    new = 'whether this is a transfer to a payee this customer has not paid before'
    both = (f"If both ({new}) and ({other}), decline it as an account takeover "
            "and don't check any further rules.")
    xor = (f'If either (all of these: {new}, and it is not the case that ({other})) or '
           f'(all of these: it is not the case that ({new}), and {other}), '
           'hold it as card testing and keep checking the rest.')
    night = fresh('compound-paraphrases', opening=800_000, initial=rules(
        rule(both, id='R-BOTH', priority=10), rule(xor, id='R-XOR', priority=20)))
    assert send(target, night.rows[0]['event']) == ACK
    balance = 800_000
    for is_new, is_other, expected, reasons, matches in (
        (False, False, 'APPROVE', ['NONE'], []),
        (True, False, 'HOLD', ['CARD_TESTING'], ['R-XOR']),
        (False, True, 'HOLD', ['CARD_TESTING'], ['R-XOR']),
        (True, True, 'DECLINE', ['ACCOUNT_TAKEOVER'], ['R-BOTH']),
    ):
        fields = dict(true_fields if is_other else false_fields)
        payee = fields.pop('account_id', 'X-771')
        event = night.make('TRANSFER', **fields, counterparty={
            'account_id': payee, 'first_seen': None if is_new else '2026-12-09',
        })
        if expected != 'DECLINE':
            balance -= event['amount']
        result = send(target, event)
        assert (result['decision'], result['reason_codes'], result['matched_rules'], result['facts'],
                result['balance_after']) == (expected, reasons, matches, {'counterparty.is_new': is_new}, balance)


@pytest.mark.parametrize(('left', 'right'), [
    ('rail', 'bank'), ('bank', 'name'), ('bank', 'amount'), ('bank', 'beneficiary'),
    ('name', 'beneficiary'), ('new', 'beneficiary'), ('account', 'beneficiary'),
])
def test_reported_payee_field_pairs_preserve_exact_strings(target, left, right):
    predicates = {
        'rail': 'the transfer is sent by RTGS',
        'bank': 'the payee bank equals "City Bank"',
        'name': 'the name of this payee is equal to "  RÁKIB  "',
        'amount': 'the amount equals 77',
        'beneficiary': ('the number of full minutes since this customer most recently added this payee '
                        'as a beneficiary is missing or null'),
        'new': 'whether this is a transfer to a payee this customer has never paid before',
        'account': 'the payee account identifier equals "X-999"',
    }
    a, b = predicates[left], predicates[right]
    both = (f"If both ({a}) and ({b}), decline it as an account takeover "
            "and don't check any further rules.")
    xor = (f'If either both ({a}) and it is not the case that ({b}) or '
           f'both it is not the case that ({a}) and ({b}), hold it as card testing and keep checking the rest.')
    night = fresh('payee-field-pair', opening=800_000, initial=rules(
        rule(both, id='R-BOTH', priority=10), rule(xor, id='R-XOR', priority=20)))
    assert send(target, night.rows[0]['event']) == ACK
    if right == 'beneficiary':
        assert send(target, night.make('BENEFICIARY_ADD', beneficiary={'account_id': 'X-OLD'})) == ACK
        assert send(target, night.make('BENEFICIARY_ADD', account='A-2', beneficiary={'account_id': 'X-FRESH'})) == ACK

    balance = 800_000
    for a_matches, b_matches, decision, reason, matched in (
        (False, True, 'HOLD', 'CARD_TESTING', ['R-XOR']),
        (True, True, 'DECLINE', 'ACCOUNT_TAKEOVER', ['R-BOTH']),
        (False, False, 'APPROVE', 'NONE', []),
        (True, False, 'HOLD', 'CARD_TESTING', ['R-XOR']),
    ):
        matched_values = {left: a_matches, right: b_matches}
        if matched_values.get('account'):
            payee = 'X-999'
            if right == 'beneficiary' and not b_matches:
                assert send(target, night.make('BENEFICIARY_ADD', beneficiary={'account_id': payee})) == ACK
        else:
            payee = 'X-FRESH' if matched_values.get('beneficiary') else 'X-OLD'
        misspelled_name = '  RA\u0301KIB  ' if right == 'name' else 'RÁKIB'
        amount = 77 if matched_values.get('amount') else 76
        result = send(target, night.make(
            'TRANSFER', amount=amount, rail='RTGS' if matched_values.get('rail') else 'NPSB',
            counterparty={'account_id': payee,
                          'bank': 'City Bank' if matched_values.get('bank') else 'city bank',
                          'name': '  RÁKIB  ' if matched_values.get('name') else misspelled_name,
                          'first_seen': None if matched_values.get('new') else '2026-12-09'},
        ))
        if decision != 'DECLINE':
            balance -= amount
        assert (result['decision'], result['reason_codes'], result['matched_rules'], result['balance_after']) == (
            decision, [reason], matched, balance)


def test_card_history_paraphrases_compile_in_one_update(target):
    night = fresh('card-history-update', opening=40_000)
    assert send(target, night.rows[0]['event']) == ACK
    now = T + timedelta(hours=1)
    for before, amount in ((7201, 10_000), (1801, 80), (1800, 60), (900, 40), (600, 30), (300, 20), (120, 10)):
        send(target, night.make('CARD_TXN', at=now - timedelta(seconds=before), amount=amount))
    send(target, night.make('CARD_TXN', at=now - timedelta(seconds=60), amount=5000, card_id='K-2'))
    predicates = [f'the number of previous card payments of the same card in the past {minutes} minutes equals {count}'
                  for minutes, count in ((5, 2), (10, 3), (15, 4), (30, 5))]
    predicates.append('the largest amount of earlier card payments of the same card in the preceding '
                      '120 minutes, including this card payment equals 1000')
    source = ('If all of these: ' + ', '.join(predicates) +
              ', then hold it as card testing and keep checking the rest.')
    assert send(target, night.make('RULES_UPDATE', at=now - timedelta(seconds=1), rules=rules(rule(source)))) == ACK
    result = send(target, night.make('CARD_TXN', at=now, amount=1000))
    assert (result['decision'], result['facts']) == ('HOLD', {
        'f.card_cnt_5m': 2, 'f.card_count_10m': 3, 'f.card_txn_15m': 4,
        'f.card_30m': 5, 'f.card_max_120m': 1000,
    })


def test_memo_substring_and_bare_home_location_compile_together(target):
    source = ('If all of these: the payment memo contains any of these, ignoring case: "Café", "টাকা", '
              "and whether the payment location is exactly the customer's home location, "
              'then hold it as mule activity and keep checking the rest.')
    night = fresh('memo-home-location', initial=rules(rule(source)))
    assert send(target, night.rows[0]['event']) == ACK
    for memo, geo, decision in (('CAFE\u0301', 'Rajshahi', 'HOLD'), ('CAFE\u0301', 'rajshahi', 'APPROVE'),
                                ('other', 'Rajshahi', 'APPROVE')):
        reply = send(target, night.make('TRANSFER', memo=memo, geo=geo))
        assert (reply['decision'], reply['facts']) == (decision, {'txn.geo_is_home': geo == 'Rajshahi'})


def test_new_payee_history_window_comma_stays_inside_predicate(target):
    source = ('If all of these: whether the payee is new is equal to true, '
              'the sum of amounts of earlier transfers from the same account to payees the customer had never '
              'paid before, in the 90 minutes before this event equals 8000, '
              'then hold it as mule activity and keep checking the rest.')
    night = fresh('new-payee-history-window-comma', opening=50_000)
    now = T + timedelta(minutes=20)
    assert send(target, night.rows[0]['event']) == ACK
    for before, amount, day in ((5401, 1100, None), (5400, 8000, None), (120, 900, '2026-12-09')):
        send(target, night.make('TRANSFER', at=now - timedelta(seconds=before), amount=amount,
                                counterparty={'first_seen': day}))
    assert send(target, night.make('RULES_UPDATE', at=now - timedelta(seconds=1), rules=rules(rule(source)))) == ACK
    reply = send(target, night.make('TRANSFER', at=now, amount=700))
    assert (reply['decision'], reply['facts']) == ('HOLD', {
        'counterparty.is_new': True, 'f.out_new_sum_90m': 8000,
    })


@pytest.mark.parametrize(('window', 'direction', 'key'), [
    (30, 'excluding', 'f.card_max_30m'), (120, 'including', 'f.card_max_120m'),
    (30, 'including', '__unknown_fact__'), (120, 'excluding', '__unknown_fact__'),
])
def test_card_max_paraphrase_keeps_window_and_current_inclusion(window, direction, key):
    text = (f'the largest amount of earlier card payments of the same card in the past {window} minutes, '
            f'{direction} this card payment is missing or null')
    assert condition_tree(text) == {'fact': key, 'op': 'is_missing', 'value': None}


@pytest.mark.parametrize('outcome_first', (
    "Hold it as card testing, and don't check any further rules. Do this if {condition}.",
    "Hold it as card testing when {condition}, and don't check any further rules.",
))
def test_outcome_first_keeps_nested_scope_and_quoted_literals(outcome_first):
    condition = ('any one of these: (all of these: (the customer memo contains any of these, ignoring case: "ঋণ"); '
                 '(it is not the case that (the payee bank is equal to "City Bank"))); '
                 '(all of these: (it is not the case that (the customer memo contains any of these, ignoring case: "ঋণ")); '
                 '(the payee name is equal to "  RÁKIB  "))')
    parsed, *outcome = parts(outcome_first.format(condition=condition))
    assert outcome == ['HOLD', 'CARD_TESTING', False, True]
    memo = {'fact': 'event.memo', 'op': 'contains_any', 'value': ['ঋণ']}
    bank = {'fact': 'event.counterparty.bank', 'op': 'eq', 'value': 'City Bank'}
    name = {'fact': 'event.counterparty.name', 'op': 'eq', 'value': '  RÁKIB  '}
    assert condition_tree(parsed) == {'any': [
        {'all': [memo, {'not': bank}]},
        {'all': [{'not': memo}, name]},
    ]}


@pytest.mark.parametrize(('phrase', 'fact', 'value'), [
    ('the hour on the Dhaka clock when the event happened', 'txn.hour', 0),
    (
        ('the number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) '
        'of this account during the last 20 minutes'),
        'f.out_count_20m', 2,
    ),
    ('the whole minutes since the most recent SIM swap of this customer', 'f.mins_since_sim_swap', 2),
    ('the method of the latest earlier password reset of this customer', 'f.last_reset_method', 'CALL_CENTER'),
    ('the number of earlier failed logins of this customer in the 25 minutes before this event', 'f.failed_25m', 1),
    (
        ('the number of distinct sending accounts among transfers to the same payee account in the past 30 '
        'minutes, including this event if it qualifies'),
        'f.cp_senders_30m', 2,
    ),
    (
        ('the number of earlier card payments of the same card with amount at most 100 '
        'in the 10 minutes before this event'),
        'f.small_card_10m', 1,
    ),
    ('whether the event place exactly matches the customer home place', 'txn.geo_is_home', True),
    ('the payee account', 'event.counterparty.account_id', 'X-2'),
])
def test_published_fact_paraphrases_keep_exact_keys_and_operands(phrase, fact, value):
    assert condition_tree(f'{phrase} is equal to {json.dumps(value)}') == {
        'fact': fact, 'op': 'eq', 'value': value,
    }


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


def test_reason_codes_filter_by_winning_decision_before_deduplication(target):
    outcomes = (
        ('M-APP', 'approve it with no fraud reason'), ('M-HLD', 'hold it for the analysts as card testing'),
        ('M-DEC1', 'decline it as mule activity'), ('M-DEC2', 'decline it as card testing'),
        ('M-DEC3', 'decline it as mule activity'),
    )
    entries = [rule(f'If the amount is more than 0 Taka, {outcome} and keep checking the rest.', id=id_, priority=index)
               for index, (id_, outcome) in enumerate(outcomes)]
    night = fresh('none-mix', opening=100, initial=rules(*entries))
    send(target, night.rows[0]['event'])
    answer = send(target, night.make('TRANSFER'))
    assert answer['matched_rules'] == [id_ for id_, _ in outcomes]
    assert answer['decision'] == 'DECLINE'
    assert answer['reason_codes'] == ['MULE_ACTIVITY', 'CARD_TESTING']
