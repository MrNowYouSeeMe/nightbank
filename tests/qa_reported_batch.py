"""Live provider check for the reported compiler batch and mapping issues."""

import asyncio
import time
from pathlib import Path

from dotenv import load_dotenv

from nightbank.compiler import Compiler
from nightbank.english import condition_tree, parts
from nightbank.rules import CompileError

REPORTED_BATCH = [
    ("this account's immediately spendable balance is at least 75 Taka", 'account.balance'),
    ('the sum of Taka for outgoing payments (transfers, MFS cash-outs, card payments or bill payments) on the same account in the 30 minutes before this event, with the amount of this event included when applicable, is 300 Taka or more', 'f.out_sum_30m_inc'),
    ('the payment memo’s complete text is equal to " Cash, টাকা "', 'event.memo'),
    ('the transaction is attempting to move at least 19 Taka', 'event.amount'),
    ('the local hour component of this event timestamp in Dhaka is equal to 23', 'txn.hour'),
    ('the card was used at point of sale', 'event.entry_mode'),
    ('the transfer was routed on the NPSB rail', 'event.rail'),
]
ALL_FALLBACK = REPORTED_BATCH.copy()
ALL_FALLBACK[2] = ('the current-payment note supplied by the customer is equal to " Cash, টাকা "', 'event.memo')
ALL_FALLBACK[5] = ('the way of using the card in the current event is point of sale', 'event.entry_mode')


class MeteredCompiler(Compiler):
    def __init__(self):
        super().__init__()
        self.sizes = []

    async def with_provider(self, texts, seconds):
        self.sizes.append(len(texts))
        return await super().with_provider(texts, seconds)


async def check(cases, label, fallback_count):
    entries = [{'id': f'R-{i}', 'priority': i, 'enabled': True,
                'text': f'If {phrase}, approve it with no fraud reason and keep checking the rest.'}
               for i, (phrase, _) in enumerate(cases)]
    unsupported = 0
    for entry in entries:
        try:
            condition_tree(parts(entry['text'])[0])
        except CompileError:
            unsupported += 1
    assert unsupported == fallback_count
    compiler = MeteredCompiler()
    before = time.monotonic()
    try:
        compiled = await compiler.compile({'version': label, 'default': {'decision': 'APPROVE', 'reason': 'NONE'},
                                           'rules': entries}, 7.4)
        elapsed = time.monotonic() - before
        keys = [tuple(sorted(rule.condition.references())) for rule in compiled.rules]
        expected = [(fact,) for _, fact in cases]
        print(f'{label}: {elapsed:.3f}s; fallback batches {compiler.sizes}; facts {keys}', flush=True)
        assert sum(compiler.sizes) == fallback_count and len(compiler.sizes) == 2
        assert keys == expected, expected
    except CompileError as error:
        print(f'{label}: compilation failed after {time.monotonic() - before:.3f}s: {error}', flush=True)
        raise
    finally:
        await compiler.close()


async def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=True, encoding='utf-8-sig', interpolate=False)
    await check(REPORTED_BATCH, 'Original seven-rule mix', 5)
    await check(ALL_FALLBACK, 'Seven provider-only rules', 7)
    print('PASS: both batches produced all expected fact keys.')


if __name__ == '__main__':
    asyncio.run(main())
