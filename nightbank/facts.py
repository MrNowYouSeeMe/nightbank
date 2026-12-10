from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .contract import MONEY_OUT, Event, get_path

ACCOUNT, CUSTOMER, CARD, DEVICE, PAYEE = ('account_id', 'customer.id', 'card_id',
                                         'device_id', 'counterparty.account_id')
LOGIN = frozenset({'LOGIN'})
TRANSFER = frozenset({'TRANSFER'})
CASH = frozenset({'MFS_CASHOUT'})
CARDS = frozenset({'CARD_TXN'})


@dataclass(frozen=True, slots=True)
class Feature:
    key: str
    kinds: frozenset[str]
    op: str
    minutes: int | None = None
    value: str = 'amount'
    current: bool = False
    condition: str = ''


FEATURES = {
    'f.agents_90m': Feature(ACCOUNT, CASH, 'distinct', 90, 'agent_id', True),
    'f.bills_20m': Feature(ACCOUNT, frozenset({'BILL_PAY'}), 'count', 20),
    'f.card_max_120m': Feature(CARD, CARDS, 'max', 120, current=True),
    'f.card_max_30m': Feature(CARD, CARDS, 'max', 30),
    'f.cash_count_60m': Feature(CUSTOMER, CASH, 'count', 60),
    'f.cash_max_45m': Feature(ACCOUNT, CASH, 'max', 45),
    'f.cashouts_10m': Feature(ACCOUNT, CASH, 'count', 10),
    'f.cp_senders_30m': Feature(PAYEE, TRANSFER, 'distinct', 30, ACCOUNT, True),
    'f.cust_amt_60m': Feature(CUSTOMER, TRANSFER | LOGIN, 'sum', 60),
    'f.dev_big_60m': Feature(DEVICE, TRANSFER | CASH, 'count', 60, condition='large'),
    'f.dev_fail_30m': Feature(DEVICE, LOGIN, 'count', 30, condition='failed'),
    'f.dev_people_60m': Feature(DEVICE, LOGIN | TRANSFER, 'distinct', 60, CUSTOMER),
    'f.devices_60m': Feature(CUSTOMER, LOGIN, 'distinct', 60, DEVICE),
    'f.failed_25m': Feature(CUSTOMER, LOGIN, 'count', 25, condition='failed'),
    'f.last_memo': Feature(ACCOUNT, TRANSFER, 'latest', value='memo'),
    'f.last_out_memo': Feature(ACCOUNT, TRANSFER | CASH, 'latest', value='memo'),
    'f.last_reset_method': Feature(CUSTOMER, frozenset({'PASSWORD_RESET'}), 'latest', value='method'),
    'f.mins_since_device_change': Feature(CUSTOMER, frozenset({'DEVICE_CHANGE'}), 'minutes_since'),
    'f.mins_since_fail': Feature(CUSTOMER, LOGIN, 'minutes_since', condition='failed'),
    'f.mins_since_login': Feature(CUSTOMER, LOGIN, 'minutes_since', condition='success'),
    'f.mins_since_out': Feature(ACCOUNT, MONEY_OUT, 'minutes_since'),
    'f.mins_since_reset': Feature(CUSTOMER, frozenset({'PASSWORD_RESET'}), 'minutes_since'),
    'f.mins_since_sim_swap': Feature(CUSTOMER, frozenset({'SIM_SWAP'}), 'minutes_since'),
    'f.new_device': Feature(CUSTOMER, frozenset({'DEVICE_CHANGE'}), 'latest', value='new_device_id'),
    'f.out_cnt_60m': Feature(ACCOUNT, MONEY_OUT, 'count', 60),
    'f.out_new_sum_90m': Feature(ACCOUNT, TRANSFER, 'sum', 90, condition='new_payee'),
    'f.out_sum_30m_inc': Feature(ACCOUNT, MONEY_OUT, 'sum', 30, current=True),
    'f.payers_60m': Feature(PAYEE, TRANSFER, 'distinct', 60, ACCOUNT),
    'f.senders_15m': Feature(PAYEE, TRANSFER, 'distinct', 15, ACCOUNT, True),
    'f.senders_to_cp_60m': Feature(PAYEE, TRANSFER, 'distinct', 60, ACCOUNT, True),
    'f.small_card_10m': Feature(CARD, CARDS, 'count', 10, condition='small'),
    'f.tr_max_60m': Feature(ACCOUNT, TRANSFER, 'max', 60),
    **{name: Feature(CARD, CARDS, 'count', minutes) for name, minutes in (
        ('f.card_30m', 30), ('f.card_cnt_5m', 5), ('f.card_count_10m', 10), ('f.card_txn_15m', 15),
    )},
    **{f'f.failed_logins_{n}m': Feature(CUSTOMER, LOGIN, 'count', n, condition='failed') for n in (20, 30, 45, 60)},
    **{f'f.out_count_{n}m': Feature(ACCOUNT, MONEY_OUT, 'count', n) for n in (10, 15, 20, 25, 30)},
    **{f'f.out_sum_{n}m': Feature(ACCOUNT, MONEY_OUT, 'sum', n) for n in (15, 30, 60, 90)},
}

