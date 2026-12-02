from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import re
import time
import unicodedata


class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def phrase(value):
    normalized = unicodedata.normalize('NFKC', value).casefold()
    return ' '.join(normalized.split())


def terms(value):
    return tuple(dict.fromkeys(re.findall(r'[^\W_]+', phrase(value))))


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError('invalid_text', field)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ContractError('invalid_text', field)
    return value.strip()


def key(value, name='key'):
    value = text(value, name, 96)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}', value):
        raise ContractError('invalid_key', name)
    return value


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ContractError('invalid_integer', name)
    return value


def number(value, name, lower, upper):
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise ContractError('invalid_number', name)
    return float(value)


def choices(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ContractError('invalid_choice', name)
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ContractError('invalid_boolean', name)
    return value


def strings(value, name, normalizer=text):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ContractError('invalid_list', name)
    return tuple(dict.fromkeys(normalizer(item, name) for item in value))


def instant(value, name):
    return integer(value, name, 0, 32_503_680_000)


def temporal(row):
    begin = instant(row.get('starts', 0), 'starts')
    end = row.get('ends')
    if end is not None and instant(end, 'ends') <= begin:
        raise ContractError('invalid_window', 'ends must be strictly later than starts')
    return begin, end


@dataclass(frozen=True, slots=True)
class RenewalInquiry:
    query: str
    at: int
    actor: str
    scope: str
    limit: int
    renewal_facts: dict
    thread: str | None

    @classmethod
    def parse(cls, raw, actor=None):
        unknown = raw.keys() - {'query', 'at', 'actor', 'scope', 'limit', 'facts', 'thread'}
        if unknown:
            raise ContractError('unknown_request_field', min(unknown))
        renewal_facts = raw.get('facts', {})
        if not isinstance(renewal_facts, dict) or len(renewal_facts) > 24:
            raise ContractError('invalid_facts', 'facts must be an object with at most 24 fields')
        claimed_actor = raw.get('actor', actor or 'operator')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'the request actor is determined by the gateway')
        return cls(
            text(raw.get('query'), 'query', 480),
            instant(raw.get('at', int(time.time())), 'at'),
            key(claimed_actor, 'actor'),
            key(raw.get('scope', 'desk'), 'scope'),
            integer(raw.get('limit', 5), 'limit', 1, 20),
            validate_request_filters(renewal_facts),
            key(raw['thread'], 'thread') if raw.get('thread') is not None else None,
        )


@dataclass(frozen=True, slots=True)
class FilingChannel:
    ref: str
    label: str
    group: str
    renewal_facts: dict
    votes: tuple[tuple[str, float], ...] = ()

    @property
    def score(self):
        return math.fsum(weight for _, weight in self.votes)

    def vote(self, name, amount, **updates):
        return replace(self, votes=(*self.votes, (name, amount)), renewal_facts=self.renewal_facts | updates)

    def deliver(self, fields):
        result = {'ref': self.ref, 'label': self.label, 'group': self.group, 'score': round(self.score, 8),
                  'signals': {key: round(weight, 8) for key, weight in self.votes}}
        result.update({name: self.renewal_facts[name] for name in fields if name in self.renewal_facts})
        return result


@dataclass(slots=True)
class RenewalReview:
    demand: RenewalInquiry
    renewal_terms: tuple[str, ...] = ()
    intake_options: dict[str, FilingChannel] = field(default_factory=dict)
    renewal_blocks: Counter = field(default_factory=Counter)
    intake_versions: dict = field(default_factory=dict)
    previous_filing: dict = field(default_factory=dict)
    feedback: dict = field(default_factory=dict)
    internal: dict = field(default_factory=dict)
    indexed: set[str] | None = None
    withdrawn: set[str] = field(default_factory=set)
    intake_trace: dict = field(default_factory=dict)
    selected_channels: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.renewal_terms = self.renewal_terms or terms(self.demand.query)

    def reject(self, reference, reason):
        if self.intake_options.pop(reference, None) is not None:
            self.renewal_blocks[reason] += 1

    def ordered(self):
        return sorted(self.intake_options.values(), key=lambda entry: (-entry.score, entry.ref))


def active(row, at):
    return row.starts <= at and (row.ends is None or at < row.ends)



def amount(raw, label, minimum, maximum, precision):
    measurement = number(raw, label, minimum, maximum)
    quantized = round(measurement, precision)
    if abs(quantized - measurement) > 1e-9:
        raise ContractError('invalid_precision', label)
    return quantized


