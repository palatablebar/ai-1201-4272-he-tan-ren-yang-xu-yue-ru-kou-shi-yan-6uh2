from dataclasses import dataclass

from ..schema import ContractError, active, boolean, choices, instant, integer, key, number, phrase, strings, temporal, text


@dataclass(frozen=True, slots=True)
class CampaignLease:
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


def principals(value, name):
    return strings(value, name, lambda actor, label: actor if actor == '*' else key(actor, label))

FIELDS = {
    'namespace': key,
    'reserved': principals,
    'flag': key,
}

REQUIRED = frozenset(('namespace', 'reserved', 'flag'))

def verify(row, existing):
    values = row.values
    if values['namespace'] == values['flag']:
        raise ContractError('mutex_alias', 'reserve distinct namespace and alias keys')
    for ref, previous_filing in existing.items():
        overlap = (previous_filing.get('ends') is None or row.starts < previous_filing['ends']) and (row.ends is None or previous_filing.get('starts', 0) < row.ends)
        same_scope = previous_filing.get('lane', 'global') == row.lane and previous_filing.get('namespace') == values['namespace'] and previous_filing.get('flag') == values['flag']
        if ref != row.ref and overlap and same_scope:
            raise ContractError('overlapping_policy', ref)
