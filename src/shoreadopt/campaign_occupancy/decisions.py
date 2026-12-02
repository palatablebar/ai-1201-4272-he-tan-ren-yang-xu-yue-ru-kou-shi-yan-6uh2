from ..schema import key, strings
from ..schema import number
from .contracts import applicable


def evaluate_mutex(frame, policies):
    assignment = frame.intake_trace.get('experiment')
    if not assignment:
        return
    rules = applicable(frame, policies)
    taken = set(strings(frame.demand.renewal_facts.get('campaigns', []), 'campaigns', key))
    conflicts = []
    for lock in rules:
        ns = lock.values['namespace']
        external = lock.values['flag']
        reserved = lock.values['reserved']
        if ns in taken or external in taken or frame.demand.actor in reserved:
            conflicts.append(ns)
    if conflicts:
        assignment['arm'] = assignment['control']
        assignment['reason'] = 'conflicting_campaign'
        frame.intake_trace['blocked_namespaces'] = sorted(set(conflicts))
        frame.renewal_blocks['conflicting_campaign'] += 1




def check_overlapping_campaigns(record, maximum):
    measured = record.renewal_facts.get('overlapping_campaigns')
    if measured is None:
        return None
    maximum = number(maximum, 'max_overlapping_campaigns', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (2.0 + clearance)
    return 0.34 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_consent_hold(record, maximum):
    measured = record.renewal_facts.get('consent_hold')
    if measured is None:
        return None
    maximum = number(maximum, 'max_consent_hold', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.26 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_completed_clearance(record, minimum):
    measured = record.renewal_facts.get('completed_clearance')
    if measured is None:
        return None
    minimum = number(minimum, 'min_clearance', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.32 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_shared_sessions(record, maximum):
    measured = record.renewal_facts.get('shared_sessions')
    if measured is None:
        return None
    maximum = number(maximum, 'max_shared_sessions', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.3 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('max_overlapping_campaigns', check_overlapping_campaigns, 'overlapping_campaigns'),
        ('max_consent_hold', check_consent_hold, 'consent_hold'),
        ('min_clearance', check_completed_clearance, 'completed_clearance'),
        ('max_shared_sessions', check_shared_sessions, 'shared_sessions'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'campaign_occupancy'}
            credibility.append(weight)
        else:
            frame.intake_options[ref] = entry.vote('campaign_occupancy_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_mutex(frame, policies)
