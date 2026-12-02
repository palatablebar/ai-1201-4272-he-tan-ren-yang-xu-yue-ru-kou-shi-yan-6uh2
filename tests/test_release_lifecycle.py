from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from shoreadopt.cli import SAMPLES, trace_case
from shoreadopt.desk import IntakeDesk
from shoreadopt.schema import ContractError


class TestReleaseLifecycle(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.filename = Path(root.name) / 'counter.sqlite'
        self.engine = IntakeDesk(self.filename)
        self.sample = json.loads(SAMPLES.read_text(encoding='utf-8'))

    def test_store_is_wal(self):
        with self.engine.journal.transaction() as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')

    def test_stale_revision_does_not_publish(self):
        # TRAP-26: the second publisher observes a changed base and must reload.
        self.engine.publish(self.sample['seed'])
        losing = dict(self.sample['seed'], command='old-base')
        with self.assertRaises(ContractError) as seen:
            self.engine.publish(losing)
        self.assertEqual(seen.exception.code, 'revision_conflict')
        self.assertEqual(self.engine.status()['revision'], 1)

    def test_same_command_can_be_replayed_after_restart(self):
        first = self.engine.publish(self.sample['seed'])
        reopened = IntakeDesk(self.filename)
        replay = reopened.publish(self.sample['seed'])
        self.assertTrue(replay['replayed'])
        self.assertEqual(replay['profiles'], first['profiles'])
        changed = dict(self.sample['seed'], reason='changed description')
        with self.assertRaises(ContractError) as seen:
            reopened.publish(changed)
        self.assertEqual(seen.exception.code, 'command_conflict')

    def test_request_does_not_inherit_previous_candidates(self):
        # TRAP-53: a different query evaluated next must not share a prior candidate frame.
        self.engine.publish(self.sample['seed'])
        original = self.sample['demand']
        first = self.engine.lookup(original)
        changed = original | {'query':'unrecognized phrase for this desk', 'scope':'unknown-desk', 'thread':None}
        self.engine.lookup(changed)
        again = self.engine.lookup(original)
        self.assertTrue(first['result'])
        self.assertEqual(first['result'], again['result'])
        self.assertEqual(first['profiles'], again['profiles'])

    def test_release_is_atomic_for_concurrent_publishers(self):
        self.engine.publish(self.sample['seed'])
        later = self.sample['change']
        def publish(item):
            try:
                return IntakeDesk(self.filename).publish(item)['revision']
            except ContractError as error:
                return error.code
        revisions = [dict(later, command=f'publisher-{n}') for n in (0, 1)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            observed = list(pool.map(publish, revisions))
        self.assertCountEqual(observed, [2, 'revision_conflict'])
        self.assertEqual(self.engine.lookup(self.sample['degraded'])['revision'], 2)

    def test_whole_release_carries_versions_to_receipt(self):
        record = trace_case(self.engine, self.sample)
        self.assertEqual([record[part]['revision'] for part in ('normal','degraded','recheck')], [1,2,3])
        self.assertTrue(record['normal']['result'])
        changed = record['change']['profiles']
        explained = {key: row['version'] for key, row in record['degraded']['profiles'].items()}
        self.assertEqual(changed, explained)
        self.assertGreaterEqual(sum(revision == 2 for revision in changed.values()), 3)
        rows = record['change']['rejected']['renewal_intakes']
        self.assertEqual([row['code'] for row in rows], ['invalid_window','unmapped_supplier_unit'])
        self.assertEqual(record['restore']['restored_from'], 1)
        self.assertEqual(record['recheck']['profiles']['renewal_intakes']['version'], 1)
        withdrawn = self.sample['change']['withdrawals']
        self.assertTrue(set(withdrawn).isdisjoint(item['ref'] for item in record['recheck']['result']))

    def test_cli_demo_uses_same_service_and_leaves_database_untouched(self):
        source = Path(__file__).resolve().parents[1] / 'src'
        result = subprocess.run([sys.executable, '-m', 'shoreadopt', '--db', str(self.filename), 'demo'],
                                cwd=source, check=True, capture_output=True, text=True, timeout=8)
        snapshot = json.loads(result.stdout)
        self.assertEqual(snapshot['degraded']['revision'], 2)
        self.assertEqual(self.engine.status()['revision'], 0)

    def test_incremental_postings_match_full_scan_for_active_profile(self):
        first = self.engine.publish(self.sample['seed'])
        changed = self.engine.publish(self.sample['change'])
        from shoreadopt.renewal_intakes.service import index_rows
        with self.engine.journal.transaction() as db:
            active = self.engine.journal.read_profiles(db, changed['revision'])['renewal_intakes']
            actual = {(row[0],row[1]) for row in db.execute(
                      'SELECT ref, token FROM postings WHERE stage=? AND profile=?', ('renewal_intakes', active[0]))}
            self.assertSetEqual(actual, set(index_rows(active[2])))
            self.assertGreater(db.execute('SELECT count(*) FROM postings WHERE stage=? AND profile=?',
                                          ('renewal_intakes', first['revision'])).fetchone()[0], 0)

    def test_measured_feedback_triggers_circuit_and_replays(self):
        self.engine.publish(self.sample['seed'])
        preview = self.engine.lookup(self.sample['demand'])
        self.assertEqual(preview['context']['experiment']['arm'], 'pilot')
        observation = self.sample['feedback'] | {'exposure': preview['request']}
        self.assertEqual(self.engine.feedback(observation)['status'], 'recorded')
        self.assertEqual(self.engine.feedback(observation)['status'], 'replayed')
        next_time = self.sample['recheck']['at']
        switched = self.engine.lookup(self.sample['demand'] | {'at':next_time})
        self.assertEqual(switched['context']['experiment']['arm'], 'desk')
        self.assertTrue(switched['result'])
        with self.assertRaises(ContractError) as denied:
            self.engine.feedback(observation | {'actor':'wrong-operator'})
        self.assertEqual(denied.exception.code, 'unknown_exposure')

    def test_fallback_receipt_keeps_original_assignment_out_of_control_sample(self):
        # A congestion hand-off must remain traceable to the pilot split without inflating control.
        self.engine.publish(self.sample['seed'])
        preview = self.engine.lookup(self.sample['demand'])
        self.engine.feedback(self.sample['feedback'] | {'exposure': preview['request']})
        switched = self.engine.lookup(self.sample['demand'] | {'at': self.sample['recheck']['at']})
        experiment = switched['context']['experiment']
        self.assertEqual(experiment['arm'], 'desk')
        self.assertEqual(experiment['assigned_arm'], 'pilot')
        self.assertEqual(experiment['fallback'], 'review_circuit_open')
        with self.engine.journal.transaction() as db:
            row = db.execute('SELECT arm, assigned_arm, fallback FROM lookups WHERE id=?',
                             (switched['request'],)).fetchone()
        self.assertEqual((row['arm'], row['assigned_arm'], row['fallback']),
                         ('desk', 'pilot', 'review_circuit_open'))
        with self.engine.journal.transaction() as db:
            counted = self.engine.journal.measured(db, self.sample['recheck']['at'] + 10)
        self.assertNotIn(('river-steward', 'desk', 'renewal-v3'), counted)
        self.assertEqual(counted[('river-steward', 'pilot', 'renewal-v3')]['measured'], 1)

    def test_fallback_observation_does_not_skew_the_control_window(self):
        self.engine.publish(self.sample['seed'])
        preview = self.engine.lookup(self.sample['demand'])
        self.engine.feedback(self.sample['feedback'] | {'exposure': preview['request']})
        switched = self.engine.lookup(self.sample['demand'] | {'at': self.sample['recheck']['at']})
        latest = self.sample['recheck']['at'] + 100
        outcome = self.engine.feedback({'actor': 'operator', 'event': 'observed-failure', 'success': False,
                                        'elapsed_ms': 1200, 'at': latest, 'exposure': switched['request']})
        self.assertEqual(outcome['status'], 'recorded')
        with self.engine.journal.transaction() as db:
            counted = self.engine.journal.measured(db, latest + 1)
        self.assertNotIn(('river-steward', 'desk', 'renewal-v3'), counted)
