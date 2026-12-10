from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import permutations

import pytest
from fastapi.testclient import TestClient
from night_fixture import ACK, Night, rule, rules

from main import create_app
from nightbank.compiler import Compiler, schema_for, validate_model_operands
from nightbank.contract import read_event
from nightbank.english import condition_tree
from nightbank.rules import (
    CompileError,
    Condition,
    Rule,
    Ruleset,
    read_condition,
    reduce_outcome,
)
from nightbank.session import Sessions

EVENTS = ('SESSION_START', 'SESSION_END', 'RULES_UPDATE', 'LOGIN', 'DEVICE_CHANGE', 'SIM_SWAP',
          'PASSWORD_RESET', 'BENEFICIARY_ADD', 'ANALYST_VERDICT', 'TRANSFER', 'MFS_CASHOUT',
          'CARD_TXN', 'BILL_PAY', 'SALARY_CREDIT', 'REMITTANCE_IN')
MONEY = {'TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY', 'SALARY_CREDIT', 'REMITTANCE_IN'}
ACK_RULE = 'If the amount is more than 1000000 Taka, approve it with no fraud reason and keep checking the rest.'


@pytest.fixture(scope='module')
def client():
    with TestClient(create_app(Compiler(enable_openai=False)), raise_server_exceptions=False) as connection:
        yield connection


def seed(client, name, kind, **elders):
    night = Night(name, opening=100, initial=rules(rule(ACK_RULE)))
    start = night.rows[0]['event']
    if kind == 'SESSION_START':
        return night, start
    assert client.post('/decide', json=start).json() == ACK
    extras = {'RULES_UPDATE': {'rules': rules(rule(ACK_RULE))},
              'ANALYST_VERDICT': {'ref_seq': 1, 'verdict': 'LEGIT'}}
    return night, night.make(kind, **(extras.get(kind, {}) | elders))


def paths(obj, prefix=()):
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = (*prefix, key)
            yield path, value
            yield from paths(value, path)
    elif isinstance(obj, list):
        for i, value in enumerate(obj[:1]):
            if isinstance(value, (dict, list)):
                yield from paths(value, (*prefix, i))


@pytest.mark.parametrize('kind', EVENTS)
def test_each_required_field_rejected_without_consuming_sequence(client, kind):
    night, event = seed(client, f'qa-required-{kind}', kind)
    for path, original in paths(event):
        nullable = path[-1] == 'first_seen'
        actions = [('delete', 'MISSING_FIELD'), ('wrong type', 'INVALID_FIELD')]
        if not nullable:
            actions.append(('null', 'MISSING_FIELD'))
        for action, expected in actions:
            mutated = deepcopy(event)
            parent = mutated
            for segment in path[:-1]:
                parent = parent[segment]
            if action == 'delete':
                del parent[path[-1]]
            elif action == 'null':
                parent[path[-1]] = None
            else:
                parent[path[-1]] = 42 if type(original) is list else []
            reply = client.post('/decide', json=mutated)
            assert (reply.status_code, reply.json()) == (400, {'error': expected}), (kind, path, action)
    reply = client.post('/decide', json=event)
    assert reply.status_code == 200
    if kind in MONEY:
        assert reply.json()['balance_after'] == (110 if kind in {'SALARY_CREDIT', 'REMITTANCE_IN'} else 90)
    else:
        assert reply.json() == ACK
    assert client.post('/decide', json=event).content == reply.content
    if kind not in ('SESSION_END', 'SESSION_START'):
        assert client.post('/decide', json=night.make('SESSION_END')).json() == ACK


@pytest.mark.parametrize(('raw', 'expected'), [
    (b'true', 'MALFORMED_JSON'), (b'{"memo":"unterminated', 'MALFORMED_JSON'),
    (b'{"type":"LOGIN","extra":{"a":1,"a":2}}', 'MALFORMED_JSON'),
    (b'[' * 4000 + b']' * 4000, 'MALFORMED_JSON'),
])
def test_raw_defensive_input(client, raw, expected):
    reply = client.post('/decide', content=raw)
    assert (reply.status_code, reply.json()) == (400, {'error': expected})


