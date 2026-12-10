import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

MONEY_IN = frozenset({'SALARY_CREDIT', 'REMITTANCE_IN'})
MONEY_OUT = frozenset({'TRANSFER', 'MFS_CASHOUT', 'CARD_TXN', 'BILL_PAY'})
MONEY = MONEY_IN | MONEY_OUT
DECISIONS = frozenset({'APPROVE', 'HOLD', 'DECLINE'})
REASONS = frozenset({'NONE', 'ACCOUNT_TAKEOVER', 'MULE_ACTIVITY', 'SOCIAL_ENGINEERING_SCAM',
                     'CARD_TESTING', 'DORMANT_REACTIVATION'})
TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00', re.ASCII)
DATE = re.compile(r'\d{4}-\d{2}-\d{2}', re.ASCII)


class Rejected(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def strict_json(text: bytes | str) -> Any:
    def reject_constant(value: str) -> None:
        raise ValueError(f'Invalid JSON constant: {value}')

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate object key')
            result[key] = value
        return result

    return json.loads(text.decode('utf-8') if isinstance(text, bytes) else text,
                      parse_constant=reject_constant, object_pairs_hook=unique_object)


def get_path(obj: dict[str, Any], path: str) -> Any:
    value: Any = obj
    for part in path.split('.'):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def require(data: dict[str, Any], key: str, kind: type, *, nullable: bool = False) -> Any:
    if key not in data or (data[key] is None and not nullable):
        raise Rejected('MISSING_FIELD')
    value = data[key]
    if value is None and nullable:
        return value
    if type(value) is not kind:
        raise Rejected('INVALID_FIELD')
    return value


def quantity(data: dict[str, Any], key: str, minimum: int = 0) -> int:
    number = require(data, key, int)
    if number < minimum:
        raise Rejected('INVALID_FIELD')
    return number


def choice(data: dict[str, Any], key: str, options: frozenset[str] | set[str]) -> str:
    name = require(data, key, str)
    if name not in options:
        raise Rejected('INVALID_FIELD')
    return name


def timestamp(data: dict[str, Any], key: str) -> datetime:
    value = require(data, key, str)
    if not TIMESTAMP.fullmatch(value):
        raise Rejected('INVALID_FIELD')
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise Rejected('INVALID_FIELD') from exc


def strings(obj: dict[str, Any], *keys: str) -> dict[str, str]:
    return {key: require(obj, key, str) for key in keys}


def customer(data: dict[str, Any]) -> dict[str, Any]:
    obj = require(data, 'customer', dict)
    profile: dict[str, Any] = strings(obj, 'id', 'home_geo')
    profile['segment'] = choice(obj, 'segment', {'STUDENT', 'SALARIED', 'BUSINESS', 'ELDERLY', 'EXPAT_FAMILY', 'GENERAL'})
    profile['age_band'] = choice(obj, 'age_band', {'18-25', '26-35', '36-45', '46-59', '60+'})
    for key in ('account_age_days', 'last_active_days', 'avg_monthly_out'):
        profile[key] = quantity(obj, key)
    return profile


def ruleset(obj: dict[str, Any]) -> dict[str, Any]:
    default = require(obj, 'default', dict)
    entries = require(obj, 'rules', list)
    config = {'version': require(obj, 'version', str), 'default': {
        'decision': choice(default, 'decision', DECISIONS), 'reason': choice(default, 'reason', REASONS),
    }, 'rules': []}
    ids = set()
    for entry in entries:
        if type(entry) is not dict:
            raise Rejected('INVALID_FIELD')
        rule = strings(entry, 'id', 'text')
        rule.update(priority=require(entry, 'priority', int), enabled=require(entry, 'enabled', bool))
        if rule['id'] in ids:
            raise Rejected('INVALID_FIELD')
        ids.add(rule['id'])
        config['rules'].append(rule)
    return config


def start_config(obj: dict[str, Any]) -> dict[str, Any]:
    start, end = timestamp(obj, 'night_start'), timestamp(obj, 'night_end')
    if start > end:
        raise Rejected('INVALID_FIELD')
    owners, ids, accounts = set(), set(), []
    for entry in require(obj, 'accounts', list):
        if type(entry) is not dict:
            raise Rejected('INVALID_FIELD')
        row: dict[str, Any] = strings(entry, 'account_id', 'customer_id')
        row['balance'] = quantity(entry, 'balance')
        if row['account_id'] in ids or row['customer_id'] in owners:
            raise Rejected('INVALID_FIELD')
        ids.add(row['account_id'])
        owners.add(row['customer_id'])
        accounts.append(row)
    return {'night_start': start.isoformat(), 'night_end': end.isoformat(), 'accounts': accounts,
            'hold_capacity_per_hour': quantity(obj, 'hold_capacity_per_hour'),
            'gap_timeout_ms': quantity(obj, 'gap_timeout_ms', 1), 'rules': ruleset(require(obj, 'rules', dict))}


TYPE_FIELDS = {
    'ANALYST_VERDICT': (), 'BENEFICIARY_ADD': (), 'BILL_PAY': ('biller_category',),
    'CARD_TXN': ('card_id',), 'DEVICE_CHANGE': ('old_device_id', 'new_device_id'),
    'LOGIN': ('device_id', 'geo'), 'MFS_CASHOUT': ('agent_id', 'geo'),
    'PASSWORD_RESET': ('device_id', 'method'), 'REMITTANCE_IN': ('source_country',),
    'RULES_UPDATE': (), 'SALARY_CREDIT': ('source',), 'SESSION_START': (),
    'SESSION_END': (), 'SIM_SWAP': (), 'TRANSFER': ('device_id', 'geo'),
}


@dataclass(frozen=True, slots=True)
class Event:
    session: str
    seq: int
    kind: str
    ts: datetime
    data: dict[str, Any]
    fingerprint: str


def read_event(raw: bytes) -> Event:
    try:
        obj = strict_json(raw)
    except (ValueError, RecursionError) as exc:
        raise Rejected('MALFORMED_JSON') from exc
    if type(obj) is not dict:
        raise Rejected('MALFORMED_JSON')
    session = require(obj, 'session_id', str)
    seq = quantity(obj, 'seq', 1)
    kind = require(obj, 'type', str)
    ts, received_at = timestamp(obj, 'ts'), timestamp(obj, 'received_at')
    if kind not in TYPE_FIELDS:
        raise Rejected('UNKNOWN_TYPE')
    if received_at < ts:
        raise Rejected('INVALID_FIELD')

    data: dict[str, Any] = {'type': kind, **strings(obj, *TYPE_FIELDS[kind])}
    if kind in MONEY | {'LOGIN', 'SIM_SWAP', 'PASSWORD_RESET', 'DEVICE_CHANGE', 'BENEFICIARY_ADD'}:
        data['customer'] = customer(obj)
    if kind in MONEY:
        data['account_id'] = require(obj, 'account_id', str)
        data['amount'] = quantity(obj, 'amount', 1)
    if kind in {'TRANSFER', 'MFS_CASHOUT'} and 'memo' in obj:
        data['memo'] = require(obj, 'memo', str, nullable=True)
    if kind == 'TRANSFER':
        cp = require(obj, 'counterparty', dict)
        first_seen = require(cp, 'first_seen', str, nullable=True)
        if first_seen is not None:
            try:
                if not DATE.fullmatch(first_seen):
                    raise ValueError('Invalid date shape')
                date.fromisoformat(first_seen)
            except ValueError as exc:
                raise Rejected('INVALID_FIELD') from exc
        data['counterparty'] = {**strings(cp, 'account_id', 'bank', 'name'), 'first_seen': first_seen}
        data['rail'] = choice(obj, 'rail', {'NPSB', 'BEFTN', 'RTGS', 'INTERNAL'})
    elif kind == 'CARD_TXN':
        data['merchant'] = strings(require(obj, 'merchant', dict), 'id', 'category', 'country')
        data['entry_mode'] = choice(obj, 'entry_mode', {'ONLINE', 'POS'})
    elif kind == 'BENEFICIARY_ADD':
        data['beneficiary'] = strings(require(obj, 'beneficiary', dict), 'account_id', 'bank', 'name')
    elif kind == 'LOGIN':
        data['success'] = require(obj, 'success', bool)
    elif kind == 'ANALYST_VERDICT':
        data['ref_seq'] = quantity(obj, 'ref_seq', 1)
        data['verdict'] = choice(obj, 'verdict', {'FRAUD', 'LEGIT'})
    elif kind == 'SESSION_START':
        data['config'] = start_config(require(obj, 'config', dict))
    elif kind == 'RULES_UPDATE':
        data['rules'] = ruleset(require(obj, 'rules', dict))
    payload = {key: value for key, value in obj.items() if key != 'received_at'}
    fingerprint = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(',', ':'))
    return Event(session, seq, kind, ts, data, fingerprint)