def measurements(raw, name):
    if not isinstance(raw, (list,tuple)) or len(raw) != 3:
        raise ContractError('invalid_dimensions', name)
    return tuple(amount(edge, name, .1, 2000, 2) for edge in raw)


def validate_request_filters(submitted):
    checked = {}
    if 'agreement' in submitted:
        agreement = submitted['agreement']
        checked['agreement'] = text(agreement, 'agreement', 120)
    if 'renew_at' in submitted:
        renew_at = submitted['renew_at']
        checked['renew_at'] = instant(renew_at, 'renew_at')
    if 'campaigns' in submitted:
        campaigns = submitted['campaigns']
        checked['campaigns'] = strings(campaigns, 'campaigns')
    if 'estimated_review' in submitted:
        estimated_review = submitted['estimated_review']
        checked['estimated_review'] = number(estimated_review, 'estimated_review', 0, 1_000_000)
    if 'maximum_notice_age' in submitted:
        maximum_notice_age = submitted['maximum_notice_age']
        checked['maximum_notice_age'] = amount(maximum_notice_age, 'maximum_notice_age', 0, 18250, 0)
    if 'min_service_seats' in submitted:
        min_service_seats = submitted['min_service_seats']
        checked['min_service_seats'] = amount(min_service_seats, 'min_service_seats', 0, 10000, 0)
    if 'bank_access_target' in submitted:
        bank_access_target = submitted['bank_access_target']
        checked['bank_access_target'] = amount(bank_access_target, 'bank_access_target', 0, 25000, 3)
    if 'left_until_renewal' in submitted:
        left_until_renewal = submitted['left_until_renewal']
        checked['left_until_renewal'] = amount(left_until_renewal, 'left_until_renewal', 0, 18250, 0)
    if 'needed_permit_years' in submitted:
        needed_permit_years = submitted['needed_permit_years']
        checked['needed_permit_years'] = amount(needed_permit_years, 'needed_permit_years', 0, 100, 0)
    if 'max_absent_signatures' in submitted:
        max_absent_signatures = submitted['max_absent_signatures']
        checked['max_absent_signatures'] = amount(max_absent_signatures, 'max_absent_signatures', 0, 10000, 0)
    if 'max_survey_hold' in submitted:
        max_survey_hold = submitted['max_survey_hold']
        checked['max_survey_hold'] = amount(max_survey_hold, 'max_survey_hold', 0, 18250, 0)
    if 'min_contact_volume' in submitted:
        min_contact_volume = submitted['min_contact_volume']
        checked['min_contact_volume'] = amount(min_contact_volume, 'min_contact_volume', 0, 10000, 0)
    if 'max_pilot_ratio' in submitted:
        max_pilot_ratio = submitted['max_pilot_ratio']
        checked['max_pilot_ratio'] = amount(max_pilot_ratio, 'max_pilot_ratio', 0, 100, 3)
    if 'target_review_weight' in submitted:
        target_review_weight = submitted['target_review_weight']
        checked['target_review_weight'] = amount(target_review_weight, 'target_review_weight', 0, 10, 0)
    if 'min_available_forms' in submitted:
        min_available_forms = submitted['min_available_forms']
        checked['min_available_forms'] = amount(min_available_forms, 'min_available_forms', 0, 10000, 0)
    if 'max_overlapping_campaigns' in submitted:
        max_overlapping_campaigns = submitted['max_overlapping_campaigns']
        checked['max_overlapping_campaigns'] = amount(max_overlapping_campaigns, 'max_overlapping_campaigns', 0, 10000, 0)
    if 'max_consent_hold' in submitted:
        max_consent_hold = submitted['max_consent_hold']
        checked['max_consent_hold'] = amount(max_consent_hold, 'max_consent_hold', 0, 18250, 0)
    if 'min_clearance' in submitted:
        min_clearance = submitted['min_clearance']
        checked['min_clearance'] = amount(min_clearance, 'min_clearance', 0, 10000, 0)
    if 'max_shared_sessions' in submitted:
        max_shared_sessions = submitted['max_shared_sessions']
        checked['max_shared_sessions'] = amount(max_shared_sessions, 'max_shared_sessions', 0, 10000, 0)
    if 'max_median_review' in submitted:
        max_median_review = submitted['max_median_review']
        checked['max_median_review'] = amount(max_median_review, 'max_median_review', 0, 10000, 2)
    if 'min_queue_spare' in submitted:
        min_queue_spare = submitted['min_queue_spare']
        checked['min_queue_spare'] = amount(min_queue_spare, 'min_queue_spare', 0, 10000, 0)
    if 'min_reviewer_count' in submitted:
        min_reviewer_count = submitted['min_reviewer_count']
        checked['min_reviewer_count'] = amount(min_reviewer_count, 'min_reviewer_count', 0, 100000, 0)
    if 'max_attachment_errors' in submitted:
        max_attachment_errors = submitted['max_attachment_errors']
        checked['max_attachment_errors'] = amount(max_attachment_errors, 'max_attachment_errors', 0, 10000, 0)
    extras = submitted.keys() - checked.keys()
    if extras:
        raise ContractError('unknown_business_field', min(extras))
    return checked

