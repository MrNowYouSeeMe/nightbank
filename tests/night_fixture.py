import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / 'fixtures'
START = datetime.fromisoformat('2026-12-10T22:30:00+06:00')
END = datetime.fromisoformat('2026-12-11T04:00:00+06:00')
ACK = {'decision': 'ACK', 'reason_codes': ['NONE'], 'matched_rules': [], 'actions': []}
OUT = {'TRANSFER', 'BILL_PAY', 'CARD_TXN', 'MFS_CASHOUT'}
IN = {'REMITTANCE_IN', 'SALARY_CREDIT'}


def customer(account):
    return {'id': account.replace('A-', 'C-', 1), 'segment': 'SALARIED',
            'age_band': '26-35', 'account_age_days': 900, 'last_active_days': 1,
            'avg_monthly_out': 30000, 'home_geo': 'Rajshahi'}


def fields(kind, account='A-1', amount=10, **changes):
    details = {
        'TRANSFER': {'rail': 'NPSB', 'device_id': 'D-1', 'geo': 'Dhaka',
                     'counterparty': {'account_id': 'X-1', 'bank': 'Example Bank',
                                      'name': 'Example Payee', 'first_seen': None}},
        'MFS_CASHOUT': {'agent_id': 'G-1', 'geo': 'Dhaka'},
        'CARD_TXN': {'card_id': 'K-1', 'entry_mode': 'ONLINE',
                     'merchant': {'id': 'M-1', 'category': 'GROCERY', 'country': 'BD'}},
        'BILL_PAY': {'biller_category': 'ELECTRICITY'},
        'SALARY_CREDIT': {'source': 'Example Employer'},
        'REMITTANCE_IN': {'source_country': 'MY'},
        'LOGIN': {'device_id': 'D-1', 'geo': 'Dhaka', 'success': False},
        'SIM_SWAP': {},
        'DEVICE_CHANGE': {'old_device_id': 'D-old', 'new_device_id': 'D-1'},
        'PASSWORD_RESET': {'device_id': 'D-1', 'method': 'SMS_OTP'},
        'BENEFICIARY_ADD': {'beneficiary': {'account_id': 'X-1', 'bank': 'Example Bank',
                                            'name': 'Example Payee'}},
        'ANALYST_VERDICT': {}, 'RULES_UPDATE': {}, 'SESSION_END': {},
    }[kind]
    if kind in OUT | IN | {'LOGIN', 'SIM_SWAP', 'DEVICE_CHANGE', 'PASSWORD_RESET', 'BENEFICIARY_ADD'}:
        details['customer'] = customer(account)
    if kind in OUT | IN:
        details.update(account_id=account, amount=amount)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(details.get(key), dict):
            details[key].update(value)
        else:
            details[key] = value
    return details


def rule(text, id='R-01', priority=10, enabled=True):
    return {'id': id, 'priority': priority, 'enabled': enabled, 'text': text}


def rules(*entries, decision='APPROVE', reason='NONE', version='R-1'):
    return {'version': version, 'default': {'decision': decision, 'reason': reason},
            'rules': list(entries)}


def money(decision, balance, *, reason='NONE', matched=(), facts=None, freeze=None):
    body = {'decision': decision, 'reason_codes': [reason], 'matched_rules': list(matched),
            'actions': [{'type': 'FREEZE', 'account_id': freeze}] if freeze else [],
            'balance_after': balance}
    if facts is not None:
        body['facts'] = facts
    by = f" by {', '.join(matched)}" if matched else ''
    values = '; facts: ' + ', '.join(f'{k}={json.dumps(v, ensure_ascii=False)}'
                                    for k, v in facts.items()) if facts else ''
    body['explanation'] = f'{decision}{by} ({reason}){values}.'
    return body


class Night:
    def __init__(self, name, *, opening=10000, balances=None, cap=3, initial=None):
        self.name = name
        self.seq = 0
        self.ts = START
        self.rows = []
        self.waves = []
        self.balances = dict(balances or {'A-1': opening, 'A-2': opening, 'A-3': opening})
        entries = [{'account_id': a, 'customer_id': customer(a)['id'], 'balance': b}
                   for a, b in self.balances.items()]
        self.deliver(self.make('SESSION_START', at=START, config={
            'night_start': START.isoformat(), 'night_end': END.isoformat(),
            'hold_capacity_per_hour': cap, 'gap_timeout_ms': 1500,
            'accounts': entries, 'rules': initial if initial is not None else rules(),
        }))

    def make(self, kind, *, at=None, account='A-1', amount=10, **changes):
        self.seq += 1
        self.ts = at if at is not None else self.ts + timedelta(seconds=1)
        data = changes if kind == 'SESSION_START' else fields(kind, account, amount, **changes)
        return {'session_id': f'TEST-{self.name}', 'seq': self.seq,
                'received_at': self.ts.isoformat(), 'ts': self.ts.isoformat(), 'type': kind, **data}

    def deliver(self, event, body=ACK, *, error=None, status=200):
        row = {'event': copy.deepcopy(event), 'wave': 'seq', 'status': status,
               'body': {'error': error} if error else copy.deepcopy(body)}
        self.rows.append(row)
        return row

    def add(self, kind, body=ACK, **kwargs):
        return self.deliver(self.make(kind, **kwargs), body)['event']

    def approve(self, kind, *, account='A-1', amount=10, at=None, **changes):
        event = self.make(kind, account=account, amount=amount, at=at, **changes)
        self.balances[account] += amount if kind in IN else -amount
        if event.get('rail') == 'INTERNAL':
            self.balances[event['counterparty']['account_id']] += amount
        body = money('APPROVE', self.balances[account], facts={} if kind in OUT else None)
        return self.deliver(event, body)['event']

    def reorder(self, rows, arrival):
        assert self.rows[-len(rows):] == rows
        assert sorted(arrival) == list(range(len(rows)))
        block = len(self.waves)
        for row in rows:
            row['wave'] = 'ooo'
            row['block'] = block
        self.waves.append({'kind': 'ooo', 'order': [rows[i]['event']['seq'] for i in arrival]})

    def finish(self):
        self.add('SESSION_END')
        seen = set()
        blocked_amount = 0
        for row in self.rows:
            event, body = row['event'], row['body']
            if row['status'] != 200 or event['seq'] in seen:
                continue
            seen.add(event['seq'])
            if body['decision'] in {'HOLD', 'DECLINE'} and event['type'] in OUT:
                blocked_amount += event['amount']
        # Generated nights have no grader labels. All money-out is treated as legit for metadata only.
        saved = -1.5 * blocked_amount if blocked_amount else 0.0
        return {'night': self.name, 'path': 'main', 'waves': self.waves,
                'saved_reference': saved, 'saved_if_answered': saved, 'night_taka': None,
                'deliveries': self.rows}


def save_fixture(data, folder):
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{data['night']}.json"
    payload = json.dumps(data, ensure_ascii=False, indent=1) + '\n'
    if not file.exists() or file.read_text(encoding='utf-8') != payload:
        file.write_text(payload, encoding='utf-8', newline='\n')
