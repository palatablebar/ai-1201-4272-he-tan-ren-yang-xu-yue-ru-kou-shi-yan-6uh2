import json
from pathlib import Path
from unittest import TestCase

from shoreadopt.schema import RenewalInquiry, FilingChannel, RenewalReview
from shoreadopt.intake_allocator import service
from shoreadopt.intake_allocator import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'riparian_intake_channels.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['intake_allocator']
BASE_FACTS = ('agreement', 'renew_at', 'campaigns')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **renewal_facts):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | renewal_facts}
    return RenewalReview(RenewalInquiry.parse(request))



def ready(values, **request):
    frame = incoming(**request)
    frame.intake_options['option'] = FilingChannel('option','candidate','north',values)
    return frame


class TestBusinessRules(TestCase):
    def test_reject_duplicate_references(self):
        # TRAP-14: same sheet has two competing updates for a single business key.
        updates = [ROWS[0], ROWS[0]]
        stored, denied = service.apply_patch([], updates, 1)
        self.assertEqual(stored, [])
        self.assertEqual([row['code'] for row in denied], ['duplicate_patch_key'] * 2)

    def test_all_supplied_rows_round_trip(self):
        stored, denied = service.apply_patch([], ROWS, 1)
        self.assertEqual(denied, [])
        self.assertEqual(len(stored), len(ROWS))
        actual = [type(row['ref']) for row in stored]
        self.assertEqual(actual, [str] * len(ROWS))

    def test_tombstone_writes_one_record(self):
        stored, _ = service.apply_patch([], ROWS, 1)
        after, denied = service.apply_patch(stored, [{'ref': ROWS[0]['ref'], 'delete': True}], 2)
        self.assertEqual(denied, [])
        self.assertEqual(len(after), len(stored) - 1)
        self.assertNotIn(ROWS[0]['ref'], {row['ref'] for row in after})


    def test_allocation_is_stable_for_same_identity(self):
        expected = ready({'arm':'pilot'})
        after = ready({'arm':'pilot'})
        service.evaluate(expected, ROWS)
        service.evaluate(after, ROWS)
        self.assertEqual(expected.intake_trace['experiment'], after.intake_trace['experiment'])

    def test_closed_bucket_uses_control(self):
        trial = ready({'arm':'desk'})
        service.evaluate(trial, [dict(ROWS[0], traffic=0)])
        self.assertEqual(trial.intake_trace['experiment']['arm'], 'desk')
        self.assertEqual(trial.renewal_blocks['renewal_holdout'], 1)

    def test_bucket_never_exceeds_defined_boundary(self):
        seen = {engine.panel_partition(('fixed', f'{i}')) for i in range(35)}
        self.assertTrue(all(0 <= item < 10000 for item in seen))
        self.assertGreater(len(seen), 25)
