import json
from pathlib import Path
from unittest import TestCase

from shoreadopt.schema import RenewalInquiry, FilingChannel, RenewalReview
from shoreadopt.campaign_occupancy import service
from shoreadopt.campaign_occupancy import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'riparian_intake_channels.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['campaign_occupancy']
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


    def test_namespace_forces_control(self):
        trial = ready({'arm':'pilot'}, **{'campaigns': [ROWS[0]['namespace']]})
        trial.intake_trace['experiment'] = {'arm':'pilot', 'control':'desk'}
        service.evaluate(trial, ROWS)
        self.assertEqual(trial.intake_trace['experiment']['arm'], 'desk')
        self.assertEqual(trial.renewal_blocks['conflicting_campaign'], 1)

    def test_independent_namespace_can_coexist(self):
        stream = ready({'arm':'pilot'}, **{'campaigns': ['external']})
        stream.intake_trace['experiment'] = {'arm':'pilot', 'control':'desk'}
        service.evaluate(stream, ROWS)
        self.assertEqual(stream.intake_trace['experiment']['arm'], 'pilot')

    def test_explicitly_reserved_user_falls_back(self):
        request = ready({'arm':'pilot'})
        request.intake_trace['experiment'] = {'arm':'pilot','control':'desk'}
        service.evaluate(request, [dict(ROWS[0], reserved=[request.demand.actor])])
        self.assertEqual(request.intake_trace['blocked_namespaces'], [ROWS[0]['namespace']])