@pytest.mark.parametrize(('path', 'bad'), [
    ('amount', 0), ('amount', -1), ('amount', 1.5), ('amount', 10.0), ('amount', '100'),
    ('amount', True), ('amount', False), ('seq', 0), ('seq', -1), ('seq', '2'), ('seq', False), ('seq', 2.3),
    ('ts', '2026-13-10T22:30:01+06:00'), ('ts', '2026-02-29T22:30:01+06:00'),
    ('ts', '2026-12-10T24:30:01+06:00'), ('ts', '2026-12-10T22:60:01+06:00'),
    ('ts', '2026-12-10T22:30:60+06:00'), ('ts', '2026-12-10T22:30:01.1+06:00'),
    ('ts', '2026-12-10T22:30:01Z'), ('rail', 'npsb'), ('rail', 'wire'),
])
def test_explicit_number_clock_and_enum_boundaries(client, path, bad):
    _, event = seed(client, f'qa-input-{path}-{len(str(bad))}-{bad!s}', 'TRANSFER')
    reply = client.post('/decide', json=event | {path: bad})
    assert (reply.status_code, reply.json()) == (400, {'error': 'INVALID_FIELD'})


@pytest.mark.parametrize(('phrase', 'values'), [
    ('the amount is more than 100 Taka', (False, False, True)),
    ('the amount is at least 100 Taka', (False, True, True)),
    ('the amount is 100 Taka or more', (False, True, True)),
    ('the amount is less than 100 Taka', (True, False, False)),
    ('the amount is no more than 100 Taka', (True, True, False)),
    ('the amount is 100 Taka or less', (True, True, False)),
    ('the amount is equal to 100 Taka', (False, True, False)),
    ('the amount is something other than 100 Taka', (True, False, True)),
])
def test_numeric_predicate_truth_table(phrase, values):
    predicate = read_condition(condition_tree(phrase))
    assert tuple(predicate.matches({'event.amount': n}) for n in (99, 100, 101)) == values


@pytest.mark.parametrize(('op', 'operand'), [
    ('eq', 0), ('neq', 0), ('gt', 0), ('gte', 0), ('lt', 0), ('lte', 0),
    ('in', [0, False, '']), ('not_in', [0, False, '']), ('contains_any', ['']),
    ('is_missing', None),
])
def test_missing_truth_table(op, operand):
    node = read_condition({'fact': 'event.memo', 'op': op, 'value': operand})
    for supplied in ({}, {'event.memo': None}):
        assert node.matches(supplied) is (op == 'is_missing')
        assert Condition('not', children=(node,)).matches(supplied) is (op != 'is_missing')


@pytest.mark.parametrize(('first', 'second'), tuple(permutations(('APPROVE', 'HOLD', 'DECLINE'), 2)))
def test_reducer_uses_only_reasons_from_the_winning_decision(first, second):
    condition = Condition('all')
    match = [Rule('A', first, 'MULE_ACTIVITY', False, False, condition),
             Rule('B', second, 'CARD_TESTING', False, False, condition)]
    expected = 'DECLINE' if 'DECLINE' in (first, second) else 'HOLD'
    reason = 'MULE_ACTIVITY' if first == expected else 'CARD_TESTING'
    assert reduce_outcome(Ruleset('1', 'APPROVE', 'NONE'), match) == (expected, [reason])


