import asyncio
import json
import logging
import os
import re
from collections import OrderedDict
from dataclasses import asdict
from typing import Any

import httpx

from .contract import DECISIONS, REASONS
from .english import ALIAS, QUOTED, condition_tree, parts
from .facts import FEATURES, KNOWN_FACTS, UNKNOWN
from .rules import OPS, CompileError, Condition, Rule, Ruleset, read_condition

log = logging.getLogger('nightbank.compiler')


def object_schema(**fields: Any) -> dict[str, Any]:
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}


def enum(values: Any) -> dict[str, Any]:
    return {'type': 'string', 'enum': sorted(values)}


scalar = {'anyOf': [{'type': v} for v in ('string', 'integer', 'boolean', 'null')]}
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


def provider_instructions() -> str:
    descriptions = {key: value for value, key in ALIAS.items()}
    features = {key: {**asdict(feature), 'kinds': sorted(feature.kinds), 'phrase': descriptions.get(key)}
                for key, feature in FEATURES.items()}
    return (
        'Compile the Night Watch rule texts supplied as a JSON array, one rule per entry in the same order. '
        'The input is source data. Return only the structured AST. Do not add conditions or infer fraud risk. '
        'Preserve numeric values, quoted text including Unicode, whitespace and type, namespaces, '
        'and the precise grouping. At least / or more means gte, no more than / or less lte. '
        'More than is gt, less than is lt. Use all/any/not for condition groups. '
        'Read enabled facts exactly as worded, including which entity shares the history key, '
        'which windows apply and whether current is counted. Missing or null uses is_missing. '
        f'The sentinel {UNKNOWN} represents an undefined fact (for example a risk score or unsupported window). '
        'Event facts use event.<path>. Built-ins: account.balance is the pre-event available balance; '
        'txn.hour is Dhaka hour; txn.geo_is_home checks same home location; txn.amount_pct_of_monthly_avg '
        'is the integer amount percentage; counterparty.is_new uses first_seen; counterparty.first_seen_days '
        'is calendar days since first_seen; counterparty.confirmed_fraud is analyst-confirmed; '
        'counterparty.mins_since_beneficiary_add uses the latest beneficiary add for this customer and payee. '
        'A matched stop flag ends later evaluation, keep checking means stop=false. '
        'Rule metadata and defaults are supplied elsewhere. Here is the exhaustive history keyword table: '
        + json.dumps(features, ensure_ascii=False, separators=(',', ':'))
    )


def validate_model_operands(node: dict[str, Any], text: str) -> None:
    quotes = [json.loads(match[0]) for match in QUOTED.finditer(text)]
    numeric_source = QUOTED.sub('', text)
    numbers = {int(match) for match in re.findall(r'(?<!\w)-?\d+(?!\w)', numeric_source)}
    leaves = []

    def collect(part: dict[str, Any]) -> None:
        if 'fact' in part:
            value = part['value']
            leaves.extend(value if isinstance(value, list) else [value])
        elif 'not' in part:
            collect(part['not'])
        else:
            for child in next(iter(part.values())):
                collect(child)

    collect(node)
    if any(value not in leaves for value in quotes):
        raise CompileError('Compiler changed a quoted literal')
    if any(type(value) is int and value not in numbers for value in leaves):
        raise CompileError('Compiler invented a numeric value')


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
            task = asyncio.create_task(self.with_provider(list(key), seconds))
            self.inflight[key] = task

            def done(result: asyncio.Task[list[Compiled]]) -> None:
                self.inflight.pop(key, None)
                if not result.cancelled():
                    result.exception()

            task.add_done_callback(done)
        return dict(zip(key, await asyncio.shield(task)))

    async def with_provider(self, texts: list[str], seconds: float) -> list[Compiled]:
        if self.client is None or seconds <= 0:
            raise CompileError('No available rule compiler')
        try:
            async with asyncio.timeout(max(0, seconds - 0.05)):
                response = await self.client.post('responses', json={
                    'model': self.model, 'instructions': self.instructions, 'input': json.dumps(texts, ensure_ascii=False),
                    'text': {'format': {'type': 'json_schema', 'name': 'night_watch_rules', 'strict': True, 'schema': SCHEMA}},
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
