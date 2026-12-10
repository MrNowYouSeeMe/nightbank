"""Bounded, synthetic live smoke suite. Reads but never prints the local credential."""

import asyncio
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from nightbank.compiler import Compiler
from nightbank.rules import CompileError

CASES = (
    (
        "If this account's immediately spendable balance is at least 75 Taka, decline it as an account takeover and keep checking the rest.",
        {'account.balance'}, ('DECLINE', 'ACCOUNT_TAKEOVER', False, False),
        [({'account.balance': 74}, False), ({'account.balance': 75}, True), ({}, False)],
    ),
    (
        'When the sum of Taka for outgoing payments (transfers, MFS cash-outs, card payments or bill payments) on the same account in the 30 minutes before this event, with the amount of this event included when applicable, is 300 Taka or more, hold it for the analysts as mule activity and keep checking the rest.',
        {'f.out_sum_30m_inc'}, ('HOLD', 'MULE_ACTIVITY', False, False),
        [({'f.out_sum_30m_inc': 299, 'f.out_sum_30m': 500}, False),
         ({'f.out_sum_30m_inc': 300, 'f.out_sum_30m': 100}, True)],
    ),
    (
        'Decline it as card testing and freeze the account when both the memo is equal to " Cash, টাকা " and either the transfer rail is RTGS or the amount is more than 800 Taka. Don’t check any further rules.',
        {'event.memo', 'event.rail', 'event.amount'}, ('DECLINE', 'CARD_TESTING', True, True),
        [({'event.memo': ' Cash, টাকা ', 'event.rail': 'RTGS', 'event.amount': 20}, True),
         ({'event.memo': ' Cash, টাকা ', 'event.rail': 'NPSB', 'event.amount': 800}, False),
         ({'event.memo': 'Cash, টাকা', 'event.rail': 'RTGS', 'event.amount': 900}, False),
         ({'event.memo': ' Cash, টাকা ', 'event.rail': 'NPSB', 'event.amount': 801}, True)],
    ),
    (
        'If the number of failed logins by this customer in the 17 minutes before this event is missing or null, approve it with no fraud reason and keep checking the rest.',
        {'__unknown_fact__'}, ('APPROVE', 'NONE', False, False),
        [({'f.failed_logins_20m': 3}, True), ({}, True)],
    ),
)


async def run() -> int:
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=True, encoding='utf-8-sig', interpolate=False)
    compiler = Compiler()
    if compiler.client is None:
        print('BLOCKED: no configured OpenAI key')
        return 2
    provider_passed = 0
    local_passed = 0
    try:
        for i, (text, facts, outcome, vectors) in enumerate(CASES, start=1):
            began = time.perf_counter()
            local_policy = facts == {'__unknown_fact__'}
            label = f'compiler-{i} ({"local missing-window policy" if local_policy else "live provider"})'
            try:
                if local_policy:
                    config = {'version': 'qa', 'default': {'decision': 'DECLINE', 'reason': 'NONE'},
                              'rules': [{'id': 'qa', 'priority': 1, 'enabled': True, 'text': text}]}
                    item, = (await compiler.compile(config, 7.4)).rules
                    condition = item.condition
                    actual_outcome = item.decision, item.reason, item.freeze, item.stop
                else:
                    compiled, = await compiler.with_provider([text], 7.4)
                    condition = compiled[-1]
                    actual_outcome = compiled[:-1]
                assert actual_outcome == outcome, 'outcome mismatch'
                assert condition.references() == facts, 'semantic fact mapping mismatch'
                assert all(condition.matches(data) is expected for data, expected in vectors), 'truth vector mismatch'
            except (CompileError, AssertionError) as error:
                print(f'FAIL {label}: {time.perf_counter() - began:.3f}s, {error}', flush=True)
            else:
                if local_policy:
                    local_passed += 1
                else:
                    provider_passed += 1
                print(f'PASS {label}: {time.perf_counter() - began:.3f}s, {len(vectors)} semantic vectors', flush=True)
    finally:
        await compiler.close()
    print(f'{provider_passed}/3 live provider cases and {local_passed}/1 deterministic missing-window case passed')
    return 0 if provider_passed + local_passed == len(CASES) else 1


if __name__ == '__main__':
    sys.exit(asyncio.run(run()))