def test_explicit_nested_groups_do_not_flatten_at_inner_connectors():
    phrase = 'both the amount is at least 10 Taka and either the payment memo is equal to "X" or both the transfer rail is RTGS and the amount is at least 50 Taka'
    compiled = read_condition(condition_tree(phrase))
    verdict = lambda amount, memo, rail: compiled.matches({'event.amount': amount, 'event.memo': memo, 'event.rail': rail})
    assert verdict(10, 'X', 'NPSB')
    assert verdict(50, 'Y', 'RTGS')
    assert not verdict(10, 'Y', 'RTGS')
    assert not verdict(9, 'X', 'RTGS')


def test_spoken_group_with_commas_is_compiled_locally():
    phrase = 'any one of these: the amount is more than 50 Taka, the memo is equal to "X, Y", or the transfer rail is RTGS'
    compiled = read_condition(condition_tree(phrase))
    assert compiled.matches({'event.amount': 10, 'event.memo': 'X, Y', 'event.rail': 'NPSB'})
    assert not compiled.matches({'event.amount': 50, 'event.memo': 'other', 'event.rail': 'NPSB'})


def test_negated_group_and_equivalent_paraphrase():
    first = read_condition(condition_tree('it is not the case that both the amount is at least 10 Taka and the memo is equal to "X"'))
    rewritten = read_condition(condition_tree('either it is not the case that the amount is at least 10 Taka or it is not the case that the memo is equal to "X"'))
    for amount, memo, expected in ((10, 'X', False), (9, 'X', True), (10, '', True), (10, None, True), (None, 'X', True)):
        facts = {'event.amount': amount, 'event.memo': memo}
        assert first.matches(facts) is rewritten.matches(facts) is expected


def test_unsupported_window_is_missing_without_provider(client):
    text = 'If the number of failed logins by this customer in the 17 minutes before this event is missing or null, hold it for the analysts as an account takeover and keep checking the rest.'
    night = Night('qa-unknown-window', opening=100, initial=rules(rule(text)))
    assert client.post('/decide', json=night.rows[0]['event']).json() == ACK
    reply = client.post('/decide', json=night.make('TRANSFER', amount=10))
    assert (reply.status_code, reply.json()['decision'], reply.json()['facts'], reply.json()['balance_after']) == (200, 'HOLD', {}, 90)


def test_defensive_very_early_window_does_not_overflow(client):
    start = datetime.fromisoformat('0001-01-01T01:00:00+06:00')
    text = 'If the largest card payment amount on the same card in the 120 minutes before this event, including this event if it qualifies is at least 20 Taka, decline it as card testing and keep checking the rest.'
    night = Night('qa-defensive-calendar-limit', opening=100, initial=rules(rule(text)))
    initial = night.rows[0]['event']
    initial['ts'] = initial['received_at'] = initial['config']['night_start'] = start.isoformat()
    initial['config']['night_end'] = (start + timedelta(hours=4)).isoformat()
    assert client.post('/decide', json=initial).json() == ACK
    result = client.post('/decide', json=night.make('CARD_TXN', at=start + timedelta(seconds=1), amount=20))
    assert result.status_code == 200
    assert (result.json()['decision'], result.json()['facts']) == ('DECLINE', {'f.card_max_120m': 20})


def test_transport_expired_start_cannot_create_a_usable_session():
    async def run():
        sessions = Sessions(Compiler(enable_openai=False))
        night = Night('qa-expired-start')
        try:
            loop = asyncio.get_running_loop()
            event = read_event(json.dumps(night.rows[0]['event']).encode())
            result = await sessions.answer(event, loop.time() - 10)
            assert result.status == 409
            assert event.session not in sessions.active
        finally:
            await sessions.close()

    asyncio.run(run())


