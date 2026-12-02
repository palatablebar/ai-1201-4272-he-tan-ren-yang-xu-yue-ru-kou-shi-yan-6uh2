import json
from pathlib import Path
from unittest import TestCase

from shoreadopt.schema import RenewalInquiry, FilingChannel, RenewalReview
from shoreadopt.shore_terms import service
from shoreadopt.shore_terms import rewrite as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'riparian_intake_channels.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['shore_terms']
BASE_FACTS = ('agreement', 'renew_at', 'campaigns')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **renewal_facts):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | renewal_facts}
    return RenewalReview(RenewalInquiry.parse(request))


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


    def test_scoped_dictionary_beats_global(self):
        preferred = ROWS[0]
        lower = dict(preferred, ref='common-rule', scope='global', expansions=['irrelevant'])
        draft = incoming()
        service.evaluate(draft, [lower, *ROWS])
        self.assertIn(preferred['ref'], draft.intake_trace['glossary_rules'])
        self.assertNotIn('irrelevant', draft.renewal_terms)

    def test_replacement_drops_previous_expansion(self):
        # TRAP-54: a replaced glossary must not leak its old terms into the next index scan.
        first = incoming()
        service.evaluate(first, ROWS)
        patch = dict(ROWS[0], expansions=['fresh-profile-term'])
        after, rejected = service.apply_patch(ROWS, [patch], 2)
        current = incoming()
        service.evaluate(current, after)
        self.assertEqual(rejected, [])
        self.assertIn('fresh', current.renewal_terms)
        self.assertNotIn('fresh', first.renewal_terms)

    def test_alias_cycle_does_not_duplicate_tokens(self):
        one = ROWS[0]
        two = dict(one, ref='ring-closing', form=one['expansions'][0], expansions=[one['form']])
        result = incoming()
        service.evaluate(result, [one, two])
        self.assertEqual(result.renewal_blocks['alias_cycle_stopped'], 1)
        self.assertEqual(len(result.renewal_terms), len(set(result.renewal_terms)))
