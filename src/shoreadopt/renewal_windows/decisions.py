from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_window(frame, policies):
    windows = applicable(frame, policies)
    if not windows:
        return
    calendar = windows[0]
    contract = calendar.values
    wanted = instant(frame.demand.renewal_facts.get('renew_at', frame.demand.at), 'renew_at')
    # A request may reserve a future window, but the calendar cannot supply a past reservation.
    first = max(frame.demand.at, wanted)
    for reference, action in list(frame.intake_options.items()):
        opens = action.renewal_facts.get(contract['start_field'])
        stops = action.renewal_facts.get(contract['end_field'])
        if opens is None or stops is None:
            frame.reject(reference, 'missing_window')
            continue
        begins = max(opens, first)
        latest = stops - contract['cutoff']
        ends = begins + contract['span']
        if not opens < stops or begins >= latest or ends > latest:
            frame.reject(reference, 'renewal_window')
            continue
        slack = latest - ends
        weight = window_value(begins, first, slack, calendar.weight)
        frame.intake_options[reference] = action.vote('renewal_slack', weight,
                                                itinerary={'opens': opens, 'start': begins, 'finish': ends, 'deadline': latest})


def window_value(begins, first, slack, weight):
    return weight / (1 + slack / 40) - (begins - first) / 160

def check_active_days(record, minimum):
    measured = record.renewal_facts.get('active_days')
    if measured is None:
        return None
    minimum = number(minimum, 'left_until_renewal', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (6.0 + clearance)
    return 0.31 * ratio, {'units': 'days', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_permit_years(record, minimum):
    measured = record.renewal_facts.get('permit_years')
    if measured is None:
        return None
    minimum = number(minimum, 'needed_permit_years', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.32 * ratio, {'units': 'years', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_absent_signatures(record, maximum):
    measured = record.renewal_facts.get('absent_signatures')
    if measured is None:
        return None
    maximum = number(maximum, 'max_absent_signatures', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (1.0 + clearance)
    return 0.34 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_survey_hold(record, maximum):
    measured = record.renewal_facts.get('survey_hold')
    if measured is None:
        return None
    maximum = number(maximum, 'max_survey_hold', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (5.0 + clearance)
    return 0.27 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('left_until_renewal', check_active_days, 'active_days'),
        ('needed_permit_years', check_permit_years, 'permit_years'),
        ('max_absent_signatures', check_absent_signatures, 'absent_signatures'),
        ('max_survey_hold', check_survey_hold, 'survey_hold'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'renewal_windows'}
            credibility.append(weight)
        else:
            frame.intake_options[ref] = entry.vote('renewal_windows_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_window(frame, policies)
