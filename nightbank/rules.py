import operator
import unicodedata
from dataclasses import dataclass
from typing import Any

from .facts import KNOWN_FACTS, UNKNOWN

OPS = frozenset({'eq', 'neq', 'gt', 'gte', 'lt', 'lte', 'in', 'not_in', 'contains_any', 'is_missing'})
COMPARE_NUMBERS = {'gt': operator.gt, 'gte': operator.ge, 'lt': operator.lt, 'lte': operator.le}


class CompileError(Exception):
    pass


def strict_equal(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


def fold_text(value: str) -> str:
    return unicodedata.normalize('NFC', value).lower()


@dataclass(frozen=True, slots=True)
class Condition:
    op: str
    fact: str = ''
    value: Any = None
    children: tuple['Condition', ...] = ()

    def references(self) -> set[str]:
        if self.fact:
            return {self.fact}
        return {name for child in self.children for name in child.references()}

    def matches(self, facts: dict[str, Any]) -> bool:
        match self.op:
            case 'all':
                return all(child.matches(facts) for child in self.children)
            case 'any':
                return any(child.matches(facts) for child in self.children)
            case 'not':
                return not self.children[0].matches(facts)
        current = facts.get(self.fact)
        if self.op == 'is_missing':
            return current is None
        if current is None:
            return False
        if self.op in COMPARE_NUMBERS:
            return type(current) is int and COMPARE_NUMBERS[self.op](current, self.value)
        if self.op in {'eq', 'neq'}:
            return type(current) is type(self.value) and (current == self.value if self.op == 'eq' else current != self.value)
        if self.op in {'in', 'not_in'}:
            found = any(strict_equal(current, option) for option in self.value)
            return found if self.op == 'in' else not found
        if not isinstance(current, str):
            return False
        normalized = fold_text(current)
        return any(needle in normalized for needle in self.value)


def read_condition(node: Any, depth: int = 0) -> Condition:
    if depth > 5 or type(node) is not dict:
        raise CompileError('Invalid condition depth or node')
    if set(node) == {'fact', 'op', 'value'}:
        fact, op, value = node['fact'], node['op'], node['value']
        if not isinstance(fact, str) or fact not in KNOWN_FACTS | {UNKNOWN} or not isinstance(op, str) or op not in OPS:
            raise CompileError('Unsupported fact or operator')
        if op in COMPARE_NUMBERS and type(value) is not int:
            raise CompileError('Numeric comparisons require an integer')
        if op in {'in', 'not_in', 'contains_any'}:
            if type(value) is not list or any(type(item) not in (str, int, bool, type(None)) for item in value):
                raise CompileError('Invalid list operand')
            if op == 'contains_any':
                if any(type(item) is not str for item in value):
                    raise CompileError('Invalid substring operand')
                value = tuple(fold_text(item) for item in value)
            else:
                value = tuple(value)
        elif type(value) not in (str, int, bool, type(None)):
            raise CompileError('Invalid predicate operand')
        return Condition(op, fact, value)
    if len(node) == 1:
        op, body = next(iter(node.items()))
        if op == 'not':
            return Condition(op, children=(read_condition(body, depth + 1),))
        if op in {'all', 'any'} and type(body) is list:
            return Condition(op, children=tuple(read_condition(item, depth + 1) for item in body))
    raise CompileError('Invalid condition shape')


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    decision: str
    reason: str
    freeze: bool
    stop: bool
    condition: Condition


@dataclass(frozen=True, slots=True)
class Ruleset:
    version: str
    default_decision: str
    default_reason: str
    rules: tuple[Rule, ...] = ()
    references: frozenset[str] = frozenset()


SEVERITY = {'APPROVE': 0, 'HOLD': 1, 'DECLINE': 2}


def reduce_outcome(ruleset: Ruleset, matched: list[Rule]) -> tuple[str, list[str]]:
    """Local policy for the unspecified conflicting-match case (see README)."""
    if not matched:
        return ruleset.default_decision, [ruleset.default_reason]
    decision = max((rule.decision for rule in matched), key=SEVERITY.__getitem__)
    reasons = list(dict.fromkeys(rule.reason for rule in matched))
    return decision, reasons
