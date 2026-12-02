from collections import defaultdict
from dataclasses import dataclass
from math import log1p

from ..schema import ContractError, amount, extract_measurements, instant, integer, key, number, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class RenewalChannel:
    ref: str
    label: str
    group: str
    field: str
    keywords: tuple[str, ...]
    starts: int
    ends: int | None
    quality: float
    renewal_facts: dict

    @classmethod
    def parse(cls, row):
        row = append_supplier_record(row)
        unexpected = row.keys() - {'ref', 'label', 'group', 'field', 'keywords', 'starts', 'ends', 'quality'} - ROW_FIELDS.keys()
        if unexpected:
            raise ContractError('unknown_listing_field', min(unexpected))
        starts, ends = temporal(row)
        label = text(row.get('label'), 'label', 160)
        field = text(row.get('field', label), 'field', 700)
        keywords = strings(row.get('keywords', []), 'keywords', lambda v, n: phrase(text(v, n)))
        renewal_facts = {name: check(row[name], name) for name, check in ROW_FIELDS.items() if name in row}
        renewal_facts.update(extract_measurements(row))
        missing = REQUIRED - renewal_facts.keys()
        if missing:
            raise ContractError('missing_listing_field', min(missing))
        return cls(key(row.get('ref'), 'ref'), label, key(row.get('group'), 'group'), field, keywords,
                   starts, ends, number(row.get('quality', .5), 'quality', 0, 1), renewal_facts)

    def dump(self):
        return dict(ref=self.ref, label=self.label, group=self.group, field=self.field, keywords=list(self.keywords),
                    starts=self.starts, ends=self.ends, quality=self.quality, **self.renewal_facts)

    def token_weights(self):
        exact = terms(self.label)
        alias = {token for field in self.keywords for token in terms(field)}
        notes = set(terms(self.field))
        weighted = {token: .35 for token in notes}
        weighted.update({token: 1.15 for token in alias})
        weighted.update({token: 2.0 for token in exact})
        return weighted


def string_tags(value, name):
    return strings(value, name, lambda part, field: phrase(text(part, field, 72)))

ROW_FIELDS = {
    'source_trace': lambda value, name: validate_supplier_trace(value, name),
    'search_hint': string_tags,
    'location_code': key,
    'display_note': key,
    'queue_depth': lambda value, name: integer(value, name, 0, 86_400),
    'available_units': lambda value, name: integer(value, name, 0, 86_400),
    'received_at': instant,
    'source_marker': key,
    'secondary_aliases': string_tags,
    'filing_from': instant,
    'filing_until': instant,
    'arm': key,
    'notice_age': lambda value, name: number(value, name, 0, 1_000_000),
    'service_seats': lambda value, name: number(value, name, 0, 1_000_000),
    'bank_reach': lambda value, name: number(value, name, 0, 1_000_000),
    'active_days': lambda value, name: number(value, name, 0, 1_000_000),
    'permit_years': lambda value, name: number(value, name, 0, 1_000_000),
    'absent_signatures': lambda value, name: number(value, name, 0, 1_000_000),
    'survey_hold': lambda value, name: number(value, name, 0, 1_000_000),
    'contact_volume': lambda value, name: number(value, name, 0, 1_000_000),
    'pilot_ratio': lambda value, name: number(value, name, 0, 1_000_000),
    'review_weight': lambda value, name: number(value, name, 0, 1_000_000),
    'available_forms': lambda value, name: number(value, name, 0, 1_000_000),
    'overlapping_campaigns': lambda value, name: number(value, name, 0, 1_000_000),
    'consent_hold': lambda value, name: number(value, name, 0, 1_000_000),
    'completed_clearance': lambda value, name: number(value, name, 0, 1_000_000),
    'shared_sessions': lambda value, name: number(value, name, 0, 1_000_000),
    'median_review': lambda value, name: number(value, name, 0, 1_000_000),
    'queue_spare': lambda value, name: number(value, name, 0, 1_000_000),
    'reviewer_count': lambda value, name: number(value, name, 0, 1_000_000),
    'attachment_errors': lambda value, name: number(value, name, 0, 1_000_000),
    'organization': key,
}


