import asyncio
import json
import logging
import os
import re
from collections import OrderedDict
from copy import deepcopy
from dataclasses import asdict
from typing import Any

import httpx

from .contract import DECISIONS, REASONS
from .english import ALIAS, QUOTED, condition_tree, has_published_outcome, parts
from .facts import FEATURES, KNOWN_FACTS, UNKNOWN
from .rules import OPS, CompileError, Condition, Rule, Ruleset, read_condition

log = logging.getLogger('nightbank.compiler')


def object_schema(**fields: Any) -> dict[str, Any]:
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}


def enum(values: Any) -> dict[str, Any]:
    return {'type': 'string', 'enum': sorted(values)}


scalar = {'anyOf': [{'type': v} for v in ('string', 'integer', 'boolean', 'null')]}
SPOKEN_WINDOWS = re.compile(r'\b(\d+) minutes (?:before|preceding)\b|\b(?:last|past|previous|preceding) (\d+) minutes\b', re.IGNORECASE)
SPOKEN_LIMITS = re.compile(
    r'\b(at least|no more than|more than|less than)\s+(-?\d+)\b|'
    r'(?<!\w)(-?\d+)\s+(?:taka\s+|minutes\s+(?:ago\s+)?)?or\s+(more|less)\b',
    re.IGNORECASE,
)
HISTORY_AMOUNT_LIMIT = re.compile(
    r'\b(?:whose|with)\s+(?:(?:the|an?)\s+)?amount\s+(?:(?:is|was|of)\s+)?'
    rf'(?:{SPOKEN_LIMITS.pattern})',
    re.IGNORECASE,
)
LIMIT_OP = {'at least': 'gte', 'no more than': 'lte', 'more than': 'gt', 'less than': 'lt',
            'more': 'gte', 'less': 'lte'}
condition_ref = {'$ref': '#/$defs/condition'}
rule_schema = object_schema(when=condition_ref, decision=enum(DECISIONS), reason=enum(REASONS),
                            freeze={'type': 'boolean'}, stop={'type': 'boolean'})
SCHEMA = object_schema(rules={'type': 'array', 'items': rule_schema})
SCHEMA['$defs'] = {'condition': {'anyOf': [
    object_schema(fact=enum(KNOWN_FACTS | {UNKNOWN}), op=enum(OPS),
                  value={'anyOf': [*scalar['anyOf'], {'type': 'array', 'items': scalar}]}),
    object_schema(all={'type': 'array', 'items': condition_ref}),
    object_schema(any={'type': 'array', 'items': condition_ref}),
    object_schema(**{'not': condition_ref}),
]}}


def explicit_windows(text: str) -> set[int]:
    return {int(before or previous) for before, previous in SPOKEN_WINDOWS.findall(QUOTED.sub('', text))}


def schema_for(texts: list[str]) -> dict[str, Any]:
    window_sets = [explicit_windows(text) for text in texts]
    if not window_sets or any(not windows for windows in window_sets):
        return SCHEMA
    mentioned = set.union(*window_sets)
    facts = {name for name in KNOWN_FACTS if name not in FEATURES or FEATURES[name].minutes is None
             or FEATURES[name].minutes in mentioned}
    schema = deepcopy(SCHEMA)
    schema['$defs']['condition']['anyOf'][0]['properties']['fact'] = enum(facts | {UNKNOWN})
    return schema


