from collections import Counter, defaultdict
from heapq import heappop, heappush
from .contracts import outlet

def select_representatives(frame, versions):
    settings = outlet(frame,versions)
    by_group = defaultdict(list)
    for ref, model in tuple(frame.intake_options.items()):
        if model.score < settings.min_score:
            frame.reject(ref, 'below_evidence_floor')
            continue
        evidence = result_record(model,frame)
        if validate_proof(evidence,frame):
            by_group[model.group].append((model,evidence))
        else:
            frame.reject(ref,'publication_evidence_missing')
    candidates = []
    for group, packets in by_group.items():
        packets.sort(key=lambda pair: operational_priority(pair[0],frame))
        extras = packets[settings.group_cap:]
        for model,_ in extras:
            frame.reject(model.ref,'publication_group_limit')
        candidates.extend(packets[:settings.group_cap])
    primary = settings.fields.get('mandatory_group')
    candidates.sort(key=lambda pair: (primary is not None and pair[0].group!=primary, operational_priority(pair[0],frame)))
    delivered = [packet for _,packet in candidates[:frame.demand.limit]]
    if len(delivered) < settings.fields.get('minimum_choices',0) or (primary and not any(x['group']==primary for x in delivered)):
        frame.renewal_blocks['coverage_below_publication_minimum'] += 1
    return finalize(frame,settings,delivered)


def operational_priority(option, frame):
    at = frame.demand.at
    request = frame.demand.renewal_facts
    return (option.renewal_facts.get('itinerary', {}).get('deadline', at), option.renewal_facts.get('median_review', 10**4), -option.score, option.ref)


def finalize(frame, proof, delivered):
    frame.selected_channels = delivered
    frame.intake_trace['decision'] = 'route-renewal_ready' if delivered else 'route-renewal_no_action'
    frame.intake_trace['publication'] = proof.ref
    attach_bundle(frame)
    publication_record(frame)


RESULT_KEYS = ('arm', 'experiment_arm', 'itinerary', 'recall', 'criteria', 'source_trace')


def result_record(entry, frame):
    record = entry.deliver(RESULT_KEYS)
    record['renewal_channel'] = {'inbox': entry.ref, 'agreement': entry.renewal_facts.get('organization'), 'arm': entry.renewal_facts.get('experiment_arm', entry.renewal_facts.get('arm'))}
    return record


KNOWN_CRITERIA = ('maximum_notice_age', 'min_service_seats', 'bank_access_target', 'left_until_renewal', 'needed_permit_years', 'max_absent_signatures', 'max_survey_hold', 'min_contact_volume', 'max_pilot_ratio', 'target_review_weight', 'min_available_forms', 'max_overlapping_campaigns', 'max_consent_hold', 'min_clearance', 'max_shared_sessions', 'max_median_review', 'min_queue_spare', 'min_reviewer_count', 'max_attachment_errors')

def attach_bundle(frame):
    status = {'missing': [], 'applied': {}, 'active_release_profiles': len(frame.intake_versions)}
    requested = [field for field in KNOWN_CRITERIA if field in frame.demand.renewal_facts]
    for field in requested:
        values = [item['criteria'][field] for item in frame.selected_channels if field in item.get('criteria', {})]
        if not values:
            status['missing'].append(field)
            continue
        readings = [proof['observed'] for proof in values]
        status['applied'][field] = {'stage': values[0]['stage'], 'min': min(readings), 'max': max(readings),
                                    'coverage': len(values), 'units': values[0]['units']}
    if requested:
        frame.intake_trace['evidence'] = status


def validate_proof(packet, frame):
    renewal = packet['renewal_channel']
    assigned = frame.intake_trace.get('experiment', {})
    if assigned and renewal['arm'] != assigned['arm']:
        return False
    if renewal['agreement']:
        packet['submission_checklist'] = {'submission': renewal['inbox'], 'agreement': renewal['agreement'],
                                          'attended_review': renewal['arm'] == 'desk'}
    return True


from ..schema import checksum


def publication_record(frame):
    if not frame.selected_channels:
        return
    proof = [value['submission_checklist'] for value in frame.selected_channels if 'submission_checklist' in value]
    origin = {name: frame.intake_versions[name] for name in ('shore_terms', 'renewal_intakes', 'review_saturation', 'renewal_entry') if name in frame.intake_versions}
    packet = {'records': proof, 'catalogue': origin, 'scope': frame.demand.scope, 'time': frame.demand.at}
    if proof:
        frame.intake_trace['renewal_entry_receipt'] = {'count': len(proof), 'digest': checksum(packet),
                                                         'versions': {key: value['version'] for key, value in origin.items()}}
