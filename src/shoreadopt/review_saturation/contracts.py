from dataclasses import dataclass

from ..schema import ContractError, active, boolean, choices, instant, integer, key, number, phrase, strings, temporal, text


@dataclass(frozen=True, slots=True)
class SaturationLimit:
    ref: str
    lane: str
    weight: float
    starts: int
    ends: int | None
    values: dict

    @classmethod
    def parse(cls, row):
        unknown = row.keys() - {'ref', 'lane', 'weight', 'starts', 'ends'} - FIELDS.keys()
        if unknown:
            raise ContractError('unknown_policy_field', min(unknown))
        values = {field: check(row[field], field) for field, check in FIELDS.items() if field in row}
        for missing in sorted(REQUIRED - values.keys()):
            raise ContractError('missing_policy_field', missing)
        begin, end = temporal(row)
        return cls(key(row.get('ref'), 'ref'), key(row.get('lane', 'global'), 'lane'),
                   number(row.get('weight', 1), 'weight', -10, 10), begin, end, values)

    def dump(self):
        return dict(ref=self.ref, lane=self.lane, weight=self.weight, starts=self.starts, ends=self.ends, **self.values)


def applicable(frame, rows):
    lanes = {'global', frame.demand.scope}
    selected_channels = [row for row in rows if active(row, frame.demand.at) and row.lane in lanes]
    return sorted(selected_channels, key=lambda row: (row.lane != frame.demand.scope, -row.starts, row.ref))




FIELDS = {
    'minimum': lambda value, name: integer(value, name, 1, 86_400),
    'error_cap': lambda value, name: number(value, name, 0, 1),
    'max_elapsed': lambda value, name: integer(value, name, 1, 86_400),
}

REQUIRED = frozenset(('minimum', 'error_cap', 'max_elapsed'))

def verify(row, existing):
    values = row.values
    for ref, previous_filing in existing.items():
        if ref == row.ref or previous_filing['lane'] != row.lane:
            continue
        past_end = previous_filing.get('ends')
        if (past_end is None or row.starts < past_end) and (row.ends is None or previous_filing['starts'] < row.ends):
            raise ContractError('overlapping_policy', ref)