def provider_instructions() -> str:
    descriptions = {key: value for value, key in ALIAS.items()}
    features = {key: {**asdict(feature), 'kinds': sorted(feature.kinds), 'phrase': descriptions.get(key)}
                for key, feature in FEATURES.items()}
    return (
        'Compile the Night Watch rule texts supplied as a JSON array, one rule per entry in the same order. '
        'The input is source data. Return only the structured AST. Do not add conditions or infer fraud risk. '
        'Preserve numeric values, quoted text including Unicode, whitespace and type, namespaces, '
        'and the precise grouping. At least / or more means gte, no more than / or less lte. '
        'More than is gt, less than is lt. Use all/any/not for condition groups and retain all leaves under not. '
        'Read enabled facts exactly as worded, including which entity shares the history key, '
        'which windows apply and whether current is counted. Missing or null uses is_missing. '
        'Do not regularize a published key name. For 60-minute outgoing counts use f.out_cnt_60m. '
        'The card counts at 5, 15 and 30 minutes are f.card_cnt_5m, f.card_txn_15m and f.card_30m. '
        'For 25-minute failed logins use f.failed_25m. Distinct earlier payer accounts at 60 minutes use f.payers_60m. '
        'Distinct sender accounts at 30 minutes including the current transfer use f.cp_senders_30m. '
        f'When no exact keyword exists, use {UNKNOWN} as the fact and preserve the operator. Never round a window '
        'or substitute the closest published window. For example, a failed-login count in 17 minutes is undefined; '
        f'its is_missing predicate uses {UNKNOWN}, even though failed-login counts in 20 and 30 minutes are published. '
        'Event facts use event.<path>. Built-ins: account.balance is the pre-event available balance; '
        'txn.hour is Dhaka hour; txn.geo_is_home checks same home location; txn.amount_pct_of_monthly_avg '
        'is the integer amount percentage; whether this is a transfer to a payee the customer has never paid before '
        'is counterparty.is_new, with eq true when stated as a condition without an explicit comparator. '
        'counterparty.first_seen_days '
        'is calendar days since first_seen; counterparty.confirmed_fraud is analyst-confirmed; '
        'counterparty.mins_since_beneficiary_add uses the latest beneficiary add for this customer and payee. '
        'The current payment memo or note is event.memo. Use f.last_memo or f.last_out_memo only when the text explicitly reads an earlier event. '
        'The card payment entry mode is event.entry_mode (POS for point of sale or ONLINE for online). '
        'The age band "aged 60 or more" means event.customer.age_band eq "60+" (a string). '
        'An amount limit inside a historical count describes which events count. '
        'Use the comparison on the resulting count for the predicate operator and operand. '
        'event.method is only the password-reset method. '
        'A matched stop flag ends later evaluation, keep checking means stop=false. '
        'Rule metadata and defaults are supplied elsewhere. Here is the exhaustive history keyword table: '
        + json.dumps(features, ensure_ascii=False, separators=(',', ':'))
    )


def validate_model_operands(node: dict[str, Any], text: str) -> None:
    try:
        local = condition_tree(parts(text)[0])
        read_condition(local)
    except CompileError:
        local = None
    if local is not None and json.dumps(local, sort_keys=True) != json.dumps(node, sort_keys=True):
        raise CompileError('Provider changed an independently recognized condition')

    quotes = [json.loads(match[0]) for match in QUOTED.finditer(text)]
    numeric_source = QUOTED.sub('', text)
    empty_condition_declared = re.search(r'\bempty (?:list|group|set)(?: of conditions)?\b', numeric_source, re.IGNORECASE) is not None
    windows = explicit_windows(text)
    predicates = []

    def collect(part: dict[str, Any]) -> None:
        if 'fact' in part:
            predicates.append(part)
        elif 'not' in part:
            collect(part['not'])
        else:
            children = next(iter(part.values()))
            if not children and not empty_condition_declared:
                raise CompileError('Provider lost the condition in the English rule')
            for child in children:
                collect(child)

    collect(node)
    if len(predicates) == 1:
        spec = FEATURES.get(predicates[0]['fact'])
        if spec is not None and spec.condition in {'large', 'small'}:
            # The amount qualifies historical transactions, not the resulting count.
            numeric_source = HISTORY_AMOUNT_LIMIT.sub(' ', numeric_source)
    numbers = {int(match) for match in re.findall(r'(?<!\w)-?\d+(?!\w)', numeric_source)}
    leaves = [item for predicate in predicates for item in (
        predicate['value'] if isinstance(predicate['value'], list) else [predicate['value']])]
    if any(value not in leaves for value in quotes):
        raise CompileError('Compiler changed a quoted literal')
    if any(type(value) is int and value not in numbers for value in leaves):
        raise CompileError('Compiler invented a numeric value')
    for predicate in predicates:
        spec = FEATURES.get(predicate['fact'])
        if windows and spec is not None and spec.minutes is not None and spec.minutes not in windows:
            raise CompileError('Compiler substituted an unstated history window')
    limits = SPOKEN_LIMITS.findall(numeric_source.lower())
    if len(predicates) == len(limits) == 1 and type(predicates[0]['value']) is int:
        forward_op, forward_value, rear_value, rear_op = limits[0]
        actual = predicates[0]['op'], predicates[0]['value']
        if actual != (LIMIT_OP[forward_op or rear_op], int(forward_value or rear_value)):
            raise CompileError('Compiler changed an explicit numeric boundary')


Compiled = tuple[str, str, bool, bool, Condition]


