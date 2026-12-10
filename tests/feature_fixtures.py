from dataclasses import dataclass
from datetime import datetime, timedelta

from night_fixture import IN, OUT, Night, money, rule, rules


@dataclass(frozen=True)
class Feature:
    name: str
    phrase: str
    key: str
    types: tuple[str, ...]
    op: str
    window: int | None = None
    value: str = 'amount'
    include: bool = False
    filter: str = ''


OUT_TYPES = ('TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY')
OUT_WORDS = 'outgoing payments (transfers, MFS cash-outs, card payments or bill payments)'
ACCOUNT, CUSTOMER, CARD, DEVICE, PAYEE = ('account_id', 'customer.id', 'card_id',
                                         'device_id', 'counterparty.account_id')


def feature_table():
    out_counts = [Feature(f'f.out_count_{n}m',
                          f'the number of {OUT_WORDS} from the same account in the {n} minutes before this event',
                          ACCOUNT, OUT_TYPES, 'count', n) for n in (10, 15, 20, 25, 30)]
    out_sums = [Feature(f'f.out_sum_{n}m',
                        f'the sum of amounts of {OUT_WORDS} from the same account in the {n} minutes before this event',
                        ACCOUNT, OUT_TYPES, 'sum', n) for n in (15, 30, 60, 90)]
    failed = [Feature(f'f.failed_logins_{n}m',
                      f'the number of failed logins by this customer in the {n} minutes before this event',
                      CUSTOMER, ('LOGIN',), 'count', n, filter='failed') for n in (20, 30, 45, 60)]
    return [
        Feature('f.agents_90m', 'the number of distinct agents for MFS cash-outs from the same account in the 90 minutes before this event, including this event if it qualifies', ACCOUNT, ('MFS_CASHOUT',), 'distinct', 90, 'agent_id', True),
        Feature('f.bills_20m', 'the number of earlier bill payments from the same account in the 20 minutes before this event', ACCOUNT, ('BILL_PAY',), 'count', 20),
        *[Feature(name, f'the number of earlier card payments on the same card in the {n} minutes before this event', CARD, ('CARD_TXN',), 'count', n) for name, n in [('f.card_30m', 30), ('f.card_cnt_5m', 5), ('f.card_count_10m', 10), ('f.card_txn_15m', 15)]],
        Feature('f.card_max_120m', 'the largest card payment amount on the same card in the 120 minutes before this event, including this event if it qualifies', CARD, ('CARD_TXN',), 'max', 120, include=True),
        Feature('f.card_max_30m', 'the largest earlier card payment amount on the same card in the 30 minutes before this event', CARD, ('CARD_TXN',), 'max', 30),
        Feature('f.cash_count_60m', 'the number of earlier MFS cash-outs by this customer in the 60 minutes before this event', CUSTOMER, ('MFS_CASHOUT',), 'count', 60),
        Feature('f.cash_max_45m', 'the largest earlier MFS cash-out amount from the same account in the 45 minutes before this event', ACCOUNT, ('MFS_CASHOUT',), 'max', 45),
        Feature('f.cashouts_10m', 'the number of earlier MFS cash-outs from the same account in the 10 minutes before this event', ACCOUNT, ('MFS_CASHOUT',), 'count', 10),
        Feature('f.cp_senders_30m', 'the number of distinct sending accounts for transfers to this payee account in the 30 minutes before this event, including this event if it qualifies', PAYEE, ('TRANSFER',), 'distinct', 30, ACCOUNT, True),
        Feature('f.cust_amt_60m', 'the sum of amounts of earlier transfers or logins by this customer in the 60 minutes before this event, skipping events without an amount', CUSTOMER, ('TRANSFER', 'LOGIN'), 'sum', 60),
        Feature('f.dev_big_60m', 'the number of earlier transfers or MFS cash-outs on the same device with an amount of 10000 Taka or more in the 60 minutes before this event', DEVICE, ('TRANSFER', 'MFS_CASHOUT'), 'count', 60, filter='big'),
        Feature('f.dev_fail_30m', 'the number of earlier failed logins on the same device in the 30 minutes before this event', DEVICE, ('LOGIN',), 'count', 30, filter='failed'),
        Feature('f.dev_people_60m', 'the number of distinct customers with earlier logins or transfers on the same device in the 60 minutes before this event', DEVICE, ('LOGIN', 'TRANSFER'), 'distinct', 60, CUSTOMER),
        Feature('f.devices_60m', 'the number of distinct devices used for earlier logins by this customer in the 60 minutes before this event', CUSTOMER, ('LOGIN',), 'distinct', 60, DEVICE),
        Feature('f.failed_25m', 'the number of earlier failed logins by this customer in the 25 minutes before this event', CUSTOMER, ('LOGIN',), 'count', 25, filter='failed'),
        *failed,
        Feature('f.last_memo', 'the memo of the latest earlier transfer from the same account', ACCOUNT, ('TRANSFER',), 'latest', value='memo'),
        Feature('f.last_out_memo', 'the memo of the latest earlier transfer or MFS cash-out from the same account', ACCOUNT, ('TRANSFER', 'MFS_CASHOUT'), 'latest', value='memo'),
        Feature('f.last_reset_method', 'the method of this customer’s latest password reset', CUSTOMER, ('PASSWORD_RESET',), 'latest', value='method'),
        Feature('f.mins_since_device_change', 'the full minutes since this customer’s latest device change', CUSTOMER, ('DEVICE_CHANGE',), 'minutes'),
        Feature('f.mins_since_fail', 'the full minutes since this customer’s latest failed login', CUSTOMER, ('LOGIN',), 'minutes', filter='failed'),
        Feature('f.mins_since_login', 'the full minutes since this customer’s latest successful login', CUSTOMER, ('LOGIN',), 'minutes', filter='success'),
        Feature('f.mins_since_out', f'the full minutes since the latest of the {OUT_WORDS} from the same account', ACCOUNT, OUT_TYPES, 'minutes'),
        Feature('f.mins_since_reset', 'the full minutes since this customer’s latest password reset', CUSTOMER, ('PASSWORD_RESET',), 'minutes'),
        Feature('f.mins_since_sim_swap', 'the full minutes since this customer’s latest SIM swap', CUSTOMER, ('SIM_SWAP',), 'minutes'),
        Feature('f.new_device', 'the new device of this customer’s latest device change', CUSTOMER, ('DEVICE_CHANGE',), 'latest', value='new_device_id'),
        Feature('f.out_cnt_60m', f'the number of {OUT_WORDS} from the same account in the 60 minutes before this event', ACCOUNT, OUT_TYPES, 'count', 60),
        *out_counts,
        Feature('f.out_new_sum_90m', 'the sum of amounts of earlier transfers from the same account to payees the customer had never paid before, in the 90 minutes before this event', ACCOUNT, ('TRANSFER',), 'sum', 90, filter='new'),
        Feature('f.out_sum_30m_inc', f'the sum of amounts of {OUT_WORDS} from the same account in the 30 minutes before this event, including this event if it qualifies', ACCOUNT, OUT_TYPES, 'sum', 30, include=True),
        *out_sums,
        Feature('f.payers_60m', 'the number of distinct sending accounts for earlier transfers to this payee account in the 60 minutes before this event', PAYEE, ('TRANSFER',), 'distinct', 60, ACCOUNT),
        Feature('f.senders_15m', 'the number of distinct sending accounts for transfers to this payee account in the 15 minutes before this event, including this event if it qualifies', PAYEE, ('TRANSFER',), 'distinct', 15, ACCOUNT, True),
        Feature('f.senders_to_cp_60m', 'the number of distinct sending accounts for transfers to this payee account in the 60 minutes before this event, including this event if it qualifies', PAYEE, ('TRANSFER',), 'distinct', 60, ACCOUNT, True),
        Feature('f.small_card_10m', 'the number of earlier card payments on the same card with an amount of 100 Taka or less in the 10 minutes before this event', CARD, ('CARD_TXN',), 'count', 10, filter='small'),
        Feature('f.tr_max_60m', 'the largest earlier transfer amount from the same account in the 60 minutes before this event', ACCOUNT, ('TRANSFER',), 'max', 60),
    ]


