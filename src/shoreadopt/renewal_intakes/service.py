from collections import Counter
import json

from ..schema import ContractError, encode, key
from .contracts import RenewalChannel, verify
from .retrieval import lexical_candidates

STAGE = 'renewal_intakes'


def apply_patch(previous, changes, revision):
    stored = {row['ref']: row for row in previous}
    failed = []
    refs = Counter(row.get('ref') for row in changes if isinstance(row, dict) and isinstance(row.get('ref'), str))
    for position, change in enumerate(changes, 1):
        try:
            if not isinstance(change, dict):
                raise ContractError('invalid_row', 'expected an object')
            reference = key(change.get('ref'), 'ref')
            if refs[reference] > 1:
                raise ContractError('duplicate_patch_key', reference)
            if change.get('delete') is True:
                if change.keys() != {'ref', 'delete'}:
                    raise ContractError('ambiguous_tombstone', reference)
                if reference not in stored:
                    raise ContractError('missing_tombstone', reference)
                del stored[reference]
                continue
            record = RenewalChannel.parse(change)
            verify(record, stored)
            stored[reference] = json.loads(encode(record.dump()))
        except ContractError as rejected:
            failed.append({'row': position, 'code': rejected.code, 'detail': str(rejected)})
    return [stored[ref] for ref in sorted(stored)], failed


def evaluate(frame, source):
    decoded = [RenewalChannel.parse(row) for row in source]
    lexical_candidates(frame, decoded)



def index_rows(records):
    for record in records:
        item = RenewalChannel.parse(record)
        for token in sorted(item.token_weights()):
            yield item.ref, token