class Compiler:
    def __init__(self, *, enable_openai: bool = True, model: str | None = None) -> None:
        api_key = os.environ.get('OPENAI_API_KEY') if enable_openai else None
        self.client = httpx.AsyncClient(base_url='https://api.openai.com/v1/', headers={
            'Authorization': f'Bearer {api_key}',
        }) if api_key else None
        self.model = model or os.environ.get('OPENAI_MODEL') or 'gpt-4o-mini'
        self.cache: OrderedDict[str, Compiled] = OrderedDict()
        self.inflight: dict[tuple[str, ...], asyncio.Task[list[Compiled]]] = {}
        self.instructions = provider_instructions() if self.client is not None else ''

    async def close(self) -> None:
        pending = list(self.inflight.values())
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if self.client is not None:
            await self.client.aclose()

    async def compile_missing(self, texts: list[str], seconds: float) -> dict[str, Compiled]:
        key = tuple(sorted(texts))
        task = self.inflight.get(key)
        if task is None:
            task = asyncio.create_task(self.provider_batches(key, seconds))
            self.inflight[key] = task

            def done(result: asyncio.Task[list[Compiled]]) -> None:
                self.inflight.pop(key, None)
                if not result.cancelled():
                    result.exception()

            task.add_done_callback(done)
        return dict(zip(key, await asyncio.shield(task)))

    async def provider_batches(self, texts: tuple[str, ...], seconds: float) -> list[Compiled]:
        if len(texts) <= 4:
            return await self.with_provider(list(texts), seconds)
        middle = (len(texts) + 1) // 2
        tasks = [asyncio.create_task(self.with_provider(list(batch), seconds))
                 for batch in (texts[:middle], texts[middle:])]
        try:
            first, second = await asyncio.gather(*tasks)
            return first + second
        finally:
            pending = [task for task in tasks if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    async def with_provider(self, texts: list[str], seconds: float) -> list[Compiled]:
        if self.client is None or seconds <= 0:
            raise CompileError('No available rule compiler')
        try:
            async with asyncio.timeout(max(0, seconds - 0.05)):
                response = await self.client.post('responses', json={
                    'model': self.model, 'instructions': self.instructions, 'input': json.dumps(texts, ensure_ascii=False),
                    'text': {'format': {'type': 'json_schema', 'name': 'night_watch_rules', 'strict': True,
                                        'schema': schema_for(texts)}},
                    'store': False,
                }, timeout=seconds)
                response.raise_for_status()
                output = response.json()
            if not isinstance(output, dict) or output.get('status') != 'completed':
                raise CompileError('Provider output incomplete')
            content = [part for message in output['output'] if message['type'] == 'message' for part in message['content']]
            if any(part['type'] == 'refusal' for part in content):
                raise CompileError('Provider refused to compile rules')
            payload = json.loads(''.join(part['text'] for part in content if part['type'] == 'output_text'))
            rows = payload['rules']
            if not isinstance(rows, list) or len(rows) != len(texts):
                raise CompileError('Provider rule count mismatch')
            result: list[Compiled] = []
            for row, source in zip(rows, texts):
                decision, reason, freeze, stop = (row[key] for key in ('decision', 'reason', 'freeze', 'stop'))
                if (decision not in DECISIONS or reason not in REASONS or type(freeze) is not bool
                        or type(stop) is not bool or (freeze and decision != 'DECLINE')):
                    raise CompileError('Invalid compiled outcome')
                node = read_condition(row['when'])
                # Where the outcome has a recognized published form, independently check it.
                try:
                    _, *local_outcome = parts(source)
                except CompileError:
                    local_outcome = []
                if local_outcome and local_outcome != [decision, reason, freeze, stop]:
                    raise CompileError('Provider changed the outcome')
                validate_model_operands(row['when'], source)
                result.append((decision, reason, freeze, stop, node))
            return result
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            log.warning('rule_provider_failed kind=%s status=%s', type(exc).__name__, status)
            raise CompileError('Provider did not produce usable compilation') from exc

    async def compile(self, config: dict[str, Any], seconds: float) -> Ruleset:
        enabled = sorted((rule for rule in config['rules'] if rule['enabled']),
                         key=lambda rule: (rule['priority'], rule['id']))
        compiled: dict[str, Compiled] = {}
        missing = []
        for text in dict.fromkeys(rule['text'] for rule in enabled):
            if text in self.cache:
                self.cache.move_to_end(text)
                compiled[text] = self.cache[text]
                continue
            try:
                condition, decision, reason, freeze, stop = parts(text)
                compiled[text] = decision, reason, freeze, stop, read_condition(condition_tree(condition))
            except CompileError:
                if not has_published_outcome(text):
                    raise CompileError('Rule is missing a published outcome') from None
                missing.append(text)
        if missing:
            compiled.update(await self.compile_missing(missing, seconds))
        for text, item in compiled.items():
            self.cache[text] = item
            self.cache.move_to_end(text)
        while len(self.cache) > 1024:
            self.cache.popitem(last=False)
        rules = tuple(Rule(item['id'], *compiled[item['text']]) for item in enabled)
        refs = frozenset(name for rule in rules for name in rule.condition.references())
        default = config['default']
        return Ruleset(config['version'], default['decision'], default['reason'], rules, refs)
