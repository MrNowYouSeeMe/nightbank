from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any

from .contract import MONEY, MONEY_IN, Event, Rejected
from .facts import RESPONSE_FACTS, History
from .rules import Rule, Ruleset, reduce_outcome

ACK = {'decision': 'ACK', 'reason_codes': ['NONE'], 'matched_rules': [], 'actions': []}
REASON_TEXT = {
    'ACCOUNT_TAKEOVER': 'possible account takeover', 'MULE_ACTIVITY': 'possible mule activity',
    'SOCIAL_ENGINEERING_SCAM': 'possible social engineering scam', 'CARD_TESTING': 'possible card testing',
    'DORMANT_REACTIVATION': 'risk from dormant account reactivation',
    'ACCOUNT_FROZEN': 'the source account is frozen', 'INSUFFICIENT_FUNDS': 'the available balance is too low',
    'HOLD_CAPACITY_EXCEEDED': 'the review queue has reached its hourly hold capacity',
}


@dataclass(frozen=True, slots=True)
class Hold:
    account: str
    amount: int
    receiver: str | None


@dataclass(slots=True)
class Payment:
    decision: str
    reasons: list[str]
    matches: list[Rule]
    facts: dict[str, Any] | None = None
    freeze: bool = False

    def response(self, event: Event, balance: int) -> dict[str, Any]:
        amount = event.data['amount']
        actions = [{'type': 'FREEZE', 'account_id': event.data['account_id']}] if self.freeze else []
        matched = [rule.id for rule in self.matches]
        label = {'APPROVE': 'Approved', 'DECLINE': 'Declined', 'HOLD': 'Held for review'}[self.decision]
        detail = ', '.join(REASON_TEXT[reason] for reason in self.reasons if reason in REASON_TEXT)
        explanation = f'{label} Tk {amount:,}'
        if matched:
            explanation += f' under {", ".join(matched)}'
        if detail:
            explanation += f' because {detail}'
        if self.freeze:
            explanation += '. The source account was frozen'
        explanation += f'. Available balance: Tk {balance:,}.'
        if self.facts:
            names = {'f.failed_logins_45m': 'Failed logins in the past 45 minutes',
                     'f.mins_since_sim_swap': 'Minutes since the SIM swap',
                     'counterparty.is_new': 'New payee', 'account.balance': 'Pre-event available balance'}
            relevant = [(names[key], value) for key, value in self.facts.items() if key in names and value is not None]
            if relevant:
                explanation += ' ' + '. '.join(f'{key} = {value}' for key, value in relevant[:3]) + '.'
        payload = {'decision': self.decision, 'reason_codes': self.reasons, 'matched_rules': matched,
                   'actions': actions, 'balance_after': balance, 'explanation': explanation}
        if self.facts is not None:
            payload['facts'] = self.facts
        return payload


def position(event: Event) -> tuple[date, int]:
    return event.ts.date(), event.ts.hour


def internal_receiver(event: Event) -> str | None:
    return event.data['counterparty']['account_id'] if event.data.get('rail') == 'INTERNAL' else None


class Bank:
    def __init__(self, config: dict[str, Any]):
        self.balances = {account['account_id']: account['balance'] for account in config['accounts']}
        self.owners = {account['account_id']: account['customer_id'] for account in config['accounts']}
        self.profiles: dict[str, dict[str, Any]] = {}
        self.capacity = config['hold_capacity_per_hour']
        self.hourly_holds: Counter[tuple[date, int]] = Counter()
        self.holds: dict[int, Hold] = {}
        self.frozen: set[str] = set()
        self.confirmed: set[str] = set()
        self.history = History()

    def validate(self, event: Event) -> None:
        data = event.data
        if event.kind in MONEY:
            owner = self.owners.get(data['account_id'])
            if owner is None:
                raise Rejected('UNKNOWN_ACCOUNT')
            receiver = internal_receiver(event)
            if receiver is not None and receiver not in self.balances:
                raise Rejected('UNKNOWN_ACCOUNT')
            if owner != data['customer']['id'] or receiver == data['account_id']:
                raise Rejected('INVALID_FIELD')
        profile = data.get('customer')
        if profile and (seen := self.profiles.get(profile['id'])) is not None and profile != seen:
            raise Rejected('INVALID_FIELD')

    def prepare_payment(self, event: Event, rules: Ruleset) -> Payment:
        if event.kind in MONEY_IN:
            return Payment('APPROVE', ['NONE'], [])
        data = event.data
        account, amount = data['account_id'], data['amount']
        if account in self.frozen:
            return Payment('DECLINE', ['ACCOUNT_FROZEN'], [])
        available = self.balances[account]
        if amount > available:
            return Payment('DECLINE', ['INSUFFICIENT_FUNDS'], [])

        facts = {name: self.history.fact(name, event, available, self.confirmed) for name in sorted(rules.references)}
        matches = []
        for rule in rules.rules:
            if rule.condition.matches(facts):
                matches.append(rule)
                if rule.stop:
                    break
        decision, reasons = reduce_outcome(rules, matches)
        if decision == 'HOLD' and self.hourly_holds[position(event)] >= self.capacity:
            decision, reasons = 'APPROVE', ['HOLD_CAPACITY_EXCEEDED']
        freeze = decision == 'DECLINE' and any(rule.freeze and rule.decision == 'DECLINE' for rule in matches)
        return Payment(decision, reasons, matches, {k: v for k, v in facts.items() if k in RESPONSE_FACTS}, freeze)

    def commit_payment(self, event: Event, payment: Payment) -> dict[str, Any]:
        account, amount = event.data['account_id'], event.data['amount']
        receiver = internal_receiver(event)
        balance = self.balances[account]
        if event.kind in MONEY_IN:
            balance += amount
        elif payment.decision in ('APPROVE', 'HOLD'):
            balance -= amount
        response = payment.response(event, balance)
        self.balances[account] = balance
        if payment.decision == 'HOLD':
            self.hourly_holds[position(event)] += 1
            self.holds[event.seq] = Hold(account, amount, receiver)
        elif payment.decision == 'APPROVE' and receiver is not None:
            self.balances[receiver] += amount
        if payment.freeze:
            self.frozen.add(account)
        return response

    def verdict(self, event: Event) -> None:
        ref = event.data['ref_seq']
        is_fraud = event.data['verdict'] == 'FRAUD'
        earlier = self.history.by_seq.get(ref)
        if is_fraud and earlier is not None and earlier.kind == 'TRANSFER':
            self.confirmed.add(earlier.data['counterparty']['account_id'])
        hold = self.holds.pop(ref, None)
        if hold is not None:
            if is_fraud:
                self.balances[hold.account] += hold.amount
            elif hold.receiver is not None:
                self.balances[hold.receiver] += hold.amount

    def record(self, event: Event) -> None:
        if profile := event.data.get('customer'):
            self.profiles.setdefault(profile['id'], profile)
        self.history.add(event)
