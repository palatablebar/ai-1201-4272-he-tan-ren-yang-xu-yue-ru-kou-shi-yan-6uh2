from dataclasses import dataclass

from ..schema import ContractError, active, integer, key, number, temporal


@dataclass(frozen=True, slots=True)
class RenewalEdition:
    ref: str
    group_cap: int
    min_score: float
    starts: int
    ends: int | None
    fields: dict

    @classmethod
    def parse(cls, data):
        unsupported = data.keys() - {'ref', 'group_cap', 'min_score', 'starts', 'ends'} - OPTIONS.keys()
        if unsupported:
            raise ContractError('unknown_output_setting', min(unsupported))
        start, end = temporal(data)
        return cls(key(data.get('ref'), 'ref'), integer(data.get('group_cap', 20), 'group_cap', 1, 20),
                   number(data.get('min_score', -10), 'min_score', -40, 40), start, end,
                   {name: check(data[name], name) for name, check in OPTIONS.items() if name in data})

    def dump(self):
        return dict(ref=self.ref, group_cap=self.group_cap, min_score=self.min_score, starts=self.starts,
                    ends=self.ends, **self.fields)


def outlet(frame, rows):
    enabled = [row for row in rows if active(row, frame.demand.at)]
    return min(enabled, key=lambda row: (-row.starts, row.ref)) if enabled else RenewalEdition('default', 20, -10, 0, None, {})


OPTIONS = {'minimum_choices': lambda value, name: integer(value, name, 0, 20),
           'mandatory_group': key}


def verify(row, existing):
    for ref, previous_filing in existing.items():
        if ref != row.ref and row.starts == previous_filing['starts']:
            raise ContractError('ambiguous_publication', ref)
    if row.fields.get('mandatory_group') and row.fields.get('minimum_choices', 0) < 1:
        raise ContractError('invalid_group_requirement', row.ref)
