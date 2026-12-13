"""Offline, loss-preserving projection of DART fnlttSinglAcntAll JSON.

No transport, credentials, OpenBB imports, metrics or comparison admission.
The caller supplies a decoded JSON object and a provenance label. Six distinct
amount slots are retained per row, including absent slots. A numeric value is
only a lexical Decimal interpretation, NOT a unit/scale-adjusted quantity.

fs_div is documented as a REQUEST parameter, not a response field. Only an
explicit credential-free request_context can establish it. Response/request
conflicts are recorded, not repaired. bsns_year is the REPORT's business year;
prior facts' fiscal years and exact dates cannot be derived from this contract.

Unknown keys remain in deeply immutable raw snapshots. This is a trusted local
library, not a secret-redaction boundary: do not pass credentials in raw input.
"""
from dataclasses import dataclass
from decimal import Decimal
import math
import re
from types import MappingProxyType
from typing import Any, Mapping, Optional, Tuple


DOCUMENTATION_URL = 'https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS003&apiId=2019020'
REPORT_CODES = frozenset(('11011', '11012', '11013', '11014'))
# Field, relative period, label key, documented accumulation semantics.
SLOTS = (
    ('thstrm_amount', 'current', 'thstrm_nm', 'unspecified'),
    ('thstrm_add_amount', 'current', 'thstrm_nm', 'cumulative'),
    ('frmtrm_amount', 'prior', 'frmtrm_nm', 'unspecified'),
    ('frmtrm_q_amount', 'prior', 'frmtrm_q_nm', 'unspecified'),
    ('frmtrm_add_amount', 'prior', 'frmtrm_q_nm', 'cumulative'),
    ('bfefrmtrm_amount', 'prior_prior', 'bfefrmtrm_nm', 'unspecified'),
)
TEXT_FIELDS = (
    'rcept_no', 'reprt_code', 'bsns_year', 'corp_code', 'sj_div', 'sj_nm',
    'account_id', 'account_nm', 'account_detail', 'thstrm_nm', 'frmtrm_nm',
    'frmtrm_q_nm', 'bfefrmtrm_nm', 'ord', 'currency',
)
KNOWN_KEYS = frozenset(TEXT_FIELDS) | frozenset(slot[0] for slot in SLOTS)
NUMBER = re.compile(r'-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?\Z')


@dataclass(frozen=True)
class FieldValue:
    """Raw JSON value, interpreted value, and explicit lexical/missing state."""
    raw: Any
    value: Any
    state: str


@dataclass(frozen=True)
class FinancialFact:
    amount_key: str
    amount: FieldValue
    relative_period: str
    period_label: FieldValue
    period_kind: str
    fiscal_year: Optional[str]
    period_start: Optional[str]
    period_end: Optional[str]
    currency: FieldValue
    unit: Optional[str]
    scale: Optional[int]
    missing_reasons: Tuple[str, ...]
    source: str
    source_ref: str
    raw_pointer: str


@dataclass(frozen=True)
class FinancialRow:
    """One original account row; never deduplicated or merged by account ID."""
    fields: Mapping[str, FieldValue]
    fs_div: FieldValue
    basis_origin: Optional[str]
    facts: Tuple[FinancialFact, ...]
    filing_ref: Optional[str]
    source: str
    source_ref: str
    raw_pointer: str
    raw: Mapping[str, Any]
    unknown_keys: Tuple[str, ...]
    issues: Tuple[str, ...]


@dataclass(frozen=True)
class FinancialResponse:
    outcome: str
    status: FieldValue
    message: FieldValue
    rows: Tuple[FinancialRow, ...]
    raw: Mapping[str, Any]
    request_context: Mapping[str, Any]
    source: str
    source_ref: str
    documentation_url: str
    issues: Tuple[str, ...]


def _freeze(value: Any) -> Any:
    """Copy only decoded JSON types; reject mutable/custom/nonfinite values."""
    if type(value) is dict:
        if not all(type(key) is str for key in value):
            raise ValueError('JSON object keys must be strings')
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if type(value) is list:
        return tuple(_freeze(item) for item in value)
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError('Expected finite decoded JSON values')


def _field(data, key, numeric=False):
    if key not in data:
        return FieldValue(None, None, 'absent')
    raw = data[key]
    if raw is None:
        state = 'null'
    elif type(raw) is not str:
        state = 'invalid_type'
    elif raw == '':
        state = 'empty'
    elif raw.isspace():
        state = 'blank'
    elif raw == '-':
        state = 'dash'
    elif numeric:
        if NUMBER.fullmatch(raw):
            return FieldValue(raw, Decimal(raw.replace(',', '')), 'value')
        state = 'invalid_numeric'
    else:
        return FieldValue(raw, raw, 'value')
    return FieldValue(raw, None, state)


