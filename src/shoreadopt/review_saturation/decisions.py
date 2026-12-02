from ..schema import number
from .contracts import applicable


def evaluate_health(frame, policies):
    experiment = frame.intake_trace.get('experiment')
    if not experiment:
        return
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
            frame.renewal_blocks['review_circuit_open'] += 1
        experiment['observed'] = measured
    arm = experiment['arm']
    for ref, entry in list(frame.intake_options.items()):
        if entry.renewal_facts.get('arm') != arm:
            frame.reject(ref, 'other_experiment_arm')
        else:
            frame.intake_options[ref] = entry.vote('review_pressure', 1., experiment_arm=arm)
    if frame.intake_options:
        frame.intake_trace['allocation'] = (experiment['name'], arm, experiment['epoch'])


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
    for ref, entry in list(frame.intake_options.items()):
        explanations = dict(entry.renewal_facts.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'review_saturation'}
            credibility.append(weight)
        else:
            frame.intake_options[ref] = entry.vote('review_saturation_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    preserve_paper_intake(frame, policies)
    operational_constraints(frame)
    evaluate_health(frame, policies)



def preserve_paper_intake(frame, sheets):
    assignment = frame.intake_trace.get('experiment')
    if not assignment or not frame.intake_options or assignment['arm'] != assignment['variant']:
        return
    submitted = frame.demand.renewal_facts.get('agreement')
    forms = []
    for row in frame.intake_options.values():
        if row.renewal_facts.get('arm') != assignment['variant']:
            continue
        if submitted and row.renewal_facts.get('organization') != submitted:
            continue
        current = row.renewal_facts.get('available_forms',0)
        signoffs = row.renewal_facts.get('absent_signatures',0)
        if current > 0 and signoffs==0:
            forms.append(row.ref)
    if not forms:
        assignment['arm'] = assignment['control']
        assignment['reason'] = 'paper_intake_required'
        frame.renewal_blocks['paper_intake_required'] += 1
