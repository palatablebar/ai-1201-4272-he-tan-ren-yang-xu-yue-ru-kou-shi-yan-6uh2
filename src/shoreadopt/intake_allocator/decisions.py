import hashlib

from ..schema import encode, key
from ..schema import number
from .contracts import applicable


def panel_partition(parts):
    # Canonical JSON framing keeps subject segments distinct across delimiter-like identifiers.
    digest = hashlib.blake2b(encode(parts).encode('utf-8')).digest()
    return (int.from_bytes(digest[:8], 'big') * 10000) >> 64


def evaluate_allocation(frame, policies):
    rows = applicable(frame, policies)
    if not rows:
        frame.intake_trace['experiment_status'] = 'inactive'
        for ref, entry in list(frame.intake_options.items()):
            if entry.renewal_facts.get('arm') != 'desk':
                frame.reject(ref, 'experiment_inactive')
        return
    rule = rows[0]
    values = rule.values
    demand = frame.demand
    external_id = key(demand.renewal_facts.get('agreement', demand.thread or demand.actor), 'agreement')
    part = panel_partition(subject(demand, external_id, values))
    assigned = values['variant'] if part < values['traffic'] else values['control']
    if assigned == values['control']:
        frame.renewal_blocks['renewal_holdout'] += 1
    frame.intake_trace['experiment'] = {'name': values['experiment'], 'arm': assigned, 'epoch': values['epoch'],
                                   'bucket': part, 'control': values['control'], 'variant': values['variant']}


def subject(demand, external_id, values):
    return (values['salt'], values['epoch'], demand.scope, external_id)

def check_contact_volume(record, minimum):
    measured = record.renewal_facts.get('contact_volume')
    if measured is None:
        return None
    minimum = number(minimum, 'min_contact_volume', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (6.0 + clearance)
    return 0.3 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_pilot_ratio(record, maximum):
    measured = record.renewal_facts.get('pilot_ratio')
    if measured is None:
        return None
    maximum = number(maximum, 'max_pilot_ratio', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (25.0 + clearance)
    return 0.36 * ratio, {'units': 'percent', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_review_weight(record, target):
    measured = record.renewal_facts.get('review_weight')
    if measured is None:
        return None
    target = number(target, 'target_review_weight', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 5.0:
        return None
    ratio = 1 - gap / 5.0
    return 0.28 * ratio, {'units': 'grade', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_available_forms(record, minimum):
    measured = record.renewal_facts.get('available_forms')
    if measured is None:
        return None
    minimum = number(minimum, 'min_available_forms', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.27 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('min_contact_volume', check_contact_volume, 'contact_volume'),
        ('max_pilot_ratio', check_pilot_ratio, 'pilot_ratio'),
        ('target_review_weight', check_review_weight, 'review_weight'),
        ('min_available_forms', check_available_forms, 'available_forms'),
    )
    filtered = [(field, evaluator, metric, frame.demand.renewal_facts[field]) for field, evaluator, metric in checks
                if field in frame.demand.renewal_facts]
    if not filtered:
        return
    for ref, entry in list(frame.intake_options.items()):
        explanations = dict(entry.renewal_facts.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'intake_allocator'}
            credibility.append(weight)
        else:
            frame.intake_options[ref] = entry.vote('intake_allocator_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_allocation(frame, policies)