FEATURES = {f.name: f for f in feature_table()}
TARGET = datetime.fromisoformat('2026-12-11T01:15:00+06:00')


def subject_value(path, number):
    if path in (ACCOUNT, CUSTOMER):
        return {'account': f'A-{number}'}
    if path == PAYEE:
        return {'counterparty': {'account_id': f'X-{number}'}}
    prefixes = {CARD: 'K', DEVICE: 'D', 'agent_id': 'G'}
    return {path: f'{prefixes[path]}-{number}'}


def fixture_event(night, feature, kind, at, *, amount, variant=1, wrong_key=False, wrong_filter=False):
    params = subject_value(feature.key, 3) if wrong_key else {}
    if feature.op == 'distinct':
        params.update(subject_value(feature.value, variant))
    if feature.filter in ('failed', 'success'):
        params['success'] = (feature.filter == 'success') != wrong_filter
    if feature.filter == 'new' and wrong_filter:
        params['counterparty'] = {'first_seen': '2026-12-01'}
    if feature.filter == 'big':
        amount = 9999 if wrong_filter else 10000
    if feature.filter == 'small':
        amount = 101 if wrong_filter else 100
    if feature.op == 'latest':
        params[feature.value] = {'memo': 'পরীক্ষা', 'method': 'CALL_CENTER', 'new_device_id': 'D-new'}[feature.value]
    if kind in OUT:
        night.approve(kind, at=at, amount=amount, **params)
    else:
        night.add(kind, at=at, **params)


