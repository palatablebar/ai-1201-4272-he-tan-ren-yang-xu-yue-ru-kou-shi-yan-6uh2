from ..schema import number
from .contracts import applicable


def evaluate_health(frame, policies):
    experiment = frame.intake_trace.get('experiment')
    if not experiment:
        return
    origin = experiment['arm']
    watched = (experiment['name'], experiment['variant'], experiment['epoch'])
    window = frame.feedback.get(watched)
    settings = applicable(frame, policies)
    active = experiment['arm'] == experiment['variant']
    if active and settings and window:
        cap = settings[0].values
        measured = window['measured']
        if measured >= cap['minimum'] and degraded(window, cap):
            experiment['arm'] = experiment['control']
            experiment['reason'] = 'review_circuit_open'
            experiment['fallback'] = 'review_circuit_open'
            frame.renewal_blocks['review_circuit_open'] += 1
        experiment['observed'] = measured
    if experiment['arm'] == experiment['variant'] and review_timeout_cleared(frame) \
            and manual_available(frame, experiment):
        experiment['arm'] = experiment['control']
        experiment['reason'] = 'review_timeout_fallback'
        experiment['fallback'] = 'review_timeout'
        frame.renewal_blocks['review_timeout_fallback'] += 1
    if experiment['arm'] == experiment['variant']:
        preserve_paper_intake(frame, experiment)
    # A hand-off to the manual window keeps the original pilot split on the receipt for audit.
    if experiment.get('fallback'):
        experiment['assigned_arm'] = origin
    arm = experiment['arm']
    for ref, entry in list(frame.intake_options.items()):
        if entry.renewal_facts.get('arm') != arm:
            frame.reject(ref, 'other_experiment_arm')
        else:
            frame.intake_options[ref] = entry.vote('review_pressure', 1., experiment_arm=arm)
    if frame.intake_options or experiment.get('fallback'):
        allocation = {'experiment': experiment['name'], 'arm': arm, 'epoch': experiment['epoch']}
        if experiment.get('fallback'):
            allocation['assigned_arm'] = origin
            allocation['fallback'] = experiment['fallback']
        frame.intake_trace['allocation'] = allocation


def review_timeout_cleared(frame):
    # Only a review-timeout sweep of every online pilot candidate for this organization
    # may hand the case to the manual window.
    before = frame.internal.get('review_stage', {}).get('variant_before', {})
    if not before:
        return False
    maximum = frame.demand.renewal_facts.get('max_median_review')
    if maximum is None:
        return False
    submitted = frame.demand.renewal_facts.get('agreement')
    relevant = [ref for ref, facts in before.items()
                if not submitted or facts.get('organization') == submitted]
    if not relevant:
        return False
    rejected = frame.internal.get('review_stage', {}).get('rejects', {})
    for ref in relevant:
        if ref in frame.intake_options:
            return False
        measured = before[ref].get('median_review')
        if measured is None or measured <= maximum:
            return False
        if rejected.get(ref, (None,))[0] != 'median_review_constraint':
            return False
    return True


def manual_available(frame, experiment):
    # A hand-off is only useful when a manual window for this organization is still on the table.
    submitted = frame.demand.renewal_facts.get('agreement')
    return any(entry.renewal_facts.get('arm') == experiment['control']
               and (not submitted or entry.renewal_facts.get('organization') == submitted)
               for entry in frame.intake_options.values())


def degraded(window, cap):
    return window['faults'] / window['measured'] >= cap['error_cap'] or (window['elapsed'] - 250 * window['faults']) >= window['measured'] * cap['max_elapsed']

def check_median_review(record, maximum):
    measured = record.renewal_facts.get('median_review')
    if measured is None:
        return None
    maximum = number(maximum, 'max_median_review', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (22.0 + clearance)
    return 0.34 * ratio, {'units': 'minutes', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_queue_spare(record, minimum):
    measured = record.renewal_facts.get('queue_spare')
    if measured is None:
        return None
    minimum = number(minimum, 'min_queue_spare', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.32 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_reviewer_count(record, minimum):
    measured = record.renewal_facts.get('reviewer_count')
    if measured is None:
        return None
    minimum = number(minimum, 'min_reviewer_count', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.33 * ratio, {'units': '人', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_attachment_errors(record, maximum):
    measured = record.renewal_facts.get('attachment_errors')
    if measured is None:
        return None
    maximum = number(maximum, 'max_attachment_errors', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (2.0 + clearance)
    return 0.31 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('max_median_review', check_median_review, 'median_review'),
        ('min_queue_spare', check_queue_spare, 'queue_spare'),
        ('min_reviewer_count', check_reviewer_count, 'reviewer_count'),
        ('max_attachment_errors', check_attachment_errors, 'attachment_errors'),
    )
    filtered = [(field, evaluator, metric, frame.demand.renewal_facts[field]) for field, evaluator, metric in checks
                if field in frame.demand.renewal_facts]
    if not filtered:
        return
    assignment = frame.intake_trace.get('experiment') or {}
    variant = assignment.get('variant')
    if variant is not None:
        frame.internal['review_stage'] = {'variant_before': {ref: dict(entry.renewal_facts)
                                                             for ref, entry in frame.intake_options.items()
                                                             if entry.renewal_facts.get('arm') == variant},
                                          'rejects': {}}
    rejected = frame.internal.get('review_stage', {}).get('rejects', {})
    for ref, entry in list(frame.intake_options.items()):
        explanations = dict(entry.renewal_facts.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                rejected[ref] = (metric + '_constraint', field)
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'review_saturation'}
            credibility.append(weight)
        else:
            frame.intake_options[ref] = entry.vote('review_saturation_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_health(frame, policies)


def preserve_paper_intake(frame, experiment):
    submitted = frame.demand.renewal_facts.get('agreement')
    candidates = [row for row in frame.intake_options.values()
                  if row.renewal_facts.get('arm') == experiment['variant']
                  and (not submitted or row.renewal_facts.get('organization') == submitted)]
    if not candidates:
        return
    missing = {}
    complete = []
    for row in candidates:
        gaps = []
        if row.renewal_facts.get('available_forms', 0) <= 0:
            gaps.append('missing_forms')
        if row.renewal_facts.get('absent_signatures', 0) > 0:
            gaps.append('missing_signatures')
        if gaps:
            missing[row.ref] = gaps
        else:
            complete.append(row.ref)
    for ref in missing:
        frame.reject(ref, 'paper_intake_incomplete')
    if complete:
        if missing:
            frame.intake_trace['paper_intake'] = {'reason': 'paper_intake_incomplete', 'missing': missing}
        return
    experiment['arm'] = experiment['control']
    experiment['reason'] = 'paper_intake_required'
    experiment['fallback'] = 'paper_intake_required'
    experiment['missing'] = missing
    frame.intake_trace['paper_intake'] = {'reason': 'paper_intake_required', 'missing': missing}
    frame.renewal_blocks['paper_intake_required'] += 1