def supplier_value(value, label):
    if not isinstance(value,dict) or value.keys() != {'quantity','unit'}:
        raise ContractError('invalid_supplier_observation', label)
    quantity = number(value['quantity'], label, 0, 1_000_000)
    unit = text(value['unit'], label, 24)
    return quantity, unit


def decode_notice_age(panel):
    notice_age_series = panel.get('SHR:notice-age')
    if notice_age_series is None:
        return ()
    reported_notice_age, declared_unit = supplier_value(notice_age_series, 'SHR:notice-age')
    if declared_unit == 'days':
        converted = reported_notice_age
    elif declared_unit == 'weeks':
        converted = round(reported_notice_age * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:notice-age')
    indexed_notice_age = amount(converted, 'notice_age', 0, 18250, 0)
    return ('notice_age', indexed_notice_age, 'days')



def decode_service_seats(panel):
    service_seats_series = panel.get('SHR:service-seats')
    if service_seats_series is None:
        return ()
    reported_service_seats, declared_unit = supplier_value(service_seats_series, 'SHR:service-seats')
    if declared_unit == '个':
        converted = reported_service_seats
    elif declared_unit == '个':
        converted = round(reported_service_seats * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:service-seats')
    indexed_service_seats = amount(converted, 'service_seats', 0, 10000, 0)
    return ('service_seats', indexed_service_seats, '个')



def decode_bank_reach(panel):
    bank_reach_series = panel.get('SHR:bank-reach')
    if bank_reach_series is None:
        return ()
    reported_bank_reach, declared_unit = supplier_value(bank_reach_series, 'SHR:bank-reach')
    if declared_unit == 'km':
        converted = reported_bank_reach
    elif declared_unit == 'm':
        converted = round(reported_bank_reach * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:bank-reach')
    indexed_bank_reach = amount(converted, 'bank_reach', 0, 25000, 3)
    return ('bank_reach', indexed_bank_reach, 'km')



def decode_active_days(panel):
    active_days_series = panel.get('SHR:active-days')
    if active_days_series is None:
        return ()
    reported_active_days, declared_unit = supplier_value(active_days_series, 'SHR:active-days')
    if declared_unit == 'days':
        converted = reported_active_days
    elif declared_unit == 'weeks':
        converted = round(reported_active_days * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:active-days')
    indexed_active_days = amount(converted, 'active_days', 0, 18250, 0)
    return ('active_days', indexed_active_days, 'days')



def decode_permit_years(panel):
    permit_years_series = panel.get('SHR:permit-years')
    if permit_years_series is None:
        return ()
    reported_permit_years, declared_unit = supplier_value(permit_years_series, 'SHR:permit-years')
    if declared_unit == 'years':
        converted = reported_permit_years
    elif declared_unit == 'decades':
        converted = round(reported_permit_years * 10, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:permit-years')
    indexed_permit_years = amount(converted, 'permit_years', 0, 100, 0)
    return ('permit_years', indexed_permit_years, 'years')



def decode_absent_signatures(panel):
    absent_signatures_series = panel.get('SHR:absent-signatures')
    if absent_signatures_series is None:
        return ()
    reported_absent_signatures, declared_unit = supplier_value(absent_signatures_series, 'SHR:absent-signatures')
    if declared_unit == 'count':
        converted = reported_absent_signatures
    elif declared_unit == 'count':
        converted = round(reported_absent_signatures * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:absent-signatures')
    indexed_absent_signatures = amount(converted, 'absent_signatures', 0, 10000, 0)
    return ('absent_signatures', indexed_absent_signatures, 'count')



def decode_survey_hold(panel):
    survey_hold_series = panel.get('SHR:survey-hold')
    if survey_hold_series is None:
        return ()
    reported_survey_hold, declared_unit = supplier_value(survey_hold_series, 'SHR:survey-hold')
    if declared_unit == 'days':
        converted = reported_survey_hold
    elif declared_unit == 'weeks':
        converted = round(reported_survey_hold * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:survey-hold')
    indexed_survey_hold = amount(converted, 'survey_hold', 0, 18250, 0)
    return ('survey_hold', indexed_survey_hold, 'days')



def decode_contact_volume(panel):
    contact_volume_series = panel.get('SHR:contact-volume')
    if contact_volume_series is None:
        return ()
    reported_contact_volume, declared_unit = supplier_value(contact_volume_series, 'SHR:contact-volume')
    if declared_unit == 'count':
        converted = reported_contact_volume
    elif declared_unit == 'count':
        converted = round(reported_contact_volume * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:contact-volume')
    indexed_contact_volume = amount(converted, 'contact_volume', 0, 10000, 0)
    return ('contact_volume', indexed_contact_volume, 'count')



def decode_pilot_ratio(panel):
    pilot_ratio_series = panel.get('SHR:pilot-ratio')
    if pilot_ratio_series is None:
        return ()
    reported_pilot_ratio, declared_unit = supplier_value(pilot_ratio_series, 'SHR:pilot-ratio')
    if declared_unit == 'percent':
        converted = reported_pilot_ratio
    elif declared_unit == 'fraction':
        converted = round(reported_pilot_ratio * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:pilot-ratio')
    indexed_pilot_ratio = amount(converted, 'pilot_ratio', 0, 100, 3)
    return ('pilot_ratio', indexed_pilot_ratio, 'percent')



def decode_review_weight(panel):
    review_weight_series = panel.get('SHR:review-weight')
    if review_weight_series is None:
        return ()
    reported_review_weight, declared_unit = supplier_value(review_weight_series, 'SHR:review-weight')
    if declared_unit == 'grade':
        converted = reported_review_weight
    elif declared_unit == 'grade':
        converted = round(reported_review_weight * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:review-weight')
    indexed_review_weight = amount(converted, 'review_weight', 0, 10, 0)
    return ('review_weight', indexed_review_weight, 'grade')



def decode_available_forms(panel):
    available_forms_series = panel.get('SHR:available-forms')
    if available_forms_series is None:
        return ()
    reported_available_forms, declared_unit = supplier_value(available_forms_series, 'SHR:available-forms')
    if declared_unit == 'count':
        converted = reported_available_forms
    elif declared_unit == 'count':
        converted = round(reported_available_forms * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:available-forms')
    indexed_available_forms = amount(converted, 'available_forms', 0, 10000, 0)
    return ('available_forms', indexed_available_forms, 'count')



def decode_overlapping_campaigns(panel):
    overlapping_campaigns_series = panel.get('SHR:overlapping-campaigns')
    if overlapping_campaigns_series is None:
        return ()
    reported_overlapping_campaigns, declared_unit = supplier_value(overlapping_campaigns_series, 'SHR:overlapping-campaigns')
    if declared_unit == 'count':
        converted = reported_overlapping_campaigns
    elif declared_unit == 'count':
        converted = round(reported_overlapping_campaigns * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:overlapping-campaigns')
    indexed_overlapping_campaigns = amount(converted, 'overlapping_campaigns', 0, 10000, 0)
    return ('overlapping_campaigns', indexed_overlapping_campaigns, 'count')



def decode_consent_hold(panel):
    consent_hold_series = panel.get('SHR:consent-hold')
    if consent_hold_series is None:
        return ()
    reported_consent_hold, declared_unit = supplier_value(consent_hold_series, 'SHR:consent-hold')
    if declared_unit == 'days':
        converted = reported_consent_hold
    elif declared_unit == 'weeks':
        converted = round(reported_consent_hold * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:consent-hold')
    indexed_consent_hold = amount(converted, 'consent_hold', 0, 18250, 0)
    return ('consent_hold', indexed_consent_hold, 'days')



def decode_completed_clearance(panel):
    completed_clearance_series = panel.get('SHR:completed-clearance')
    if completed_clearance_series is None:
        return ()
    reported_completed_clearance, declared_unit = supplier_value(completed_clearance_series, 'SHR:completed-clearance')
    if declared_unit == 'count':
        converted = reported_completed_clearance
    elif declared_unit == 'count':
        converted = round(reported_completed_clearance * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:completed-clearance')
    indexed_completed_clearance = amount(converted, 'completed_clearance', 0, 10000, 0)
    return ('completed_clearance', indexed_completed_clearance, 'count')



def decode_shared_sessions(panel):
    shared_sessions_series = panel.get('SHR:shared-sessions')
    if shared_sessions_series is None:
        return ()
    reported_shared_sessions, declared_unit = supplier_value(shared_sessions_series, 'SHR:shared-sessions')
    if declared_unit == 'count':
        converted = reported_shared_sessions
    elif declared_unit == 'count':
        converted = round(reported_shared_sessions * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:shared-sessions')
    indexed_shared_sessions = amount(converted, 'shared_sessions', 0, 10000, 0)
    return ('shared_sessions', indexed_shared_sessions, 'count')



def decode_median_review(panel):
    median_review_series = panel.get('SHR:median-review')
    if median_review_series is None:
        return ()
    reported_median_review, declared_unit = supplier_value(median_review_series, 'SHR:median-review')
    if declared_unit == 'minutes':
        converted = reported_median_review
    elif declared_unit == 's':
        converted = round(reported_median_review * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:median-review')
    indexed_median_review = amount(converted, 'median_review', 0, 10000, 2)
    return ('median_review', indexed_median_review, 'minutes')



def decode_queue_spare(panel):
    queue_spare_series = panel.get('SHR:queue-spare')
    if queue_spare_series is None:
        return ()
    reported_queue_spare, declared_unit = supplier_value(queue_spare_series, 'SHR:queue-spare')
    if declared_unit == 'count':
        converted = reported_queue_spare
    elif declared_unit == 'count':
        converted = round(reported_queue_spare * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:queue-spare')
    indexed_queue_spare = amount(converted, 'queue_spare', 0, 10000, 0)
    return ('queue_spare', indexed_queue_spare, 'count')



def decode_reviewer_count(panel):
    reviewer_count_series = panel.get('SHR:reviewer-count')
    if reviewer_count_series is None:
        return ()
    reported_reviewer_count, declared_unit = supplier_value(reviewer_count_series, 'SHR:reviewer-count')
    if declared_unit == '人':
        converted = reported_reviewer_count
    elif declared_unit == '人':
        converted = round(reported_reviewer_count * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:reviewer-count')
    indexed_reviewer_count = amount(converted, 'reviewer_count', 0, 100000, 0)
    return ('reviewer_count', indexed_reviewer_count, '人')



def decode_attachment_errors(panel):
    attachment_errors_series = panel.get('SHR:attachment-errors')
    if attachment_errors_series is None:
        return ()
    reported_attachment_errors, declared_unit = supplier_value(attachment_errors_series, 'SHR:attachment-errors')
    if declared_unit == 'count':
        converted = reported_attachment_errors
    elif declared_unit == 'count':
        converted = round(reported_attachment_errors * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'SHR:attachment-errors')
    indexed_attachment_errors = amount(converted, 'attachment_errors', 0, 10000, 0)
    return ('attachment_errors', indexed_attachment_errors, 'count')


WORKSHEET_NAME = 'permit_review_book'


def append_supplier_record(row):
    shipment = row.get(WORKSHEET_NAME)
    if shipment is None:
        return row
    if not isinstance(shipment,dict) or shipment.keys() != {'review_day','signed_at','observations'}:
        raise ContractError('invalid_supplier_document', WORKSHEET_NAME)
    signer = key(shipment['review_day'], 'review_day')
    signed = instant(shipment['signed_at'], 'signed_at')
    panel = shipment['observations']
    if isinstance(panel,dict) is False or not panel:
        raise ContractError('empty_supplier_observations', WORKSHEET_NAME)
    previous_stamp = row.get('received_at', signed)
    if instant(previous_stamp, 'received_at') < signed:
        raise ContractError('future_supplier_document', signer)
    raw = {key: value for key, value in row.items() if key!=WORKSHEET_NAME}
    converters = (
        ('SHR:notice-age', decode_notice_age),
        ('SHR:service-seats', decode_service_seats),
        ('SHR:bank-reach', decode_bank_reach),
        ('SHR:active-days', decode_active_days),
        ('SHR:permit-years', decode_permit_years),
        ('SHR:absent-signatures', decode_absent_signatures),
        ('SHR:survey-hold', decode_survey_hold),
        ('SHR:contact-volume', decode_contact_volume),
        ('SHR:pilot-ratio', decode_pilot_ratio),
        ('SHR:review-weight', decode_review_weight),
        ('SHR:available-forms', decode_available_forms),
        ('SHR:overlapping-campaigns', decode_overlapping_campaigns),
        ('SHR:consent-hold', decode_consent_hold),
        ('SHR:completed-clearance', decode_completed_clearance),
        ('SHR:shared-sessions', decode_shared_sessions),
        ('SHR:median-review', decode_median_review),
        ('SHR:queue-spare', decode_queue_spare),
        ('SHR:reviewer-count', decode_reviewer_count),
        ('SHR:attachment-errors', decode_attachment_errors),
    )
    roster = {name for name,_ in converters}
    invalid = panel.keys() - roster
    if invalid:
        raise ContractError('unknown_supplier_metric', min(invalid))
    worksheet = {'batch':signer,'signed_at':signed,'unit_map':{},'kind':'renewal_packet'}
    for header, decoder in converters:
        verified = decoder(panel)
        if not verified:
            continue
        measurement, net_value, unit = verified
        if measurement in raw and raw[measurement] != net_value:
            raise ContractError('supplier_value_disagrees', header)
        raw[measurement] = net_value
        worksheet['unit_map'][measurement] = unit
    raw['source_trace'] = worksheet
    raw['received_at'] = previous_stamp
    return raw


def validate_supplier_trace(published, name):
    if not isinstance(published,dict) or published.keys() != {'batch','signed_at','unit_map','kind'}:
        raise ContractError('invalid_supplier_trace',name)
    if published['kind'] != 'renewal_packet':
        raise ContractError('unexpected_supplier_source',name)
    units = published['unit_map']
    unit_reference = {'notice_age': 'days', 'service_seats': '个', 'bank_reach': 'km', 'active_days': 'days', 'permit_years': 'years', 'absent_signatures': 'count', 'survey_hold': 'days', 'contact_volume': 'count', 'pilot_ratio': 'percent', 'review_weight': 'grade', 'available_forms': 'count', 'overlapping_campaigns': 'count', 'consent_hold': 'days', 'completed_clearance': 'count', 'shared_sessions': 'count', 'median_review': 'minutes', 'queue_spare': 'count', 'reviewer_count': '人', 'attachment_errors': 'count'}
    if not isinstance(units,dict) or not units or any(unit_reference.get(field) != unit for field,unit in units.items()):
        raise ContractError('unmapped_supplier_trace',name)
    return {'batch':key(published['batch']), 'signed_at':instant(published['signed_at'],name),
             'unit_map':units, 'kind':'renewal_packet'}

REQUIRED = frozenset(('arm',))


def verify(row, existing):
    for starts, stops in (('filing_from', 'filing_until'),):
        begin, end = row.renewal_facts.get(starts), row.renewal_facts.get(stops)
        if (begin is None) != (end is None) or (begin is not None and begin >= end):
            raise ContractError('invalid_listing_window', row.ref)
    if not row.token_weights():
        raise ContractError('empty_search_index', row.ref)
    earlier = existing.get(row.ref)
    observed = row.renewal_facts.get('received_at')
    if earlier and observed is not None and earlier.get('received_at', 0) > observed:
        raise ContractError('late_listing_update', row.ref)
