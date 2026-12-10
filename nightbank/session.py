import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .compiler import Compiler
from .contract import MONEY, Event, Rejected
from .ledger import ACK, Bank
from .rules import CompileError, Ruleset

log = logging.getLogger('nightbank.session')
COMMIT_BUDGET = 7.6
REPLY_BUDGET = 7.85
MAX_COMPILE_SECONDS = COMMIT_BUDGET - 0.15


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    body: bytes

    @classmethod
    def json(cls, status: int, data: dict[str, Any]) -> 'Reply':
        return cls(status, json.dumps(data, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii'))

    @classmethod
    def error(cls, status: int, code: str) -> 'Reply':
        return cls.json(status, {'error': code})


ACK_REPLY = Reply.json(200, ACK)
STALE = Reply.error(409, 'STALE_SEQ')
CONFLICT = Reply.error(409, 'PAYLOAD_MISMATCH')


@dataclass(slots=True)
class Pending:
    event: Event
    future: asyncio.Future[Reply]
    received: float
    deadline: float


def default_only(config: dict[str, Any]) -> Ruleset:
    default = config['default']
    return Ruleset(config['version'], default['decision'], default['reason'])


class Session:
    def __init__(self, start: Event, compiler: Compiler) -> None:
        config = start.data['config']
        self.bank = Bank(config)
        self.compiler = compiler
        self.rules = default_only(config['rules'])
        self.gap_timeout = config['gap_timeout_ms'] / 1000
        self.next_seq = 1
        self.closed = False
        self.last_timestamp: datetime | None = None
        self.pending: dict[int, Pending] = {}
        self.processed: dict[int, tuple[str, Reply]] = {}
        self.wake = asyncio.Event()
        self.worker: asyncio.Task[None] | None = None

    async def answer(self, event: Event, received: float) -> Reply:
        if cached := self.processed.get(event.seq):
            return cached[1] if cached[0] == event.fingerprint else CONFLICT
        if event.seq < self.next_seq or self.closed:
            return STALE
        item = self.pending.get(event.seq)
        if item is not None:
            if item.event.fingerprint != event.fingerprint:
                return CONFLICT
        else:
            if (event.seq == 1) != (event.kind == 'SESSION_START'):
                raise Rejected('INVALID_FIELD')
            self.bank.validate(event)
            loop = asyncio.get_running_loop()
            item = Pending(event, loop.create_future(), received, received + COMMIT_BUDGET)
            self.pending[event.seq] = item
            self.wake.set()
            if self.worker is None:
                self.worker = asyncio.create_task(self.run())
        try:
            async with asyncio.timeout_at(received + REPLY_BUDGET):
                return await asyncio.shield(item.future)
        except TimeoutError:
            return STALE

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        gap_deadline = None
        try:
            while self.pending:
                item = self.pending.get(self.next_seq)
                if item is None:
                    if gap_deadline is None:
                        gap_deadline = loop.time() + self.gap_timeout
                    self.wake.clear()
                    if loop.time() < gap_deadline:
                        try:
                            async with asyncio.timeout_at(gap_deadline):
                                await self.wake.wait()
                            continue
                        except TimeoutError:
                            pass
                    if self.next_seq not in self.pending:
                        first = min(self.pending)
                        log.info('gap_skipped session=%s first=%d next=%d', self.pending[first].event.session,
                                 self.next_seq, first)
                        self.next_seq = first
                    gap_deadline = None
                    continue
                seq = self.next_seq
                started = loop.time()
                try:
                    reply, consumed = await self.process(item)
                except Rejected as error:
                    reply, consumed = Reply.error(error.status, error.code), False
                except Exception:
                    log.exception('event_failed session=%s seq=%d', item.event.session, seq)
                    reply, consumed = Reply.error(500, 'INTERNAL_ERROR'), False
                if consumed:
                    self.next_seq += 1
                    gap_deadline = None
                    if reply.status != 409:
                        self.processed[seq] = (item.event.fingerprint, reply)
                self.pending.pop(seq)
                item.future.set_result(reply)
                log.debug('event_resolved session=%s seq=%d type=%s status=%d queue_ms=%.1f process_ms=%.1f',
                          item.event.session, seq, item.event.kind, reply.status,
                          (started - item.received) * 1000, (loop.time() - started) * 1000)
                if self.closed:
                    for remaining in self.pending.values():
                        remaining.future.set_result(STALE)
                    self.pending.clear()
        finally:
            self.worker = None

    async def process(self, item: Pending) -> tuple[Reply, bool]:
        event, deadline = item.event, item.deadline
        loop = asyncio.get_running_loop()
        if loop.time() >= deadline:
            return STALE, True
        self.bank.validate(event)
        if self.last_timestamp is not None and event.ts <= self.last_timestamp:
            raise Rejected('INVALID_FIELD')

        reply = ACK_REPLY
        compiled = None
        payment = None
        if event.kind in ('RULES_UPDATE', 'SESSION_START'):
            config = event.data['config']['rules'] if event.kind == 'SESSION_START' else event.data['rules']
            remaining = min(MAX_COMPILE_SECONDS, deadline - loop.time() - 0.15)
            try:
                if remaining <= 0:
                    raise CompileError('Compiler budget exhausted')
                async with asyncio.timeout(remaining):
                    compiled = await self.compiler.compile(config, remaining)
            except (CompileError, TimeoutError):
                log.warning('compilation_failed session=%s seq=%d', event.session, event.seq)
                reply = Reply.error(422, 'COMPILATION_FAILED')
        elif event.kind in MONEY:
            payment = self.bank.prepare_payment(event, self.rules)

        # A single session worker owns the non-awaiting commit and response-cache update.
        if loop.time() >= deadline:
            return STALE, True
        if compiled is not None:
            self.rules = compiled
        if payment is not None:
            reply = Reply.json(200, self.bank.commit_payment(event, payment))
        elif event.kind == 'ANALYST_VERDICT':
            self.bank.verdict(event)
        elif event.kind == 'SESSION_END':
            self.closed = True
        self.last_timestamp = event.ts
        self.bank.record(event)
        return reply, True


class Sessions:
    def __init__(self, compiler: Compiler):
        self.compiler = compiler
        self.active: dict[str, Session] = {}

    async def answer(self, event: Event, received: float) -> Reply:
        session = self.active.get(event.session)
        if session is not None and not session.processed:
            if session.worker is None:
                # An uncommitted initial request cannot establish the opening ledger.
                del self.active[event.session]
                session = None
            elif event.kind != 'SESSION_START' and event.seq not in session.pending:
                raise Rejected('UNKNOWN_SESSION')
        if session is None:
            if event.kind != 'SESSION_START':
                raise Rejected('UNKNOWN_SESSION')
            if event.seq != 1:
                raise Rejected('INVALID_FIELD')
            if asyncio.get_running_loop().time() >= received + COMMIT_BUDGET:
                return STALE
            session = self.active[event.session] = Session(event, self.compiler)
        return await session.answer(event, received)

    async def close(self) -> None:
        workers = [session.worker for session in self.active.values() if session.worker is not None]
        for worker in workers:
            worker.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        await self.compiler.close()
