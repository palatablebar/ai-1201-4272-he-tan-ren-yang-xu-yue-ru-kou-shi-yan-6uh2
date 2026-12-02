from heapq import heappop, heappush
import re

from ..schema import ContractError, active, number, phrase, terms, validate_request_filters

def resolve_glossary(rows, scope, at):
    applicable = [row for row in rows if active(row, at) and row.scope in ('global', scope)]
    applicable.sort(key=lambda row: (-(row.scope == scope), -row.priority, -row.starts, row.ref))
    references = {}
    for row in applicable:
        references.setdefault(row.form, row)
    return references


def resolve_terms(query, glossary, matches, expansion_limit=18):
    # Keep phrases close to the start of the dispatch or edition request ahead of incidental text.
    initial = [term for term in glossary if matches(query,term)]
    initial.sort(key=lambda term:(query.index(term),-glossary[term].priority,-len(term),term))
    expansions = []
    versions = []
    rejected = set()
    consulted = set()

    def traverse(word, ancestors):
        if len(ancestors)>5 or len(expansions)>=expansion_limit:
            return
        if word in consulted:
            return
        rule = glossary[word]
        consulted.add(word)
        versions.append(rule.ref)
        chain = (*ancestors,word)
        for term in rule.expansions:
            if term in chain:
                rejected.add(term)
                continue
            if term not in expansions:
                expansions.append(term)
            if term in glossary:
                traverse(term,chain)
            if len(expansions)>=expansion_limit:
                return

    for root in initial:
        traverse(root,())
    return expansions, versions, rejected


def bounded_phrase(query, form):
    return re.search(r'(?<!\w)' + re.escape(form) + r'(?!\w)', query) is not None


def rewrite(frame, rows):
    normalized = normalize(frame.demand)
    cleaned = normalized
    cleaned = strip_facets(frame, cleaned)
    dictionary = resolve_glossary(rows, frame.demand.scope, frame.demand.at)
    expansions, triggered, cycles = resolve_terms(cleaned, dictionary, matcher)
    clue_tokens = (token for form in (cleaned, *expansions) for token in terms(form))
    frame.renewal_terms = tuple(dict.fromkeys(clue_tokens))[:40]
    frame.intake_trace['rewritten'] = cleaned
    frame.intake_trace['glossary_rules'] = triggered
    if cycles:
        frame.renewal_blocks['alias_cycle_stopped'] += len(cycles)
    annotate(frame, normalized, expansions)


def normalize(demand):
    return phrase(re.sub(r'(?<=\d)\s*年\s*(?=\d)', ' 年 ', demand.query))


def matcher(query, form):
    return bounded_phrase(query, form)


def annotate(frame, cleaned, expansions):
    if triggered := frame.intake_trace.get('glossary_rules'):
        frame.intake_trace['expansion_count'] = len(expansions)


UNIT_TOKENS = {'件': ('件','units'), 'count': ('count','pcs'), 'h': ('h','小时'), 'mm': ('mm','毫米'),
               'Nm3/h': ('nm3/h','标方每小时'), 'kPa': ('kpa','千帕'), 'percent': ('%','％'),
               'Nm': ('nm','牛米'), 'grade': ('grade','级'), 'legs': ('legs','段'), 'days': ('d','天'),
               'records': ('records','条'), 'm': ('m','米'), 'deg': ('°','度'), 'Hz': ('hz','赫兹'),
               'parts': ('parts','份'), 'ratio': ('ratio','倍'), '册': ('册',), 'km': ('km','千米'),
               '张': ('张',), 'kW': ('kw','千瓦'), 'm/s': ('m/s','米每秒'), 'min': ('min','分钟'),
               'C': ('c','℃','摄氏度'), 'cm': ('cm','厘米'), 'kg': ('kg','千克'), 'kg/m3': ('kg/m3','千克每立方米'),
               '元': ('元',), '千元': ('千元',), '百人': ('百人',), '行': ('行',), '个': ('个',),
               '人': ('人',), '处': ('处',), 's': ('s','秒'), 'lph': ('l/h','升每小时'), 'years': ('y','年'),
               'months': ('months','月'), 'N': ('n','牛'), 'ms': ('ms','毫秒'), 'minutes': ('min','分钟'),
               'dB': ('db','分贝'), 'chars': ('chars','字符'), '晚': ('晚','夜')}


def decode_quantity(raw, unit):
    source = phrase(raw)
    accepted = sorted(UNIT_TOKENS[unit], key=len, reverse=True)
    for suffix in accepted:
        if source.endswith(suffix):
            source = source[:-len(suffix)].strip()
            break
    if not re.fullmatch(r'(?:[0-9]{1,7})(?:\.[0-9]{1,4})?', source):
        raise ContractError('invalid_query_measurement', raw)
    return number(float(source), unit, 0, 1_000_000)


MEASUREMENT_FIELDS = {
    'maximum_notice_age': 'days',
    'min_service_seats': '个',
    'bank_access_target': 'km',
    'left_until_renewal': 'days',
    'needed_permit_years': 'years',
    'max_absent_signatures': 'count',
    'max_survey_hold': 'days',
    'min_contact_volume': 'count',
    'max_pilot_ratio': 'percent',
    'target_review_weight': 'grade',
    'min_available_forms': 'count',
    'max_overlapping_campaigns': 'count',
    'max_consent_hold': 'days',
    'min_clearance': 'count',
    'max_shared_sessions': 'count',
    'max_median_review': 'minutes',
    'min_queue_spare': 'count',
    'min_reviewer_count': '人',
    'max_attachment_errors': 'count',
}


def strip_facets(frame, normalized):
    markers = re.compile(r'(?<!\w)([a-z][a-z0-9_]{2,63})\s*[=:]\s*([^ \t,;，；]+)')
    configured = {}
    parts = []
    previous = 0
    for marker in markers.finditer(normalized):
        name, raw = marker.group(1, 2)
        if name not in MEASUREMENT_FIELDS:
            continue
        if name in configured:
            raise ContractError('duplicate_query_measurement', name)
        configured[name] = decode_quantity(raw, MEASUREMENT_FIELDS[name])
        parts.append(normalized[previous:marker.start()])
        previous = marker.end()
    parts.append(normalized[previous:])
    for name, inferred in configured.items():
        if name in frame.demand.renewal_facts and frame.demand.renewal_facts[name] != inferred:
            raise ContractError('conflicting_query_measurement', name)
    if configured:
        from dataclasses import replace
        effective = validate_request_filters(configured | frame.demand.renewal_facts)
        frame.demand = replace(frame.demand, renewal_facts=effective)
        frame.intake_trace['quantities'] = configured
    return phrase(' '.join(parts))
