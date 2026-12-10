import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta

from feature_fixtures import FEATURES
from night_fixture import ACK, FIXTURES, IN, OUT
from replay import BUILT_INS, compare, delivery_groups, json_equal, payload_fingerprint

TOP_FIELDS = {'night', 'path', 'waves', 'saved_reference', 'saved_if_answered', 'night_taka', 'deliveries'}
ENVELOPE = {'session_id', 'seq', 'type', 'ts', 'received_at'}
KNOWN_ERRORS = {400: {'MALFORMED_JSON', 'MISSING_FIELD', 'INVALID_FIELD', 'UNKNOWN_TYPE',
                      'UNKNOWN_SESSION', 'UNKNOWN_ACCOUNT'},
                409: {'PAYLOAD_MISMATCH', 'STALE_SEQ'}, 422: {'COMPILATION_FAILED'}}


def get(event, path):
    value = event
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def stamp(event):
    return datetime.fromisoformat(event['ts'])


def feature_value(name, event, history):
    f = FEATURES[name]
    key = get(event, f.key)
    if key is None:
        return None
    t = stamp(event)
    group = []
    for candidate in history + ([event] if f.include else []):
        if candidate['type'] not in f.types or get(candidate, f.key) != key:
            continue
        if f.window is not None and not t - timedelta(minutes=f.window) <= stamp(candidate) <= t:
            continue
        if f.filter == 'failed' and candidate.get('success') is not False:
            continue
        if f.filter == 'success' and candidate.get('success') is not True:
            continue
        if f.filter == 'new' and get(candidate, 'counterparty.first_seen') is not None:
            continue
        if f.filter == 'big' and candidate.get('amount', 0) < 10000:
            continue
        if f.filter == 'small' and candidate.get('amount', 101) > 100:
            continue
        group.append(candidate)
    if f.op == 'count':
        return len(group)
    if f.op == 'minutes':
        return int((t - stamp(group[-1])).total_seconds() // 60) if group else None
    if f.op == 'latest':
        return get(group[-1], f.value) if group else None
    values = [get(past, f.value) for past in group if get(past, f.value) is not None]
    if f.op == 'sum':
        return sum(values)
    if f.op == 'max':
        return max(values, default=None)
    assert f.op == 'distinct'
    return len({(type(value), value) for value in values})


def builtin_value(name, event, history, available, confirmed):
    t = stamp(event)
    if name == 'account.balance':
        return available
    if name == 'txn.hour':
        return t.hour
    if name == 'txn.geo_is_home':
        return event['geo'] == event['customer']['home_geo'] if 'geo' in event else None
    if name == 'txn.amount_pct_of_monthly_avg':
        return event['amount'] * 100 // max(1, event['customer']['avg_monthly_out'])
    if event['type'] != 'TRANSFER':
        return None
    cp = event['counterparty']
    if name == 'counterparty.is_new':
        return cp['first_seen'] is None
    if name == 'counterparty.first_seen_days':
        return (t.date() - date.fromisoformat(cp['first_seen'])).days if cp['first_seen'] else None
    if name == 'counterparty.confirmed_fraud':
        return cp['account_id'] in confirmed
    assert name == 'counterparty.mins_since_beneficiary_add'
    matches = [past for past in history if past['type'] == 'BENEFICIARY_ADD'
               and get(past, 'beneficiary.account_id') == cp['account_id']
               and past['customer']['id'] == event['customer']['id']]
    return int((t - stamp(matches[-1])).total_seconds() // 60) if matches else None


def verify_arrivals(fixture):
    accepted = {}
    previous_max = 0
    for group in delivery_groups(fixture):
        for row in group:
            event, status, body = row['event'], row['status'], row['body']
            assert isinstance(event, dict), 'event must be an object'
            assert set(row) == {'event', 'wave', 'status', 'body'} | ({'block'} if row['wave'] == 'ooo' else set())
            if status != 200:
                assert set(body) == {'error'} and body['error'] in KNOWN_ERRORS[status]
                if body['error'] == 'PAYLOAD_MISMATCH':
                    assert event['seq'] in accepted
                    assert payload_fingerprint(event) != payload_fingerprint(accepted[event['seq']]['event'])
                if body['error'] == 'STALE_SEQ':
                    assert event['seq'] < previous_max and event['seq'] not in accepted
                if status != 422:
                    continue
                assert event['type'] in ('SESSION_START', 'RULES_UPDATE')
            assert ENVELOPE <= event.keys()
            assert isinstance(event['seq'], int) and not isinstance(event['seq'], bool) and event['seq'] > 0
            assert stamp(event) <= datetime.fromisoformat(event['received_at'])
            assert isinstance(event['session_id'], str)
            seq = event['seq']
            if seq in accepted:
                original = accepted[seq]
                assert payload_fingerprint(event) == payload_fingerprint(original['event'])
                assert status == original['status'] and json_equal(body, original['body'])
            else:
                accepted[seq] = row
        previous_max = max(accepted, default=0)
    return [accepted[k] for k in sorted(accepted)]


def verify_state(rows):
    start, end = rows[0]['event'], rows[-1]['event']
    assert start['type'] == 'SESSION_START' and start['seq'] == 1 and end['type'] == 'SESSION_END'
    config = start['config']
    balances = {entry['account_id']: entry['balance'] for entry in config['accounts']}
    owners = {entry['account_id']: entry['customer_id'] for entry in config['accounts']}
    holds, frozen, confirmed, history, events = {}, set(), set(), [], {}
    hour_count = Counter()
    prior_time = None
    counted_facts = 0
    for row in rows:
        e, b = row['event'], row['body']
        kind = e['type']
        when = stamp(e)
        assert e['session_id'] == start['session_id'] and (prior_time is None or when > prior_time)
        prior_time = when
        compare(row['status'], b, row)
        if row['status'] == 422:
            history.append(e)
            events[e['seq']] = e
            continue
        if kind in IN | OUT:
            account, amount = e['account_id'], e['amount']
            assert type(amount) is int and amount > 0 and e['customer']['id'] == owners[account]
            previous = balances[account]
            decision, reasons = b['decision'], b['reason_codes']
            assert decision in ('APPROVE', 'DECLINE', 'HOLD')
            if kind in IN:
                assert decision == 'APPROVE' and reasons == ['NONE'] and b['matched_rules'] == b['actions'] == []
                assert not b.get('facts')
                balances[account] += amount
            else:
                guard = 'ACCOUNT_FROZEN' if account in frozen else 'INSUFFICIENT_FUNDS' if amount > previous else None
                if guard:
                    assert decision == 'DECLINE' and reasons == [guard]
                    assert not b.get('facts') and b['matched_rules'] == b['actions'] == []
                else:
                    assert reasons not in (['ACCOUNT_FROZEN'], ['INSUFFICIENT_FUNDS'])
                for name, actual in b.get('facts', {}).items():
                    expected = (feature_value(name, e, history) if name in FEATURES else
                                builtin_value(name, e, history, previous, confirmed))
                    assert json_equal(actual, expected), f"seq={e['seq']} {name}: fixture {actual!r}, independently calculated {expected!r}"
                    counted_facts += 1
                key = when.date(), when.hour
                if reasons == ['HOLD_CAPACITY_EXCEEDED']:
                    assert hour_count[key] >= config['hold_capacity_per_hour'] and decision == 'APPROVE'
                recipient = get(e, 'counterparty.account_id') if e.get('rail') == 'INTERNAL' else None
                if recipient is not None:
                    assert recipient in balances and recipient != account
                if decision in ('APPROVE', 'HOLD'):
                    assert not guard
                    balances[account] -= amount
                if decision == 'HOLD':
                    hour_count[key] += 1
                    assert hour_count[key] <= config['hold_capacity_per_hour']
                    holds[e['seq']] = (account, amount, recipient)
                if decision == 'APPROVE' and recipient:
                    balances[recipient] += amount
                if b['actions']:
                    assert b['actions'] == [{'type': 'FREEZE', 'account_id': account}] and decision == 'DECLINE'
                    frozen.add(account)
            assert b['balance_after'] == balances[account], f"seq={e['seq']} balance: fixture {b['balance_after']}, calculated {balances[account]}"
        else:
            assert b == ACK
            if kind == 'ANALYST_VERDICT':
                ref, verdict = e['ref_seq'], e['verdict']
                earlier = events.get(ref, {})
                hold = holds.pop(ref, None)
                if verdict == 'FRAUD' and earlier.get('type') == 'TRANSFER':
                    confirmed.add(earlier['counterparty']['account_id'])
                if hold:
                    sender, amount, recipient = hold
                    if verdict == 'FRAUD':
                        balances[sender] += amount
                    elif recipient:
                        balances[recipient] += amount
        events[e['seq']] = e
        history.append(e)
    return counted_facts


def verify(path):
    fixture = json.loads(path.read_text(encoding='utf-8'))
    assert set(fixture) == TOP_FIELDS and fixture['path'] == 'main'
    assert isinstance(fixture['saved_reference'], (int, float)) and isinstance(fixture['saved_if_answered'], (int, float))
    for wave in fixture['waves']:
        assert set(wave) == {'kind', 'order'}
    rows = verify_arrivals(fixture)
    fact_count = verify_state(rows)
    if path.parent.name != 'official':
        score = -1.5 * sum(row['event']['amount'] for row in rows
                           if row['event']['type'] in OUT and row['body'].get('decision') in ('HOLD', 'DECLINE'))
        assert fixture['saved_reference'] == fixture['saved_if_answered'] == score and fixture['night_taka'] is None
    return len(fixture['deliveries']), fact_count


def main():
    count = facts = 0
    paths = sorted(FIXTURES.glob('*/*.json'))
    assert len(paths) > 1, 'no generated fixtures found'
    for path in paths:
        try:
            rows, values = verify(path)
        except (AssertionError, KeyError, ValueError) as error:
            raise AssertionError(f'{path.name}: {error}') from error
        count += rows
        facts += values
    observed = {key for path in paths for row in json.loads(path.read_text(encoding='utf-8'))['deliveries']
                for key in row['body'].get('facts', {})}
    assert observed == FEATURES.keys() | BUILT_INS, sorted((FEATURES.keys() | BUILT_INS) - observed)
    digest = hashlib.sha256((FIXTURES / 'official' / 'Night_Watch_Night_0.json').read_bytes()).hexdigest()
    print(f'PASS: {len(paths)} nights, {count} deliveries, {facts} verified fact values '
          f'({len(FEATURES)} history feature keys, {len(BUILT_INS)} built-ins).')
    print(f'Official Night 0 SHA-256: {digest}')


if __name__ == '__main__':
    main()
