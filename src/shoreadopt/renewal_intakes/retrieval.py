from collections import Counter, defaultdict
from math import log1p
import re

from ..schema import FilingChannel, active, instant, number, phrase, terms

class Shelf:
    def __init__(self, listings):
        self.listings = tuple(listings)

    def lexical(self, frame, eligible):
        coverage = set(frame.renewal_terms)
        matched_docs = eligible.keys() if frame.indexed is None else frame.indexed.intersection(eligible)
        expected = phrase(frame.demand.query)
        for identifier in matched_docs:
            document = eligible[identifier]
            title = set(terms(document.label))
            heading = coverage & title
            aliases = coverage & {term for alias in document.keywords for term in terms(alias)}
            source = coverage & set(terms(document.field))
            matches = heading | aliases | source
            if not matches:
                continue
            overlap = len(matches)/max(1,len(coverage))
            title_value = 2*len(heading)/max(1,len(title)+len(coverage))
            phrase_value = .8 if expected and expected in phrase(document.label) else 0.
            density = (len(heading) + .5*len(aliases)) / max(1,len(matches))
            relevance = overlap * (1 + document.quality/3) + title_value + phrase_value + density
            yield document, relevance, {term: 2 if term in heading else 1 if term in aliases else .25 for term in matches}


def lexical_candidates(frame, rows):
    shelf = Shelf(rows)
    visible = {}
    for row in shelf.listings:
        if row.ref in frame.withdrawn or not active(row, frame.demand.at):
            continue
        if permitted(frame, row):
            visible[row.ref] = row
    scores = list(shelf.lexical(frame, visible))
    for row, weight, hits in scores:
        renewal_facts = row.renewal_facts | {'starts': row.starts, 'ends': row.ends, 'field': row.field,
                             'keywords': row.keywords, 'matched': sorted(hits)}
        frame.intake_options[row.ref] = FilingChannel(row.ref, row.label, row.group, renewal_facts).vote('lexical', weight)
    augment(frame, visible)
    operational_constraints(frame)


def permitted(frame, row):
    return True
RRF_OFFSET = 9
LEXICAL_WEIGHT = 1.2
DOMAIN_WEIGHT = 0.7
DOMAIN_LABEL = 'renewal_windows'

def domain_lane(frame, inventory):
    agreement = frame.demand.renewal_facts.get('agreement')
    if not agreement:
        return ()
    return ordered((row.renewal_facts.get('filing_until', 0) - frame.demand.at, ref)
                   for ref, row in inventory.items() if row.renewal_facts.get('organization') == agreement)


def ordered(scored):
    above_zero = (pair for pair in scored if pair[0] > 0)
    return tuple(ref for _, ref in sorted(above_zero, key=lambda pair: (-pair[0], pair[1]))[:120])


def reciprocal(lanes):
    sums = defaultdict(float)
    for weight, ranking in lanes:
        for position, ref in enumerate(dict.fromkeys(ranking), 1):
            sums[ref] += weight / (RRF_OFFSET + position)
    return dict(sums)


def augment(frame, visible):
    rank_based = tuple(item.ref for item in frame.ordered())
    policy_based = domain_lane(frame, visible)
    fused = reciprocal(((LEXICAL_WEIGHT, rank_based), (DOMAIN_WEIGHT, policy_based)))
    for ref, normal in fused.items():
        previous = frame.intake_options.get(ref)
        listing = visible[ref]
        if previous is None:
            renewal_facts = listing.renewal_facts | {'starts': listing.starts, 'ends': listing.ends, 'field': listing.field,
                                     'keywords': listing.keywords, 'matched': []}
        else:
            renewal_facts = previous.renewal_facts
        methods = tuple(method for method, ordering in (('term', rank_based), (DOMAIN_LABEL, policy_based)) if ref in ordering)
        frame.intake_options[ref] = FilingChannel(ref, listing.label, listing.group, renewal_facts | {'recall': methods}).vote('rank_fusion', normal * RRF_OFFSET)
    frame.intake_trace['recall'] = {'terms': len(rank_based), DOMAIN_LABEL: len(policy_based)}


def check_notice_age(record, maximum):
    measured = record.renewal_facts.get('notice_age')
    if measured is None:
        return None
    maximum = number(maximum, 'maximum_notice_age', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.3 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_service_seats(record, minimum):
    measured = record.renewal_facts.get('service_seats')
    if measured is None:
        return None
    minimum = number(minimum, 'min_service_seats', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (4.0 + clearance)
    return 0.36 * ratio, {'units': '个', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_bank_reach(record, target):
    measured = record.renewal_facts.get('bank_reach')
    if measured is None:
        return None
    target = number(target, 'bank_access_target', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 3.0:
        return None
    ratio = 1 - gap / 3.0
    return 0.36 * ratio, {'units': 'km', 'observed': measured,
                               'request': target, 'constraint': 'near'}


def operational_constraints(frame):
    checks = (
        ('maximum_notice_age', check_notice_age, 'notice_age'),
        ('min_service_seats', check_service_seats, 'service_seats'),
        ('bank_access_target', check_bank_reach, 'bank_reach'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'renewal_intakes'}
            credibility.append(weight)
        else:
            frame.intake_options[ref] = entry.vote('renewal_intakes_measurements', sum(credibility), criteria=explanations)