BUILT_INS = frozenset({'account.balance', 'txn.hour', 'txn.geo_is_home', 'txn.amount_pct_of_monthly_avg',
                      'counterparty.is_new', 'counterparty.first_seen_days', 'counterparty.confirmed_fraud',
                      'counterparty.mins_since_beneficiary_add'})
EVENT_PATHS = frozenset({
    'type', 'amount', 'account_id', 'customer.id', 'customer.segment', 'customer.age_band',
    'customer.account_age_days', 'customer.last_active_days', 'customer.avg_monthly_out', 'customer.home_geo',
    'geo', 'device_id', 'rail', 'memo', 'counterparty.account_id', 'counterparty.bank', 'counterparty.name',
    'counterparty.first_seen', 'agent_id', 'card_id', 'merchant.id', 'merchant.category', 'merchant.country',
    'entry_mode', 'biller_category', 'source', 'source_country', 'success', 'old_device_id', 'new_device_id',
    'method', 'beneficiary.account_id', 'beneficiary.bank', 'beneficiary.name', 'ref_seq', 'verdict',
})
RESPONSE_FACTS = BUILT_INS | FEATURES.keys()
KNOWN_FACTS = RESPONSE_FACTS | {'event.' + path for path in EVENT_PATHS}
UNKNOWN = '__unknown_fact__'
JOIN_KEYS = (ACCOUNT, CUSTOMER, DEVICE, CARD, PAYEE)


def qualifies(event: Event, feature: Feature) -> bool:
    if event.kind not in feature.kinds:
        return False
    data = event.data
    match feature.condition:
        case 'failed':
            return data.get('success') is False
        case 'success':
            return data.get('success') is True
        case 'new_payee':
            return get_path(data, 'counterparty.first_seen') is None
        case 'large':
            return data['amount'] >= 10000
        case 'small':
            return data['amount'] <= 100
        case _:
            return True


class History:
    def __init__(self) -> None:
        self.by_seq: dict[int, Event] = {}
        self.indices: dict[tuple[str, str], list[Event]] = defaultdict(list)
        self.beneficiaries: dict[tuple[str, str], Event] = {}

    def add(self, event: Event) -> None:
        self.by_seq[event.seq] = event
        for key in JOIN_KEYS:
            value = get_path(event.data, key)
            if value is not None:
                self.indices[key, value].append(event)
        if event.kind == 'BENEFICIARY_ADD':
            self.beneficiaries[event.data['customer']['id'], event.data['beneficiary']['account_id']] = event

    def feature(self, event: Event, spec: Feature) -> Any:
        value = get_path(event.data, spec.key)
        if value is None:
            return None
        window = timedelta(minutes=spec.minutes) if spec.minutes is not None else None
        previous = self.indices.get((spec.key, value), [])

        def matching():
            if spec.current and qualifies(event, spec):
                yield event
            for past in reversed(previous):
                if window is not None and event.ts - past.ts > window:
                    break
                if past.ts <= event.ts and qualifies(past, spec):
                    yield past

        matches = matching()
        if spec.op == 'count':
            return sum(1 for _ in matches)
        if spec.op in {'minutes_since', 'latest'}:
            last = next(matches, None)
            if last is None:
                return None
            if spec.op == 'minutes_since':
                return int((event.ts - last.ts).total_seconds() // 60)
            return get_path(last.data, spec.value)
        items = (item for past in matches if (item := get_path(past.data, spec.value)) is not None)
        if spec.op == 'sum':
            return sum(items)
        if spec.op == 'max':
            return max(items, default=None)
        return len({(type(item), item) for item in items})

    def fact(self, name: str, event: Event, available: int, confirmed: set[str]) -> Any:
        if name in FEATURES:
            return self.feature(event, FEATURES[name])
        if name.startswith('event.') and name[6:] in EVENT_PATHS:
            return get_path(event.data, name[6:])
        data = event.data
        match name:
            case 'account.balance':
                return available
            case 'txn.hour':
                return event.ts.hour
            case 'txn.geo_is_home':
                return data['geo'] == data['customer']['home_geo'] if 'geo' in data else None
            case 'txn.amount_pct_of_monthly_avg':
                return data['amount'] * 100 // max(1, data['customer']['avg_monthly_out'])
        if event.kind != 'TRANSFER':
            return None
        payee = data['counterparty']
        match name:
            case 'counterparty.is_new':
                return payee['first_seen'] is None
            case 'counterparty.first_seen_days':
                value = payee['first_seen']
                return (event.ts.date() - date.fromisoformat(value)).days if value is not None else None
            case 'counterparty.confirmed_fraud':
                return payee['account_id'] in confirmed
            case 'counterparty.mins_since_beneficiary_add':
                last = self.beneficiaries.get((data['customer']['id'], payee['account_id']))
                return int((event.ts - last.ts).total_seconds() // 60) if last else None
            case _:
                return None
