"""Independent, bounded reference for the authored QA rules and financial stream."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from night_fixture import ACK, START, Night, rule, rules

from main import create_app
from nightbank.compiler import Compiler

FREEZE_TEXT = ('If both the amount is at least 41 Taka and the number of failed logins by this customer in the '
               '20 minutes before this event is at least 2, decline it as an account takeover and freeze the '
               'account and don’t check any further rules.')


def qa_rules(threshold):
    return rules(rule(FREEZE_TEXT, id='freeze', priority=1),
                 rule(f'If the amount is at least {threshold} Taka, hold it for the analysts as mule activity and keep checking the rest.',
                      id='hold', priority=2))


@dataclass
class Reference:
    balance: dict[str, int]
    threshold: int = 17
    holds: dict[int, tuple] = field(default_factory=dict)
    freeze: set[str] = field(default_factory=set)
    failed: dict[str, list] = field(default_factory=dict)
    slots: dict[tuple, int] = field(default_factory=dict)
    seen: dict[int, dict] = field(default_factory=dict)

    def available(self, account):
        return self.balance[account] - sum(amount for sender, _, amount in self.holds.values() if sender == account)

    def evaluate(self, event):
        sequence, kind = event['seq'], event['type']
        if sequence in self.seen:
            return self.seen[sequence]
        when = datetime.fromisoformat(event['ts'])
        result = ACK
        if kind == 'LOGIN' and not event['success']:
            self.failed.setdefault(event['customer']['id'], []).append(when)
        elif kind == 'RULES_UPDATE':
            # The stream builder below authors exactly this replacement. No production AST is reused.
            self.threshold = 23
        elif kind == 'ANALYST_VERDICT':
            previous = self.holds.pop(event['ref_seq'], None)
            if previous and event['verdict'] == 'LEGIT':
                source, recipient, amount = previous
                self.balance[source] -= amount
                if recipient:
                    self.balance[recipient] += amount
        elif kind in ('SALARY_CREDIT', 'REMITTANCE_IN', 'TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY'):
            result = self.money(event, when)
        self.seen[sequence] = result
        return result

    def money(self, event, when):
        sequence, kind, account, amount = event['seq'], event['type'], event['account_id'], event['amount']
        recipient = event['counterparty']['account_id'] if event.get('rail') == 'INTERNAL' else None
        out = 'APPROVE'
        reason = 'NONE'
        matched = []
        facts = None
        actions = []
        if kind in ('SALARY_CREDIT', 'REMITTANCE_IN'):
            self.balance[account] += amount
        elif account in self.freeze:
            out, reason = 'DECLINE', 'ACCOUNT_FROZEN'
        elif amount > self.available(account):
            out, reason = 'DECLINE', 'INSUFFICIENT_FUNDS'
        else:
            count = sum(when - timedelta(minutes=20) <= logged <= when
                        for logged in self.failed.get(event['customer']['id'], ()))
            facts = {'f.failed_logins_20m': count}
            hour = (when.date(), when.hour)
            accepted_holds = self.slots.get(hour, 0)
            if amount >= 41 and count >= 2:
                out, reason, matched = 'DECLINE', 'ACCOUNT_TAKEOVER', ['freeze']
                actions = [{'type': 'FREEZE', 'account_id': account}]
                self.freeze.add(account)
            elif amount >= self.threshold and accepted_holds < 3:
                out, reason, matched = 'HOLD', 'MULE_ACTIVITY', ['hold']
                self.holds[sequence] = (account, recipient, amount)
                self.slots[hour] = accepted_holds + 1
            elif amount >= self.threshold:
                reason, matched = 'HOLD_CAPACITY_EXCEEDED', ['hold']
            if out == 'APPROVE':
                self.balance[account] -= amount
                if recipient:
                    self.balance[recipient] += amount
        result = {'decision': out, 'reason_codes': [reason], 'matched_rules': matched,
                  'actions': actions, 'balance_after': self.available(account)}
        if facts is not None:
            result['facts'] = facts
        return result


@pytest.mark.parametrize('seed', [7, 27, 197, 2407])
def test_banked_stream_differential(seed):
    rng = random.Random(seed)
    night = Night(f'qa-random-{seed}', opening=120, initial=qa_rules(17))
    reference = Reference({'A-1': 120, 'A-2': 120, 'A-3': 120})
    published = []
    observed = set()
    with TestClient(create_app(Compiler(enable_openai=False))) as client:
        assert client.post('/decide', json=night.rows[0]['event']).json() == ACK
        for index in range(1, 161):
            kind = rng.choice(('LOGIN', 'LOGIN', 'DEVICE_CHANGE', 'SIM_SWAP', 'PASSWORD_RESET', 'BENEFICIARY_ADD',
                               'TRANSFER', 'TRANSFER', 'CARD_TXN', 'BILL_PAY', 'MFS_CASHOUT', 'SALARY_CREDIT',
                               'REMITTANCE_IN', 'ANALYST_VERDICT'))
            account = rng.choice(tuple(reference.balance))
            other = rng.choice([a for a in reference.balance if a != account])
            options = {'LOGIN': {'success': rng.random() > 0.70},
                       'TRANSFER': {'rail': 'INTERNAL', 'counterparty': {'account_id': other}},
                       'ANALYST_VERDICT': {'ref_seq': rng.choice(tuple(reference.holds) or (1,)),
                                           'verdict': rng.choice(('LEGIT', 'FRAUD'))}}
            if index == 80:
                kind = 'RULES_UPDATE'
                options[kind] = {'rules': qa_rules(23)}
            event = night.make(kind, at=START + timedelta(seconds=index * 37), account=account,
                               amount=rng.randint(1, 52), **options.get(kind, {}))
            expected = reference.evaluate(event)
            actual = client.post('/decide', json=event)
            assert actual.status_code == 200, (seed, index, kind, actual.text)
            parsed = actual.json()
            assert {k: v for k, v in parsed.items() if k != 'explanation'} == expected, (seed, index, kind)
            assert all(reference.available(name) >= 0 for name in reference.balance)
            observed.add(parsed['decision'])
            published.append((event, actual.content))
            if index % 11 == 0:
                original, original_body = rng.choice(published)
                assert client.post('/decide', json=original).content == original_body
        assert observed == {'ACK', 'APPROVE', 'HOLD', 'DECLINE'}


def synthetic_score(outcomes, reference):
    fraud_amount = sum(amount for amount, fraud, decision in outcomes
                       if fraud and decision in ('HOLD', 'DECLINE'))
    legitimate_amount = sum(amount for amount, fraud, decision in outcomes
                            if not fraud and decision in ('HOLD', 'DECLINE'))
    saved = Decimal(fraud_amount) - Decimal('1.5') * legitimate_amount
    if reference <= 0 or not any(fraud for _, fraud, _ in outcomes):
        return saved, None
    return saved, min(Decimal(1), max(Decimal(0), saved / Decimal(reference)))


@pytest.mark.parametrize(('outcomes', 'reference', 'saved', 'ratio'), [
    ([(100, True, 'HOLD'), (10, False, 'DECLINE')], 100, '85', '0.85'),
    ([(110, True, 'DECLINE')], 100, '110', '1'),
    ([(100, True, 'APPROVE'), (10, False, 'HOLD')], 100, '-15', '0'),
    ([(100, True, 'APPROVE'), (10, False, 'APPROVE')], 100, '0', '0'),
    ([(10, False, 'HOLD')], 100, '-15', None),
    ([(20, True, 'HOLD')], 0, '20', None),
    ([(20, True, 'DECLINE')], -10, '20', None),
])
def test_synthetic_taka_saved_positive_reference_only(outcomes, reference, saved, ratio):
    assert synthetic_score(outcomes, reference) == (Decimal(saved), Decimal(ratio) if ratio is not None else None)