def reading(fact, phrase):
    return rule(f'If {phrase} is missing or null, approve it with no fraud reason and keep checking the rest.')


def feature_night(feature, empty=False):
    name = feature.name.removeprefix('f.').replace('_', '-')
    night = Night(f"feature-{name}-{'empty' if empty else 'history'}", opening=250000)
    # The observation rule is installed after the events it will read.
    if not empty:
        kind = feature.types[0]
        if feature.window is not None:
            boundary = TARGET - timedelta(minutes=feature.window)
            fixture_event(night, feature, kind, boundary - timedelta(seconds=1), amount=100)
            fixture_event(night, feature, kind, boundary, amount=20)
            if feature.op == 'distinct':
                fixture_event(night, feature, kind, TARGET - timedelta(seconds=6), amount=30)
            fixture_event(night, feature, kind, TARGET - timedelta(seconds=5), amount=40, variant=2)
            fixture_event(night, feature, kind, TARGET - timedelta(seconds=4), amount=80, wrong_key=True)
            if feature.filter:
                fixture_event(night, feature, kind, TARGET - timedelta(seconds=3), amount=51, wrong_filter=True)
            night.add('LOGIN' if kind != 'LOGIN' else 'SIM_SWAP', at=TARGET - timedelta(seconds=2))
            expected = {'count': 2, 'sum': 60, 'max': 40, 'distinct': 2}[feature.op]
        else:
            fixture_event(night, feature, kind, TARGET - timedelta(seconds=180), amount=20)
            fixture_event(night, feature, feature.types[-1], TARGET - timedelta(seconds=119), amount=40)
            fixture_event(night, feature, kind, TARGET - timedelta(seconds=100), amount=80, wrong_key=True)
            expected = {'minutes': 1, 'latest': {'memo': 'পরীক্ষা', 'method': 'CALL_CENTER',
                                                'new_device_id': 'D-new'}.get(feature.value)}[feature.op]
    else:
        expected = 0 if feature.op in ('count', 'distinct', 'sum') else None

    night.add('RULES_UPDATE', at=TARGET - timedelta(seconds=1),
              rules=rules(reading(feature.name, feature.phrase), version='R-2'))
    kind = feature.types[0] if feature.types[0] in OUT else 'TRANSFER'
    params = {}
    if feature.include:
        if feature.op == 'distinct':
            params.update(subject_value(feature.value, 3))
            expected += 1
        if feature.op == 'sum':
            expected += 60
        if feature.op == 'max':
            expected = 60
    account = params.pop('account', 'A-1')
    fact = {feature.name: expected}
    night.add(kind, at=TARGET, account=account, amount=60,
              body=money('APPROVE', night.balances[account] - 60,
                         matched=('R-01',) if expected is None else (), facts=fact), **params)
    return night.finish()
