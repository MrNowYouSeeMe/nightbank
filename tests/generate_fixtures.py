from copy import deepcopy
from datetime import timedelta

from feature_fixtures import FEATURES, TARGET, feature_night, reading
from night_fixture import ACK, FIXTURES, Night, money, rule, rules, save_fixture

HOLD = 'If the amount is 20 Taka or more, hold it for the analysts as an account takeover and keep checking the rest.'
FREEZE = "If the amount is equal to 10 Taka, decline it as an account takeover, freeze the account, and don't check any further rules."


def money_paths():
    night = Night('ledger-credit-approve-funds', balances={'A-1': 100, 'A-2': 50})
    night.approve('SALARY_CREDIT', amount=10)
    night.approve('REMITTANCE_IN', amount=5)
    night.approve('MFS_CASHOUT', amount=15)
    night.approve('CARD_TXN', amount=20)
    night.approve('BILL_PAY', amount=30)
    night.approve('TRANSFER', amount=50)
    night.add('TRANSFER', amount=1, body=money('DECLINE', 0, reason='INSUFFICIENT_FUNDS'))
    yield night.finish()

    night = Night('ledger-internal-concurrent-credit', balances={'A-1': 100, 'A-2': 50})
    night.approve('TRANSFER', amount=80, rail='INTERNAL', counterparty={'account_id': 'A-2'})
    night.approve('TRANSFER', account='A-2', amount=100, rail='INTERNAL', counterparty={'account_id': 'A-1'})
    night.reorder(night.rows[-2:], [1, 0])
    night.approve('BILL_PAY', amount=120)
    night.approve('BILL_PAY', account='A-2', amount=30)
    yield night.finish()

    night = Night('ledger-freeze-order-and-credit', opening=100, initial=rules(rule(FREEZE)))
    night.add('TRANSFER', amount=10, body=money('DECLINE', 100, reason='ACCOUNT_TAKEOVER',
                                               matched=['R-01'], facts={}, freeze='A-1'))
    night.add('TRANSFER', amount=101, body=money('DECLINE', 100, reason='ACCOUNT_FROZEN'))
    night.approve('SALARY_CREDIT', amount=20)
    other = night.make('TRANSFER', account='A-2', amount=30, rail='INTERNAL', counterparty={'account_id': 'A-1'})
    night.deliver(other, money('APPROVE', 70, facts={}))
    night.add('TRANSFER', amount=1, body=money('DECLINE', 150, reason='ACCOUNT_FROZEN'))
    yield night.finish()

    night = Night('ledger-funds-before-freeze', balances={'A-1': 5}, initial=rules(rule(FREEZE)))
    night.add('TRANSFER', amount=10, body=money('DECLINE', 5, reason='INSUFFICIENT_FUNDS'))
    night.approve('BILL_PAY', amount=5)
    yield night.finish()

    night = Night('ledger-large-integer', opening=5_000_000_000)
    night.approve('TRANSFER', amount=3_000_000_000)
    yield night.finish()

    for verdict in ('LEGIT', 'FRAUD'):
        night = Night(f'verdict-internal-{verdict.lower()}', balances={'A-1': 100, 'A-2': 50},
                      initial=rules(rule(HOLD)))
        payment = night.add('TRANSFER', amount=30, rail='INTERNAL', counterparty={'account_id': 'A-2'},
                            body=money('HOLD', 70, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
        night.add('ANALYST_VERDICT', ref_seq=payment['seq'], verdict=verdict)
        night.add('ANALYST_VERDICT', ref_seq=payment['seq'], verdict=verdict)
        night.add('RULES_UPDATE', rules=rules(version='R-2'))
        a, b = (70, 80) if verdict == 'LEGIT' else (100, 50)
        night.add('BILL_PAY', amount=a, body=money('APPROVE', 0, facts={}))
        night.add('BILL_PAY', amount=b, account='A-2', body=money('APPROVE', 0, facts={}))
        yield night.finish()

    night = Night('hold-capacity-across-accounts-and-midnight', opening=100, cap=1,
                  initial=rules(rule('If the amount is 20 Taka or more, hold it for the analysts as an account takeover and keep checking the rest.')))
    event = night.add('BILL_PAY', at=TARGET.replace(day=10, hour=23, minute=59, second=55), amount=20,
                      body=money('HOLD', 80, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.add('ANALYST_VERDICT', ref_seq=event['seq'], verdict='FRAUD')
    night.add('TRANSFER', account='A-2', amount=20, rail='INTERNAL', counterparty={'account_id': 'A-1'},
              body=money('APPROVE', 80, reason='HOLD_CAPACITY_EXCEEDED', matched=['R-01'], facts={}))
    night.add('CARD_TXN', at=TARGET.replace(hour=0, minute=0, second=0), amount=20,
              body=money('HOLD', 100, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    yield night.finish()

    night = Night('hold-capacity-race', opening=100, cap=1, initial=rules(rule(HOLD)))
    night.add('BILL_PAY', amount=20, body=money('HOLD', 80, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.add('BILL_PAY', account='A-2', amount=20,
              body=money('APPROVE', 80, reason='HOLD_CAPACITY_EXCEEDED', matched=['R-01'], facts={}))
    night.reorder(night.rows[-2:], [1, 0])
    yield night.finish()

    night = Night('verdict-unresolved-references', opening=100)
    login = night.add('LOGIN')
    night.add('ANALYST_VERDICT', ref_seq=login['seq'], verdict='FRAUD')
    night.add('ANALYST_VERDICT', ref_seq=7, verdict='LEGIT')
    night.add('RULES_UPDATE', rules=rules(rule(HOLD), version='R-2'))
    night.add('ANALYST_VERDICT', ref_seq=99, verdict='FRAUD')
    night.add('TRANSFER', amount=20, body=money('HOLD', 80, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.add('TRANSFER', amount=81, body=money('DECLINE', 80, reason='INSUFFICIENT_FUNDS'))
    yield night.finish()


def delivery_paths():
    night = Night('reorder-waits-for-funds', opening=100)
    night.approve('BILL_PAY', amount=40)
    night.add('TRANSFER', amount=70, body=money('DECLINE', 60, reason='INSUFFICIENT_FUNDS'))
    night.reorder(night.rows[-2:], [1, 0])
    yield night.finish()

    night = Night('rush-30-no-overspend', opening=100)
    for i in range(30):
        if i < 10:
            night.approve('BILL_PAY', amount=10)
        else:
            night.add('BILL_PAY', amount=10, body=money('DECLINE', 0, reason='INSUFFICIENT_FUNDS'))
    night.reorder(night.rows[-30:], list(reversed(range(30))))
    yield night.finish()

    night = Night('gap-timeout-and-stale', opening=100)
    missing = night.make('LOGIN')
    night.approve('BILL_PAY', amount=10)
    night.deliver(missing, error='STALE_SEQ', status=409)
    night.approve('REMITTANCE_IN', amount=1)
    yield night.finish()

    night = Night('loss-and-late-denied-outside-history', opening=100)
    missing = night.make('TRANSFER', amount=15)
    night.add('RULES_UPDATE', rules=rules(reading('f.out_count_10m', FEATURES['f.out_count_10m'].phrase)))
    night.deliver(missing, error='STALE_SEQ', status=409)
    night.add('TRANSFER', amount=20, body=money('APPROVE', 80, facts={'f.out_count_10m': 0}))
    yield night.finish()

    night = Night('replay-after-rules-and-balance-change', opening=100)
    night.approve('TRANSFER', amount=20)
    payment = night.rows[-1]
    night.add('RULES_UPDATE', rules=rules(decision='DECLINE', reason='CARD_TESTING', version='R-2'))
    night.approve('REMITTANCE_IN', amount=5)
    retry = payment['event'] | {'received_at': (night.ts + timedelta(seconds=1)).isoformat()}
    night.deliver(retry, payment['body'])
    night.deliver(retry | {'amount': 21}, status=409, error='PAYLOAD_MISMATCH')
    night.add('CARD_TXN', amount=1, body=money('DECLINE', 85, reason='CARD_TESTING', facts={}))
    result = night.finish()
    result['deliveries'].append(deepcopy(result['deliveries'][-1]))
    yield result

    night = Night('duplicate-pending-and-conflict', opening=100)
    start = night.rows[0]['event']
    night.deliver(start | {'received_at': (night.ts + timedelta(seconds=1)).isoformat()})
    night.approve('SALARY_CREDIT', amount=5)
    night.approve('TRANSFER', amount=10)
    payment = night.rows[-1]
    retry = payment['event'] | {'received_at': (night.ts + timedelta(seconds=1)).isoformat()}
    night.deliver(retry, payment['body'])
    night.deliver(retry | {'amount': 11}, error='PAYLOAD_MISMATCH', status=409)
    night.reorder(night.rows[-4:], [1, 2, 3, 0])
    night.approve('SALARY_CREDIT', amount=1)
    yield night.finish()

    night = Night('reorder-activates-new-rules', opening=100)
    night.add('RULES_UPDATE', rules=rules(decision='DECLINE', reason='CARD_TESTING'))
    night.add('TRANSFER', body=money('DECLINE', 100, reason='CARD_TESTING', facts={}))
    night.reorder(night.rows[-2:], [1, 0])
    yield night.finish()


def validation_paths():
    mutations = {
        'missing-session-id': ('MISSING_FIELD', lambda e: e.pop('session_id')),
        'missing-received-at': ('MISSING_FIELD', lambda e: e.pop('received_at')),
        'missing-field': ('MISSING_FIELD', lambda e: e.pop('amount')),
        'null-account': ('MISSING_FIELD', lambda e: e.update(account_id=None)),
        'missing-first-seen': ('MISSING_FIELD', lambda e: e['counterparty'].pop('first_seen')),
        'missing-customer-field': ('MISSING_FIELD', lambda e: e['customer'].pop('age_band')),
        'null-first-name': ('MISSING_FIELD', lambda e: e['counterparty'].update(name=None)),
        'invalid-zero-amount': ('INVALID_FIELD', lambda e: e.update(amount=0)),
        'invalid-negative-amount': ('INVALID_FIELD', lambda e: e.update(amount=-1)),
        'invalid-fraction-amount': ('INVALID_FIELD', lambda e: e.update(amount=1.5)),
        'invalid-string-amount': ('INVALID_FIELD', lambda e: e.update(amount='10')),
        'invalid-bool-amount': ('INVALID_FIELD', lambda e: e.update(amount=True)),
        'invalid-bool-seq': ('INVALID_FIELD', lambda e: e.update(seq=True)),
        'invalid-bool-received-at': ('INVALID_FIELD', lambda e: e.update(received_at=False)),
        'invalid-unparseable-ts': ('INVALID_FIELD', lambda e: e.update(ts='not a timestamp')),
        'invalid-impossible-date': ('INVALID_FIELD', lambda e: e['counterparty'].update(first_seen='2026-02-30')),
        'invalid-rail': ('INVALID_FIELD', lambda e: e.update(rail='UNKNOWN')),
        'invalid-segment': ('INVALID_FIELD', lambda e: e['customer'].update(segment='OTHER')),
        'invalid-age-band': ('INVALID_FIELD', lambda e: e['customer'].update(age_band='25-26')),
        'invalid-customer-type': ('INVALID_FIELD', lambda e: e.update(customer=[])),
        'invalid-memo-type': ('INVALID_FIELD', lambda e: e.update(memo=42)),
        'null-required-customer': ('MISSING_FIELD', lambda e: e.update(customer=None)),
        'unknown-event-type': ('UNKNOWN_TYPE', lambda e: e.update(type='NOT_AN_EVENT')),
        'unknown-session': ('UNKNOWN_SESSION', lambda e: e.update(session_id='TEST-ABSENT-SESSION')),
        'unknown-account': ('UNKNOWN_ACCOUNT', lambda e: e.update(account_id='A-MISSING')),
    }
    for name, (code, change) in mutations.items():
        night = Night(f'validation-{name}', opening=100)
        valid = night.make('TRANSFER', amount=10)
        invalid = deepcopy(valid)
        change(invalid)
        night.deliver(invalid, error=code, status=400)
        night.deliver(valid, money('APPROVE', 90, facts={}))
        night.add('SALARY_CREDIT', amount=1, body=money('APPROVE', 91))
        yield night.finish()

    night = Night('validation-unknown-internal-payee', opening=100)
    valid = night.make('TRANSFER', amount=10)
    unknown_payee = deepcopy(valid)
    unknown_payee['rail'] = 'INTERNAL'
    unknown_payee['counterparty']['account_id'] = 'A-MISSING'
    night.deliver(unknown_payee, error='UNKNOWN_ACCOUNT', status=400)
    night.deliver(valid, money('APPROVE', 90, facts={}))
    yield night.finish()

    night = Night('validation-nontransfer-fields', opening=100)
    for kind, field, value, body in [
        ('LOGIN', 'success', 'false', ACK),
        ('LOGIN', 'success', 0, ACK),
        ('CARD_TXN', 'entry_mode', 'WEB', money('APPROVE', 90, facts={})),
        ('ANALYST_VERDICT', 'verdict', 'BLOCK', ACK),
        ('ANALYST_VERDICT', 'ref_seq', '2', ACK),
    ]:
        params = {'ref_seq': 2, 'verdict': 'LEGIT'} if kind == 'ANALYST_VERDICT' else {}
        correct = night.make(kind, **params)
        night.deliver({**correct, field: value}, status=400, error='INVALID_FIELD')
        night.deliver(correct, body)
    yield night.finish()

    night = Night('validation-nullable-utf8-and-extra-fields', opening=100)
    night.approve('TRANSFER')
    night.approve('TRANSFER', memo=None)
    night.approve('MFS_CASHOUT', memo='')
    night.approve('TRANSFER', memo='বিল এবং café', extra_debug={'trace': True})
    night.add('PASSWORD_RESET', method='SUPPORT_BRANCH')
    yield night.finish()


def condition_fixtures():
    cases = [
        ('gte', 'the amount is 10 Taka or more', [(9, False), (10, True), (11, True)]),
        ('gt', 'the amount is more than 10 Taka', [(9, False), (10, False), (11, True)]),
        ('lte', 'the amount is 10 Taka or less', [(9, True), (10, True), (11, False)]),
        ('lt', 'the amount is less than 10 Taka', [(9, True), (10, False), (11, False)]),
        ('neq', 'the amount is not equal to 10 Taka', [(9, True), (10, False)]),
        ('negative', 'the amount is more than -5 Taka', [(9, True)]),
        ('large', 'the amount is at least 3000000000 Taka', [(2_999_999_999, False), (3_000_000_000, True)]),
        ('nested', 'both the amount is at least 10 Taka and either the amount is less than 20 Taka or the amount is 30 Taka',
         [(9, False), (10, True), (20, False), (30, True)]),
        ('empty-all', 'all of an empty list of conditions are met, which is always true', [(10, True)]),
        ('empty-any', 'any of an empty list of conditions are met, which is never true', [(10, False)]),
        ('empty-in', 'the amount is one of an empty list of values, which is never true', [(10, False)]),
        ('empty-not-in', 'the amount is none of an empty list of values, which is always true when the amount is present', [(10, True)]),
        ('unknown-fact', 'the customer’s risk score is missing or null', [(10, True)]),
    ]
    for name, cond, cases_for_rule in cases:
        result = rule(f'If {cond}, decline it as card testing and keep checking the rest.')
        night = Night(f'rule-{name}', opening=10_000_000_000, initial=rules(result))
        for amount, match in cases_for_rule:
            if match:
                night.add('TRANSFER', amount=amount, body=money('DECLINE', night.balances['A-1'],
                                                               reason='CARD_TESTING', matched=['R-01'], facts={}))
            else:
                night.approve('TRANSFER', amount=amount)
        yield night.finish()

    text_cases = [
        ('eq-string', 'the memo is equal to "Cash"', [(None, False), ('Cash', True), ('cash', False), ('Cash ', False)]),
        ('neq-missing', 'the memo is not equal to "Cash"', [(None, False), ('', True), ('Cash', False)]),
        ('not-missing', 'it is not the case that the memo is equal to "Cash"', [(None, True), ('Cash', False)]),
        ('list-in', 'the memo is one of these: "Cash", "টাকা", "Cash AND Go"', [('টাকা', True), ('cash', False), ('Cash AND Go', True)]),
        ('list-not-in', 'the memo is none of these: "Cash"', [(None, False), ('cash', True), ('Cash', False)]),
        ('contains', 'the memo contains any of these, ignoring case: "café", "টাকা"', [('CAFE\u0301', True), ('পাঠানো টাকা', True), ('no', False), (None, False)]),
        ('contains-empty-string', 'the memo contains any of these, ignoring case: ""', [('', True), (None, False)]),
        ('contains-empty-list', 'the memo contains any of an empty list of strings, ignoring case, which is never true', [('', False), ('Cash', False), (None, False)]),
    ]
    for name, cond, examples in text_cases:
        night = Night(f'rule-{name}', opening=100,
                      initial=rules(rule(f'If {cond}, decline it as a social engineering scam and keep checking the rest.')))
        for memo, match in examples:
            if match:
                night.add('TRANSFER', memo=memo, body=money('DECLINE', night.balances['A-1'],
                                                           reason='SOCIAL_ENGINEERING_SCAM', matched=['R-01'], facts={}))
            else:
                night.approve('TRANSFER', memo=memo)
        yield night.finish()

    night = Night('rule-strict-boolean-not-number', opening=100,
                  initial=rules(rule('If whether the payee is new is equal to the number 1, decline it as mule activity and keep checking the rest.')))
    night.add('TRANSFER', body=money('APPROVE', 90, facts={'counterparty.is_new': True}))
    yield night.finish()

    night = Night('rule-default-outcomes', opening=100, initial=rules(decision='HOLD', reason='ACCOUNT_TAKEOVER'))
    night.add('TRANSFER', amount=20, body=money('HOLD', 80, reason='ACCOUNT_TAKEOVER', facts={}))
    night.add('RULES_UPDATE', rules=rules(decision='DECLINE', reason='CARD_TESTING'))
    night.add('TRANSFER', amount=10, body=money('DECLINE', 80, reason='CARD_TESTING', facts={}))
    night.add('RULES_UPDATE', rules=rules(decision='APPROVE'))
    night.add('TRANSFER', amount=10, body=money('APPROVE', 70, facts={}))
    yield night.finish()

    fallthrough = rule("If the amount is 1000 Taka or more, approve it with no fraud reason and don't check any further rules.", id='R-00', priority=0)
    stop_first = rule("Decline it as a dormant reactivation when the amount is at least 10 Taka. Don't check any further rules.", id='R-A')
    would_freeze = rule(FREEZE, id='R-Z')
    fact_only = rule('If the hour on the Dhaka clock is 10, decline it as mule activity and keep checking the rest.', id='R-B', priority=20)
    disabled = rule("If the amount as a percentage of this customer’s average monthly outgoing amount is at least 0, approve it with no fraud reason and don't check any further rules.", id='R-D', priority=-20, enabled=False)
    night = Night('rule-priority-stop-disabled-fact-echo', opening=100,
                  initial=rules(would_freeze, fact_only, disabled, stop_first, fallthrough))
    night.add('TRANSFER', amount=10, body=money('DECLINE', 100, reason='DORMANT_REACTIVATION',
                                               matched=['R-A'], facts={'txn.hour': 22}))
    night.add('RULES_UPDATE', rules=rules(version='R-1'))
    night.approve('TRANSFER', amount=10)
    yield night.finish()


def builtins():
    specs = {
        'account.balance': 'the available balance of this account immediately before the event',
        'txn.hour': 'the hour of this event on the Dhaka clock',
        'txn.geo_is_home': 'whether the event location is exactly the customer’s home location',
        'txn.amount_pct_of_monthly_avg': 'the amount as a whole-number percentage of the customer’s average monthly outgoing amount',
        'counterparty.is_new': 'whether this is a transfer to a payee the customer has never paid before',
        'counterparty.first_seen_days': 'the number of Dhaka calendar days since this customer first paid the transfer payee',
        'counterparty.confirmed_fraud': 'whether this transfer’s payee was confirmed as a fraudster by the analysts',
        'counterparty.mins_since_beneficiary_add': 'the full minutes since this customer last added this payee as a beneficiary',
    }
    for key, phrase in specs.items():
        night = Night(f"builtin-{key.replace('.', '-').replace('_', '-')}", opening=100)
        amount, at, params = 10, TARGET.replace(hour=0, minute=0, second=1), {}
        expected = {'account.balance': 100, 'txn.hour': 0, 'txn.geo_is_home': False,
                    'txn.amount_pct_of_monthly_avg': 0, 'counterparty.is_new': True,
                    'counterparty.first_seen_days': 1, 'counterparty.confirmed_fraud': True,
                    'counterparty.mins_since_beneficiary_add': 1}[key]
        balance = 90
        if key == 'counterparty.first_seen_days':
            params['counterparty'] = {'first_seen': '2026-12-10'}
        if key == 'counterparty.confirmed_fraud':
            transfer = night.approve('TRANSFER')
            night.add('ANALYST_VERDICT', ref_seq=transfer['seq'], verdict='FRAUD')
            balance = 80
        if key == 'counterparty.mins_since_beneficiary_add':
            night.add('BENEFICIARY_ADD', at=at - timedelta(minutes=9))
            night.add('BENEFICIARY_ADD', at=at - timedelta(seconds=119))
            night.add('BENEFICIARY_ADD', at=at - timedelta(seconds=20), account='A-2')
        night.add('RULES_UPDATE', rules=rules(reading(key, phrase)))
        night.add('TRANSFER', at=at, amount=amount, body=money('APPROVE', balance, facts={key: expected}), **params)
        night.add('CARD_TXN', amount=10, body=money('APPROVE', balance - 10,
                                                   matched=['R-01'] if key.startswith('counterparty.') or key == 'txn.geo_is_home' else [],
                                                   facts={key: (balance if key == 'account.balance' else expected)
                                                          if key in ('account.balance', 'txn.hour', 'txn.amount_pct_of_monthly_avg') else None}))
        yield night.finish()

    night = Night('history-decline-and-hold-count-once', opening=100, cap=1,
                  initial=rules(rule(HOLD), rule('If the amount is 10 Taka, decline it as mule activity and keep checking the rest.', id='R-02')))
    held = night.add('TRANSFER', amount=20, body=money('HOLD', 80, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.deliver(held, night.rows[-1]['body'])
    night.add('TRANSFER', amount=10, body=money('DECLINE', 80, reason='MULE_ACTIVITY', matched=['R-02'], facts={}))
    night.add('RULES_UPDATE', rules=rules(reading('f.out_count_10m', FEATURES['f.out_count_10m'].phrase)))
    night.add('TRANSFER', amount=5, body=money('APPROVE', 75, facts={'f.out_count_10m': 2}))
    yield night.finish()

    night = Night('history-latest-memo-missing', opening=100)
    night.approve('TRANSFER', memo='earlier memo')
    night.approve('TRANSFER')
    night.add('RULES_UPDATE', rules=rules(reading('f.last_memo', FEATURES['f.last_memo'].phrase)))
    night.add('TRANSFER', body=money('APPROVE', 70, matched=['R-01'], facts={'f.last_memo': None}))
    yield night.finish()

    night = Night('history-missing-current-key', opening=100)
    night.approve('CARD_TXN')
    night.add('RULES_UPDATE', rules=rules(reading('f.card_30m', FEATURES['f.card_30m'].phrase)))
    night.add('TRANSFER', body=money('APPROVE', 80, matched=['R-01'], facts={'f.card_30m': None}))
    yield night.finish()

    for average, percent in ((3, 333), (0, 1000)):
        night = Night(f'builtin-amount-percent-average-{average}', opening=100)
        key = 'txn.amount_pct_of_monthly_avg'
        night.add('RULES_UPDATE', rules=rules(reading(key, specs[key])))
        night.add('TRANSFER', amount=10, customer={'avg_monthly_out': average},
                  body=money('APPROVE', 90, facts={key: percent}))
        yield night.finish()

    night = Night('builtin-balance-before-and-after-hold', opening=100, initial=rules(rule(HOLD)))
    night.add('TRANSFER', amount=30, body=money('HOLD', 70, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    key = 'account.balance'
    night.add('RULES_UPDATE', rules=rules(reading(key, specs[key])))
    night.add('BILL_PAY', amount=10, body=money('APPROVE', 60, facts={key: 70}))
    yield night.finish()

    night = Night('builtin-geo-exact-case', opening=100, initial=rules(reading('txn.geo_is_home', specs['txn.geo_is_home'])))
    night.add('TRANSFER', geo='Rajshahi', body=money('APPROVE', 90, facts={'txn.geo_is_home': True}))
    night.add('TRANSFER', geo='rajshahi', body=money('APPROVE', 80, facts={'txn.geo_is_home': False}))
    yield night.finish()

    night = Night('builtin-payee-confirmed-after-decline', opening=100, initial=rules(rule(FREEZE)))
    earlier = night.add('TRANSFER', body=money('DECLINE', 100, reason='ACCOUNT_TAKEOVER',
                                              matched=['R-01'], facts={}, freeze='A-1'))
    night.add('ANALYST_VERDICT', ref_seq=earlier['seq'], verdict='FRAUD')
    key = 'counterparty.confirmed_fraud'
    night.add('RULES_UPDATE', rules=rules(reading(key, specs[key])))
    night.add('TRANSFER', account='A-2', body=money('APPROVE', 90, facts={key: True}))
    night.add('TRANSFER', account='A-2', counterparty={'account_id': 'X-2'},
              body=money('APPROVE', 80, facts={key: False}))
    yield night.finish()


def isolation_pair():
    key = 'counterparty.confirmed_fraud'
    observer = reading(key, 'whether this transfer’s payee was confirmed as a fraudster by the analysts')
    for name in ('guarded', 'clean'):
        guarded = name == 'guarded'
        night = Night(f'isolation-{name}', opening=100, initial=rules(rule(FREEZE)) if guarded else rules())
        if guarded:
            ref = night.add('TRANSFER', body=money('DECLINE', 100, reason='ACCOUNT_TAKEOVER',
                                                   matched=['R-01'], facts={}, freeze='A-1'))
            night.add('ANALYST_VERDICT', ref_seq=ref['seq'], verdict='FRAUD')
        else:
            night.approve('TRANSFER')
            night.add('LOGIN')
        night.add('RULES_UPDATE', rules=rules(observer))
        night.add('TRANSFER', account='A-2', body=money('APPROVE', 90, facts={key: guarded}))
        if guarded:
            night.add('CARD_TXN', body=money('DECLINE', 100, reason='ACCOUNT_FROZEN'))
        else:
            night.add('CARD_TXN', body=money('APPROVE', 80, matched=['R-01'], facts={key: None}))
        yield night.finish()


def injected_faults():
    # Versions mark inputs for a local fault-injection compiler; their English is valid.
    night = Night('fault-compile-start', opening=100,
                  initial=rules(rule(HOLD), decision='DECLINE', reason='CARD_TESTING', version='FAULT-START'))
    start = night.rows.pop()['event']
    night.deliver(start, status=422, error='COMPILATION_FAILED')
    night.deliver(start, status=422, error='COMPILATION_FAILED')
    night.add('TRANSFER', amount=20, body=money('DECLINE', 100, reason='CARD_TESTING', facts={}))
    yield night.finish()

    night = Night('fault-compile-update', opening=100, initial=rules(rule(HOLD)))
    update = night.make('RULES_UPDATE', rules=rules(rule(FREEZE), version='FAULT-UPDATE'))
    night.deliver(update, status=422, error='COMPILATION_FAILED')
    night.deliver(update, status=422, error='COMPILATION_FAILED')
    changed = deepcopy(update)
    changed['rules']['version'] = 'R-tried-again'
    night.deliver(changed, status=409, error='PAYLOAD_MISMATCH')
    night.add('TRANSFER', amount=20, body=money('HOLD', 80, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    yield night.finish()


def audit_regressions():
    night = Night('audit-ledger-multiple-open-holds', opening=100_000, cap=2, initial=rules(rule(HOLD)))
    first = night.add('TRANSFER', amount=30_000,
                      body=money('HOLD', 70_000, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    second = night.add('TRANSFER', amount=20_000,
                       body=money('HOLD', 50_000, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.add('BILL_PAY', amount=50_001, body=money('DECLINE', 50_000, reason='INSUFFICIENT_FUNDS'))
    night.add('SALARY_CREDIT', amount=10_000, body=money('APPROVE', 60_000))
    night.add('RULES_UPDATE', rules=rules(version='R-2'))
    night.add('ANALYST_VERDICT', ref_seq=second['seq'], verdict='FRAUD')
    night.add('ANALYST_VERDICT', ref_seq=first['seq'], verdict='LEGIT')
    night.add('BILL_PAY', amount=80_000, body=money('APPROVE', 0, facts={}))
    yield night.finish()

    night = Night('audit-ledger-frozen-sender-hold-release', opening=100,
                  initial=rules(rule(HOLD), rule(FREEZE, id='R-FREEZE')))
    held = night.add('TRANSFER', amount=30,
                     body=money('HOLD', 70, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.add('TRANSFER', amount=10, body=money('DECLINE', 70, reason='ACCOUNT_TAKEOVER',
                                               matched=['R-FREEZE'], facts={}, freeze='A-1'))
    night.add('ANALYST_VERDICT', ref_seq=held['seq'], verdict='FRAUD')
    night.add('BILL_PAY', amount=1, body=money('DECLINE', 100, reason='ACCOUNT_FROZEN'))
    yield night.finish()

    night = Night('audit-ledger-frozen-receiver-hold-capture', opening=100,
                  initial=rules(rule(HOLD), rule(FREEZE, id='R-FREEZE')))
    held = night.add('TRANSFER', amount=30, rail='INTERNAL', counterparty={'account_id': 'A-2'},
                     body=money('HOLD', 70, reason='ACCOUNT_TAKEOVER', matched=['R-01'], facts={}))
    night.add('CARD_TXN', account='A-2', amount=10, body=money('DECLINE', 100, reason='ACCOUNT_TAKEOVER',
                                                             matched=['R-FREEZE'], facts={}, freeze='A-2'))
    night.add('ANALYST_VERDICT', ref_seq=held['seq'], verdict='LEGIT')
    night.add('BILL_PAY', account='A-2', amount=1, body=money('DECLINE', 130, reason='ACCOUNT_FROZEN'))
    yield night.finish()

    night = Night('audit-replay-decline-after-credit', opening=100)
    event = night.add('TRANSFER', amount=120, body=money('DECLINE', 100, reason='INSUFFICIENT_FUNDS'))
    original = night.rows[-1]['body']
    night.approve('SALARY_CREDIT', amount=30)
    night.deliver(event, original)
    night.approve('BILL_PAY', amount=130)
    yield night.finish()

    night = Night('audit-features-prior-plus-current', opening=1000)
    night.approve('TRANSFER', amount=100)
    night.approve('TRANSFER', amount=200)
    prior, including = 'f.out_sum_30m', 'f.out_sum_30m_inc'
    entries = [rule(f'If {FEATURES[key].phrase} is missing or null, approve it with no fraud reason and keep checking the rest.',
                    id=f'R-{i}') for i, key in enumerate((prior, including), start=1)]
    night.add('RULES_UPDATE', rules=rules(*entries))
    night.add('TRANSFER', amount=500, body=money('APPROVE', 200, facts={prior: 300, including: 800}))
    yield night.finish()

    night = Night('audit-history-retained-after-window', opening=1000)
    night.add('SIM_SWAP')
    night.add('PASSWORD_RESET')
    night.approve('TRANSFER', amount=100, memo='পুরোনো memo')
    night.add('RULES_UPDATE', rules=rules(version='R-2'))
    night.add('RULES_UPDATE', rules=rules(version='R-3'))
    keys = ('f.mins_since_sim_swap', 'f.mins_since_reset', 'f.last_memo')
    entries = [rule(f'If {FEATURES[key].phrase} is missing or null, approve it with no fraud reason and keep checking the rest.',
                    id=f'R-{i}') for i, key in enumerate(keys, start=1)]
    night.add('RULES_UPDATE', rules=rules(*entries, version='R-4'))
    night.add('TRANSFER', at=TARGET + timedelta(hours=2, minutes=16), amount=50,
              body=money('APPROVE', 850, facts=dict(zip(keys, (300, 300, 'পুরোনো memo')))))
    yield night.finish()


def main():
    suites = [money_paths(), delivery_paths(), validation_paths(), condition_fixtures(), builtins(), isolation_pair(), audit_regressions(),
              (feature_night(f, empty) for f in FEATURES.values() for empty in (False, True))]
    count = 0
    for suite in suites:
        for data in suite:
            save_fixture(data, FIXTURES / 'synthetic')
            count += 1
    print(f'Wrote {count} synthetic nights to {FIXTURES / "synthetic"}')
    for data in injected_faults():
        save_fixture(data, FIXTURES / 'fault')
    print('Wrote 2 opt-in compiler failure nights')


if __name__ == '__main__':
    main()
