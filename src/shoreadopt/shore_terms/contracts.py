from dataclasses import dataclass
from heapq import heappop, heappush
import re

from ..schema import ContractError, active, integer, key, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class ShoreTerm:
    ref: str
    form: str
    expansions: tuple[str, ...]
    scope: str
    priority: int
    starts: int
    ends: int | None

    @classmethod
    def parse(cls, raw):
        if raw.keys() - {'ref', 'form', 'expansions', 'scope', 'priority', 'starts', 'ends'}:
            raise ContractError('invalid_glossary_field', 'unexpected term field')
        form = phrase(text(raw.get('form'), 'form', 96))
        expansions = strings(raw.get('expansions', []), 'expansions', lambda item, name: phrase(text(item, name, 96)))
        if not terms(form) or not expansions or any(not terms(item) or item == form for item in expansions):
            raise ContractError('invalid_expansion', form)
        start, end = temporal(raw)
        return cls(key(raw.get('ref'), 'ref'), form, expansions, key(raw.get('scope', 'global'), 'scope'),
                   integer(raw.get('priority', 0), 'priority', -10, 10), start, end)

    def dump(self):
        return dict(ref=self.ref, form=self.form, expansions=list(self.expansions), scope=self.scope,
                    priority=self.priority, starts=self.starts, ends=self.ends)


def verify(row, existing):
    for ref, previous_filing in existing.items():
        same_alias = (previous_filing['form'], previous_filing.get('scope', 'global'), previous_filing.get('priority', 0)) == (row.form, row.scope, row.priority)
        shared_period = (previous_filing.get('ends') is None or row.starts < previous_filing['ends']) and (row.ends is None or previous_filing['starts'] < row.ends)
        if ref != row.ref and same_alias and shared_period:
            raise ContractError('overlapping_glossary', ref)