@pytest.mark.parametrize(('condition', 'source'), [
    ({'fact': 'f.failed_logins_20m', 'op': 'is_missing', 'value': None},
     'If the number of failed logins by this customer in the 17 minutes before this event is missing or null, approve it with no fraud reason and keep checking the rest.'),
    ({'fact': 'f.mins_since_fail', 'op': 'is_missing', 'value': None},
     'If the number of failed logins by this customer in the 17 minutes before this event is missing or null, approve it with no fraud reason and keep checking the rest.'),
    ({'fact': 'account.balance', 'op': 'gt', 'value': 75},
     "If this account's immediately spendable balance is at least 75 Taka, hold it for the analysts as mule activity and keep checking the rest."),
    ({'fact': 'event.source', 'op': 'eq', 'value': 'Cash'},
     'If the memo is equal to "Cash", hold it for the analysts as mule activity and keep checking the rest.'),
])
def test_provider_cannot_silently_substitute_window_or_numeric_boundary(condition, source):
    with pytest.raises(CompileError):
        validate_model_operands(condition, source)


def test_provider_window_schema_preserves_exact_choices_and_unknown():
    def choices(*texts):
        return schema_for(list(texts))['$defs']['condition']['anyOf'][0]['properties']['fact']['enum']

    supported = 'the number of failed logins by this customer in the 20 minutes before this event'
    unsupported = 'the number of failed logins by this customer in the 17 minutes before this event'
    assert 'f.failed_logins_20m' in choices(supported)
    assert 'f.failed_logins_20m' not in choices(unsupported)
    assert 'f.mins_since_login' in choices(unsupported)
    assert '__unknown_fact__' in choices(unsupported)
    assert 'f.failed_logins_60m' in choices(unsupported, 'the account is suspicious')


def test_schema_projection_keeps_unpublished_join_fields_out_of_facts(client):
    customer_total = 'the sum of amounts of earlier transfers or logins by this customer in the 60 minutes before this event, skipping events without an amount'
    device_count = 'the number of earlier transfers or MFS cash-outs on the same device with an amount of 10000 Taka or more in the 60 minutes before this event'
    location = 'whether the event location is exactly the customer’s home location'
    probes = [rule(f'If {phrase} is missing or null, approve it with no fraud reason and keep checking the rest.',
                   id=f'probe-{i}') for i, phrase in enumerate((customer_total, device_count, location), 1)]
    night = Night('qa-schema-projection-scoped-facts', opening=50_000)
    assert client.post('/decide', json=night.rows[0]['event']).json() == ACK
    login = night.make('LOGIN') | {'amount': 999_001}
    cashout = night.make('MFS_CASHOUT', amount=10_000) | {'device_id': 'D-1'}
    transfer = night.make('TRANSFER', amount=10_000)
    for event in (login, cashout, transfer, night.make('RULES_UPDATE', rules=rules(*probes))):
        assert client.post('/decide', json=event).status_code == 200
    payment = night.make('TRANSFER')
    facts = client.post('/decide', json=payment).json()['facts']
    assert facts == {'f.cust_amt_60m': 10_000, 'f.dev_big_60m': 1, 'txn.geo_is_home': False}
    card = night.make('CARD_TXN') | {'geo': 'Rajshahi'}
    card_facts = client.post('/decide', json=card).json()['facts']
    assert card_facts == {'f.cust_amt_60m': 10_010, 'f.dev_big_60m': None, 'txn.geo_is_home': None}


def test_window_includes_exact_boundary(client):
    feature = 'the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this event'
    observe = rule(f'If {feature} is missing or null, approve it with no fraud reason and keep checking the rest.')
    night = Night('qa-inclusive-window-regression', opening=100, initial=rules(observe))
    assert client.post('/decide', json=night.rows[0]['event']).json() == ACK
    focus = datetime.fromisoformat(night.rows[0]['event']['ts']) + timedelta(minutes=20)
    before = night.make('TRANSFER', at=focus - timedelta(minutes=10, seconds=1))
    boundary = night.make('TRANSFER', at=focus - timedelta(minutes=10))
    for event in (before, boundary):
        assert client.post('/decide', json=event).status_code == 200
    observed = client.post('/decide', json=night.make('TRANSFER', at=focus)).json()
    assert observed['facts'] == {'f.out_count_10m': 1}