def extract_measurements(row):
    resolved = {}
    if 'notice_age' in row:
        notice_age = row['notice_age']
        resolved['notice_age'] = amount(notice_age, 'notice_age', 0, 18250, 0)
    if 'service_seats' in row:
        service_seats = row['service_seats']
        resolved['service_seats'] = amount(service_seats, 'service_seats', 0, 10000, 0)
    if 'bank_reach' in row:
        bank_reach = row['bank_reach']
        resolved['bank_reach'] = amount(bank_reach, 'bank_reach', 0, 25000, 3)
    if 'active_days' in row:
        active_days = row['active_days']
        resolved['active_days'] = amount(active_days, 'active_days', 0, 18250, 0)
    if 'permit_years' in row:
        permit_years = row['permit_years']
        resolved['permit_years'] = amount(permit_years, 'permit_years', 0, 100, 0)
    if 'absent_signatures' in row:
        absent_signatures = row['absent_signatures']
        resolved['absent_signatures'] = amount(absent_signatures, 'absent_signatures', 0, 10000, 0)
    if 'survey_hold' in row:
        survey_hold = row['survey_hold']
        resolved['survey_hold'] = amount(survey_hold, 'survey_hold', 0, 18250, 0)
    if 'contact_volume' in row:
        contact_volume = row['contact_volume']
        resolved['contact_volume'] = amount(contact_volume, 'contact_volume', 0, 10000, 0)
    if 'pilot_ratio' in row:
        pilot_ratio = row['pilot_ratio']
        resolved['pilot_ratio'] = amount(pilot_ratio, 'pilot_ratio', 0, 100, 3)
    if 'review_weight' in row:
        review_weight = row['review_weight']
        resolved['review_weight'] = amount(review_weight, 'review_weight', 0, 10, 0)
    if 'available_forms' in row:
        available_forms = row['available_forms']
        resolved['available_forms'] = amount(available_forms, 'available_forms', 0, 10000, 0)
    if 'overlapping_campaigns' in row:
        overlapping_campaigns = row['overlapping_campaigns']
        resolved['overlapping_campaigns'] = amount(overlapping_campaigns, 'overlapping_campaigns', 0, 10000, 0)
    if 'consent_hold' in row:
        consent_hold = row['consent_hold']
        resolved['consent_hold'] = amount(consent_hold, 'consent_hold', 0, 18250, 0)
    if 'completed_clearance' in row:
        completed_clearance = row['completed_clearance']
        resolved['completed_clearance'] = amount(completed_clearance, 'completed_clearance', 0, 10000, 0)
    if 'shared_sessions' in row:
        shared_sessions = row['shared_sessions']
        resolved['shared_sessions'] = amount(shared_sessions, 'shared_sessions', 0, 10000, 0)
    if 'median_review' in row:
        median_review = row['median_review']
        resolved['median_review'] = amount(median_review, 'median_review', 0, 10000, 2)
    if 'queue_spare' in row:
        queue_spare = row['queue_spare']
        resolved['queue_spare'] = amount(queue_spare, 'queue_spare', 0, 10000, 0)
    if 'reviewer_count' in row:
        reviewer_count = row['reviewer_count']
        resolved['reviewer_count'] = amount(reviewer_count, 'reviewer_count', 0, 100000, 0)
    if 'attachment_errors' in row:
        attachment_errors = row['attachment_errors']
        resolved['attachment_errors'] = amount(attachment_errors, 'attachment_errors', 0, 10000, 0)
    return resolved