def _metadata(data, key):
    field = _field(data, key)
    if field.state != 'value':
        return field
    value = field.value
    digits = {'rcept_no': 14, 'corp_code': 8, 'bsns_year': 4}
    valid = True
    if key in digits:
        valid = re.fullmatch('[0-9]{%d}' % digits[key], value) is not None
    elif key == 'reprt_code':
        valid = value in REPORT_CODES
    elif key == 'fs_div':
        valid = value in ('CFS', 'OFS')
    elif key == 'sj_div':
        valid = value in ('BS', 'IS', 'CIS', 'CF', 'SCE')
    return field if valid else FieldValue(field.raw, None, 'invalid_format')


def normalize_dart_financials(response, *, source_ref, request_context=None, source='dart'):
    """Return immutable rows from a caller-supplied JSON envelope, offline.

    request_context optionally contains ONLY corp_code, bsns_year, reprt_code,
    fs_div (strings with official formats). None means unknown, not CFS/KRW/FY.
    Invalid envelope shapes return invalid_response with no rows. Provider
    status 013 returns no_data; all other non-000 statuses return provider_error.
    Unsupported Python input types/context raise ValueError without echoing data.
    Dates, unit and scale remain unknown even if unverified raw keys claim them.
    """
    if source != 'dart' or type(source_ref) is not str or not source_ref.strip():
        raise ValueError('Expected dart source and nonempty provenance label')
    if type(response) is not dict:
        raise ValueError('Expected a decoded JSON response object')
    context = {} if request_context is None else request_context
    if type(context) is not dict or set(context) - {'corp_code', 'bsns_year', 'reprt_code', 'fs_div'}:
        raise ValueError('Unsupported request context')
    if any(_metadata(context, key).state != 'value' for key in context):
        raise ValueError('Invalid request context')
    try:
        raw, context = _freeze(response), _freeze(context)
    except RecursionError:
        raise ValueError('Financial input nesting exceeds recursion limit') from None
    status, message = _field(raw, 'status'), _field(raw, 'message')

    def result(outcome, rows=(), issues=()):
        return FinancialResponse(outcome, status, message, rows, raw, context,
                                 source, source_ref, DOCUMENTATION_URL, issues)

    if status.state != 'value' or re.fullmatch('[0-9]{3}', status.value) is None:
        return result('invalid_response', issues=('invalid_status',))
    if status.value != '000':
        return result('no_data' if status.value == '013' else 'provider_error')
    # Inspect original list shape: tuples are not decoded JSON arrays.
    if type(response.get('list')) is not list or any(type(item) is not dict for item in response['list']):
        return result('invalid_response', issues=('invalid_list',))
    rows = []
    for index, item in enumerate(raw['list']):
        fields = MappingProxyType({key: _metadata(item, key) for key in TEXT_FIELDS})
        basis = _metadata(context, 'fs_div')
        pointer = '/list/%d' % index
        issues = tuple('request_mismatch:' + key for key in ('corp_code', 'bsns_year', 'reprt_code')
                       if key in context and key in item and context[key] != item[key])
        # fs_div is not a documented response field: do not promote it, but do
        # retain an explicit warning when that unverified raw claim conflicts.
        if 'fs_div' in context and 'fs_div' in item and context['fs_div'] != item['fs_div']:
            issues += ('unverified_response_basis_conflict',)
        facts = []
        for key, relative, label_key, kind in SLOTS:
            if key in ('thstrm_amount', 'frmtrm_q_amount'):
                if fields['reprt_code'].value in ('11012', '11013', '11014') and fields['sj_div'].value in ('IS', 'CIS'):
                    kind = 'three_months'
            balance_unknown_slot = fields['sj_div'].value == 'BS' and key not in (
                'thstrm_amount', 'frmtrm_amount', 'bfefrmtrm_amount')
            if fields['sj_div'].value == 'BS':
                kind = 'unspecified' if balance_unknown_slot else 'instant'
            amount, label = _field(item, key, numeric=True), fields[label_key]
            missing = ['period_start:not_in_documented_response', 'period_end:not_in_documented_response',
                       'fiscal_year:not_established_for_fact', 'unit:not_in_documented_response',
                       'scale:not_in_documented_response']
            if balance_unknown_slot:
                missing.append('period_kind:not_established_for_statement')
            for name, value in (('amount', amount), ('period_label', label), ('currency', fields['currency']), ('fs_div', basis)):
                if value.state != 'value':
                    missing.append(name + ':' + value.state)
            facts.append(FinancialFact(key, amount, relative, label, kind, None, None, None,
                                       fields['currency'], None, None, tuple(missing), source,
                                       source_ref, pointer + '/' + key))
        receipt = fields['rcept_no'].value
        filing_ref = ('https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + receipt) if receipt else None
        rows.append(FinancialRow(fields, basis, 'request_context' if basis.state == 'value' else None,
                                 tuple(facts), filing_ref, source, source_ref, pointer, item,
                                 tuple(key for key in item if key not in KNOWN_KEYS), issues))
    return result('ok' if rows else 'empty', tuple(rows))
