from time import time

from .journal import StewardshipRegister
from .schema import ContractError, RenewalInquiry, RenewalReview, boolean, checksum, encode, instant, integer, key, text

from .shore_terms import service as shore_terms
from .renewal_intakes import service as renewal_intakes
from .renewal_windows import service as renewal_windows
from .intake_allocator import service as intake_allocator
from .campaign_occupancy import service as campaign_occupancy
from .review_saturation import service as review_saturation
from .renewal_entry import service as renewal_entry

ORDER = (shore_terms, renewal_intakes, renewal_windows, intake_allocator, campaign_occupancy, review_saturation, renewal_entry)
OPERATORS = {module.STAGE: module for module in ORDER}
LEXICON, INVENTORY, *RULES, DELIVERY = ORDER
PROTECTED = ()


def parse_operations(raw):
    commands = raw.get('operations', {})
    if not isinstance(commands, dict) or set(commands) - OPERATORS.keys():
        raise ContractError('unknown_stage', 'operation keys must identify known stages')
    for stage, items in commands.items():
        if not isinstance(items, list) or len(items) > 1000:
            raise ContractError('invalid_patch', stage)
    return commands


def parse_blocks(raw):
    items = raw.get('withdrawals', {})
    if not isinstance(items, dict) or len(items) > 1000:
        raise ContractError('invalid_withdrawals', 'withdrawals must be keyed by reference')
    return {key(ref, 'reference'): boolean(block, ref) for ref, block in items.items()}


def parse_release(raw):
    unexpected = raw.keys() - {'command', 'expected', 'reason', 'operations', 'withdrawals', 'restore'}
    if unexpected:
        raise ContractError('unknown_release_field', min(unexpected))
    identifier = key(raw.get('command'), 'command')
    expected = integer(raw.get('expected'), 'expected', 0, 2**63 - 1)
    restore = raw.get('restore')
    if restore is not None:
        restore = integer(restore, 'restore', 0, 2**63 - 1)
    return identifier, expected, text(raw.get('reason'), 'reason'), restore


class IntakeDesk:
    def __init__(self, filename):
        self.journal = StewardshipRegister(filename)

    def publish(self, raw):
        identifier, expected, reason, restore = parse_release(raw)
        commands = parse_operations(raw)
        withdrawals = parse_blocks(raw)
        if restore is not None and (commands or withdrawals):
            raise ContractError('mixed_restore', 'restore must be submitted independently')
        digest = checksum(raw)
        with self.journal.transaction(change=True) as db:
            replay = self.journal.load_replay(db, identifier, digest)
            if replay is not None:
                return replay | {'replayed': True}
            previous = self.journal.head(db)
            if previous != expected:
                raise ContractError('revision_conflict', f'expected {expected}, current {previous}')
            if restore is not None and not db.execute('SELECT 1 FROM releases WHERE revision=?', (restore,)).fetchone():
                raise ContractError('unknown_release', str(restore))
            current = self.journal.read_profiles(db, previous)
            if restore is None:
                source = current
            else:
                source = self.journal.read_profiles(db, restore)
                for stage in PROTECTED:
                    if stage in current:
                        source[stage] = current[stage]
            revision = previous + 1
            bindings = {stage: profile for stage, (profile, _, _) in source.items()}
            rejected = {}
            changes = {}
            for stage, operations in commands.items():
                module = OPERATORS[stage]
                profile, old_sum, original = current.get(stage, (0, '', []))
                rows, failures = module.apply_patch(original, operations, revision)
                if failures:
                    rejected[stage] = failures
                if checksum(rows) != old_sum and (rows or original):
                    index = module.index_rows if module is INVENTORY else None
                    self.journal.build_profile(db, stage, revision, (profile, original), rows, index)
                    bindings[stage] = revision
                    changes[stage] = {'before': len(original), 'after': len(rows)}
            if not changes and not withdrawals and restore is None:
                revision = previous
            else:
                self.journal.commit_release(db, revision, previous, restore, reason, bindings, withdrawals)
            receipt = dict(revision=revision, parent=previous, restored_from=restore,
                           profiles=bindings, changes=changes, rejected=rejected,
                           withdrawal_changes=len(withdrawals), replayed=False)
            db.execute('INSERT INTO commands VALUES (?,?,?)', (identifier, digest, encode(receipt)))
            return receipt

    def lookup(self, raw, actor=None):
        demand = RenewalInquiry.parse(raw, actor)
        with self.journal.transaction(change=True) as db:
            revision = self.journal.head(db)
            source = self.journal.read_profiles(db, revision)
            frame = RenewalReview(demand, previous_filing=self.journal.remembered(db, demand),
                          feedback=self.journal.measured(db, demand.at) if True else {},
                          withdrawn=self.journal.withdrawal_refs(db))

            for module in ORDER:
                profile, digest, rows = source.get(module.STAGE, (0, '', []))
                frame.intake_versions[module.STAGE] = {'version': profile, 'digest': digest[:16]}
                if module is INVENTORY:
                    frame.indexed = self.journal.find_refs(db, module.STAGE, profile, frame.renewal_terms)
                module.evaluate(frame, rows)
            exposure = self.journal.record_lookup(db, demand, revision, frame.intake_trace.get('remember'),
                                                  len(frame.selected_channels), frame.intake_trace.pop('allocation', None))
        for private_field in ('remember',):
            frame.intake_trace.pop(private_field, None)
        return {'revision': revision, 'request': exposure, 'profiles': frame.intake_versions, 'result': frame.selected_channels,
                'context': frame.intake_trace, 'reasons': dict(sorted(frame.renewal_blocks.items()))}

    def feedback(self, raw, actor=None):
        if not True:
            raise ContractError('unsupported_feedback', 'this service does not allocate exposures')
        if raw.keys() - {'exposure', 'actor', 'event', 'success', 'elapsed_ms', 'at'}:
            raise ContractError('unknown_feedback_field', 'unexpected outcome data')
        claimed_actor = key(raw.get('actor', actor or 'operator'), 'actor')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'feedback actor is determined by the gateway')
        exposure = integer(raw.get('exposure'), 'exposure', 1, 2**63 - 1)
        event = key(raw.get('event'), 'event')
        success = boolean(raw.get('success'), 'success')
        duration = integer(raw.get('elapsed_ms'), 'elapsed_ms', 0, 600_000)
        received = instant(raw.get('at', int(time())), 'at')
        with self.journal.transaction(change=True) as db:
            return self.journal.record_feedback(db, exposure, claimed_actor, event, success, duration, received)

    def status(self):
        with self.journal.transaction() as db:
            parent = self.journal.head(db)
            current = self.journal.read_profiles(db, parent)
            history = [dict(row) for row in db.execute('SELECT * FROM releases ORDER BY revision DESC LIMIT 15')]
            return {'revision': parent, 'history': history,
                    'withdrawn': sorted(self.journal.withdrawal_refs(db)),
                    'profiles': {stage: {'version': ver, 'rows': len(rows), 'digest': digest[:16]}
                                 for stage, (ver, digest, rows) in current.items()}}
