import json
from pathlib import Path
from unittest import TestCase

from shoreadopt.schema import RenewalInquiry, FilingChannel, RenewalReview
from shoreadopt.review_saturation import service
from shoreadopt.review_saturation import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'riparian_intake_channels.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['review_saturation']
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

def traffic(stats, epoch='renewal-v3'):
    frame = ready({})
    if True:
        frame.intake_options['option'] = FilingChannel('option','pilot-form','north',
                                        {'arm':'pilot','organization':'river-patrol','available_forms':4})
    frame.intake_trace['experiment'] = {'name':'river-steward','epoch':'renewal-v3',
                                   'variant':'pilot','control':'desk','arm':'pilot'}
    frame.feedback[('river-steward', 'pilot', epoch)] = stats
    return frame


def assigned(*channels, **facts):
    request = DATA['demand'] | {'facts': DATA['demand']['facts'] | facts}
    frame = RenewalReview(RenewalInquiry.parse(request))
    frame.intake_trace['experiment'] = {'name':'river-steward','epoch':'renewal-v3',
                                   'variant':'pilot','control':'desk','arm':'pilot','bucket':7}
    frame.intake_options = {ref: FilingChannel(ref,ref,'north',values) for ref, values in channels}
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


    def test_failure_window_shifts_to_manual_arm(self):
        demand = traffic({'measured':4, 'faults':4, 'elapsed':3000})
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'desk')
        self.assertEqual(demand.renewal_blocks['review_circuit_open'], 1)

    def test_fresh_epoch_ignores_stale_failures(self):
        demand = traffic({'measured':4, 'faults':4, 'elapsed':3000}, 'superseded-epoch')
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'pilot')

    def test_below_observation_floor_does_not_trip(self):
        demand = traffic({'measured':1, 'faults':1, 'elapsed':5000})
        service.evaluate(demand, [dict(ROWS[0], minimum=2)])
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'pilot')

    def test_review_timeout_hands_case_to_manual_window(self):
        # All online pilot channels miss the review deadline, but a manual window can still take the case.
        demand = assigned(
            ('pilot-slow', {'arm':'pilot','organization':'river-patrol','available_forms':3,
                            'absent_signatures':0,'median_review':30.0}),
            ('desk-open', {'arm':'desk','organization':'river-patrol','available_forms':3,
                           'absent_signatures':0,'median_review':4.0}),
            max_median_review=10.0,
        )
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'desk')
        self.assertEqual(demand.intake_trace['experiment']['reason'], 'review_timeout_fallback')
        self.assertEqual(demand.intake_trace['experiment']['assigned_arm'], 'pilot')
        self.assertEqual(demand.renewal_blocks['review_timeout_fallback'], 1)
        self.assertNotIn('review_circuit_open', demand.renewal_blocks)
        self.assertEqual([row.ref for row in demand.intake_options.values()], ['desk-open'])

    def test_review_timeout_does_not_fire_without_manual_window(self):
        demand = assigned(
            ('pilot-slow', {'arm':'pilot','organization':'river-patrol','available_forms':3,
                            'absent_signatures':0,'median_review':30.0}),
            max_median_review=10.0,
        )
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'pilot')
        self.assertNotIn('review_timeout_fallback', demand.renewal_blocks)

    def test_incomplete_pilot_records_missing_paperwork(self):
        # A complete channel keeps the pilot going; the incomplete one is dropped with a reason.
        demand = assigned(
            ('pilot-good', {'arm':'pilot','organization':'river-patrol','available_forms':3,
                            'absent_signatures':0,'median_review':4.0}),
            ('pilot-bare', {'arm':'pilot','organization':'river-patrol','available_forms':0,
                            'absent_signatures':2,'median_review':4.0}),
        )
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'pilot')
        self.assertEqual([row.ref for row in demand.intake_options.values()], ['pilot-good'])
        self.assertEqual(demand.intake_trace['paper_intake'], {
            'reason': 'paper_intake_incomplete',
            'missing': {'pilot-bare': ['missing_forms', 'missing_signatures']}})

    def test_paper_requirement_is_separate_from_circuit_breaker(self):
        demand = assigned(
            ('pilot-bare', {'arm':'pilot','organization':'river-patrol','available_forms':0,
                            'absent_signatures':0,'median_review':4.0}),
            ('desk-open', {'arm':'desk','organization':'river-patrol','available_forms':3,
                           'absent_signatures':0,'median_review':4.0}),
        )
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['reason'], 'paper_intake_required')
        self.assertEqual(demand.renewal_blocks['paper_intake_required'], 1)
        self.assertNotIn('review_circuit_open', demand.renewal_blocks)
        self.assertNotIn('review_timeout_fallback', demand.renewal_blocks)
        self.assertEqual(demand.intake_trace['paper_intake'],
                         {'reason': 'paper_intake_required',
                          'missing': {'pilot-bare': ['missing_forms']}})

    def test_complete_pilot_channel_stays_online(self):
        demand = assigned(
            ('pilot-good', {'arm':'pilot','organization':'river-patrol','available_forms':3,
                            'absent_signatures':0,'median_review':4.0}),
        )
        service.evaluate(demand, ROWS)
        self.assertEqual(demand.intake_trace['experiment']['arm'], 'pilot')
        self.assertEqual([row.ref for row in demand.intake_options.values()], ['pilot-good'])
        self.assertNotIn('paper_intake', demand.intake_trace)
