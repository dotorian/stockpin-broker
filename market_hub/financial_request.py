"""Credential-free DART scope preparation, not an execution or cache layer.

Only prepare_financial_request validates untrusted decoded JSON. DTO constructors
are trusted local value types. No row matching, transport, registration, rights,
quota, source receipt or analysis admission occurs here. A projection is an exact
requested selector, NOT a unique response-row identity (even with account_detail).
"""
from dataclasses import dataclass
import re
from typing import Optional, Tuple, Union, TYPE_CHECKING

if TYPE_CHECKING:
    from .dart_html_document import DartHtmlDocumentBinding

from .financial_contract import REPORT_CODES, SLOTS

ENDPOINT = 'https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json'
MAX_REQUESTS = 256
AMOUNT_KEYS = frozenset(slot[0] for slot in SLOTS)
CONTEXT_KEYS = ('corp_code', 'bsns_year', 'reprt_code', 'fs_div')
SELECTOR_KEYS = ('account_id', 'account_detail', 'amount_key')
# Official DART sj_div codes; optional selection is not a report dimension.
STATEMENT_CODES = frozenset(('BS', 'IS', 'CIS', 'CF', 'SCE'))
NOTICE = ('파서·범위 준비·정적 묶음 구성만 수행했습니다. 조회·등록·배정 실행·캐시·권리 검증·'
          '원문 수신·분석 준비 완료가 아닙니다. 계정 ID와 상세가 같아도 실제 행의 유일성을 '
          '보장하지 않으며 중복 행을 선택하지 않습니다.')
# Conservative local input policy, not a claim to detect arbitrary secrets.
_SECRET = re.compile(r'(?:bearer\s|(?<![A-Za-z0-9_])sk-|(?:api[_-]?key|crtfc[_-]?key|token|secret|password|authorization)\s*[:=]|[0-9a-f]{40,}|eyJ[A-Za-z0-9_-]+\.)', re.I)


@dataclass(frozen=True)
class _AbsentAccountDetail:
    """Explicit selector for a source row without account_detail, not unknown."""


ABSENT_ACCOUNT_DETAIL = _AbsentAccountDetail()


def _absent_detail(value):
    return (type(value) is dict and len(value) == 1
            and all(type(k) is str for k in value)
            and type(value.get('state')) is str and value['state'] == 'absent')


@dataclass(frozen=True)
class ReportBundleIdentity:
    source: str
    endpoint: str
    response_format: str
    corp_code: str
    bsns_year: str
    reprt_code: str
    fs_div: str
    # Defaulted trailing fields preserve the old seven-position constructor.
    # Legacy API codecs continue to emit only the original seven keys.
    source_profile: str = 'api'
    document_binding: Optional['DartHtmlDocumentBinding'] = None


@dataclass(frozen=True)
class FinancialProjection:
    bundle_identity: ReportBundleIdentity
    account_id: str
    account_detail: Union[str, _AbsentAccountDetail]
    amount_key: str
    sj_div: Optional[str] = None

    @property
    def identity(self):
        legacy = (self.bundle_identity, self.account_id, self.account_detail, self.amount_key)
        return legacy if self.sj_div is None else legacy + (self.sj_div,)

    @property
    def unique_row_guaranteed(self):
        return False


@dataclass(frozen=True)
class FinancialReportBundle:
    identity: ReportBundleIdentity
    projections: Tuple[FinancialProjection, ...]


@dataclass(frozen=True)
class PreparedFinancialRequest:
    status: str
    projections: Tuple[FinancialProjection, ...] = ()
    bundles: Tuple[FinancialReportBundle, ...] = ()
    missing: Tuple[str, ...] = ()
    questions: Tuple[str, ...] = ()
    issues: Tuple[str, ...] = ()
    duplicate_count: int = 0

    @property
    def execution_authorized(self):
        return False

    @property
    def analysis_ready(self):
        return False

    @property
    def notice(self):
        return NOTICE


def _text(value, maximum):
    return (type(value) is str and 1 <= len(value) <= maximum
            and value == value.strip() and not any(ord(c) < 32 or ord(c) == 127 for c in value)
            and not _SECRET.search(value))


def prepare_financial_request(value):
    """Return an immutable all-or-nothing snapshot; never echo invalid values.

    Input: {"source":"dart", "requests":[{"request_context":{
      "corp_code":"00126380", "bsns_year":"2025", "reprt_code":"11014",
      "fs_div":"CFS"}, "account_id":"ifrs-full_Revenue",
      "account_detail":"-", "amount_key":"thstrm_amount"}]}.

    1..256 explicit projections, no cross-product expansion or iterable intake.
    All fields except sj_div are required. Missing is clarification; supplied null/blank is
    invalid, not a wildcard. '-' is accepted only if explicitly supplied.
    account_detail may instead be exactly {'state':'absent'}, an explicit
    absence selector distinct from omitted/unknown/null and from literal '-'.
    Optional sj_div is an exact BS/IS/CIS/CF/SCE selector. Omission means unknown,
    no statement filter; explicit null/blank/aliases are invalid. It changes only
    projection identity, never physical report grouping or provider cache keys.
    Source must be dart; endpoint/JSON are fixed, not configurable. A year before 2015
    is unsupported per the saved official guide. No future-year availability is
    claimed. Account ID/detail length limits (256/1024) are local safety policy,
    not provider guarantees; strings are never trimmed, repaired or mapped.
    Unknown keys and recognizable credential-shaped strings fail closed without
    retention. Arbitrary secrets disguised as ordinary labels cannot be detected.
    """
    if type(value) is not dict:
        return PreparedFinancialRequest('invalid', issues=('invalid_request',))
    missing, issues, unsupported, candidates = [], [], [], []
    if len(value) > 2 or any(type(k) is not str or k not in ('source', 'requests') for k in value):
        return PreparedFinancialRequest('invalid', issues=('unknown_request_fields',))
    if 'source' not in value:
        missing.append('source')
    elif not _text(value['source'], 32):
        issues.append('invalid_source')
    elif value['source'] != 'dart':
        unsupported.append('unsupported_source')
    if 'requests' not in value:
        missing.append('requests')
        rows = []
    elif type(value['requests']) is not list or len(value['requests']) > MAX_REQUESTS:
        issues.append('invalid_requests')
        rows = []
    else:
        rows = value['requests']
        if not rows:
            missing.append('requests')
    for index, row in enumerate(rows):
        path = 'requests[{}]'.format(index)
        if type(row) is not dict:
            issues.append(path + ':invalid_projection')
            continue
        if len(row) > 5 or any(type(k) is not str or k not in ('request_context', 'sj_div') + SELECTOR_KEYS for k in row):
            issues.append(path + ':unknown_fields')
            continue
        absent = [key for key in ('request_context',) + SELECTOR_KEYS if key not in row]
        missing.extend(path + '.' + key for key in absent)
        valid = not absent
        context = row.get('request_context')
        if 'request_context' in row:
            if type(context) is not dict:
                issues.append(path + ':invalid_request_context')
                valid = False
            elif len(context) > 4 or any(type(k) is not str or k not in CONTEXT_KEYS for k in context):
                issues.append(path + ':unknown_context_fields')
                valid = False
            else:
                for key in CONTEXT_KEYS:
                    field_path = path + '.request_context.' + key
                    if key not in context:
                        missing.append(field_path)
                        valid = False
                        continue
                    text = context[key]
                    ok = type(text) is str
                    if key in ('corp_code', 'bsns_year'):
                        ok = ok and re.fullmatch(r'[0-9]{%d}' % (8 if key == 'corp_code' else 4), text) is not None
                    elif key == 'reprt_code':
                        ok = ok and text in REPORT_CODES
                    else:
                        ok = ok and text in ('CFS', 'OFS')
                    if not ok:
                        issues.append(field_path + ':invalid_format')
                        valid = False
                    elif key == 'bsns_year' and text < '2015':
                        unsupported.append(field_path + ':unsupported_year')
                        valid = False
        for key in SELECTOR_KEYS:
            if key not in row:
                continue
            text = row[key]
            if key == 'account_detail' and _absent_detail(text):
                continue
            if not _text(text, 1024 if key == 'account_detail' else 256):
                issues.append(path + '.' + key + ':invalid_text')
                valid = False
            elif key == 'amount_key' and text not in AMOUNT_KEYS:
                unsupported.append(path + ':unsupported_amount_key')
                valid = False
        if 'sj_div' in row and (type(row['sj_div']) is not str or row['sj_div'] not in STATEMENT_CODES):
            issues.append(path + '.sj_div:invalid_statement_code')
            valid = False
        # Saved official DART guide: bfefrmtrm_amount is annual-report only.
        # Apply after structural validation; do not repair scope or block the
        # physical quarterly report's other five raw amount selectors.
        if (valid and type(context) is dict and context['reprt_code'] != '11011'
                and row['amount_key'] == 'bfefrmtrm_amount'):
            unsupported.append(path + ':bfefrmtrm_amount_requires_annual_report')
            valid = False
        if valid and type(context) is dict:
            identity = ReportBundleIdentity('dart', ENDPOINT, 'json', *(context[k] for k in CONTEXT_KEYS))
            detail = ABSENT_ACCOUNT_DETAIL if _absent_detail(row['account_detail']) else row['account_detail']
            candidates.append(FinancialProjection(identity, row['account_id'], detail, row['amount_key'], row.get('sj_div')))
    status = ('invalid' if issues else 'unsupported' if unsupported else
              'needs_clarification' if missing else 'prepared')
    questions = tuple(path + '을(를) 원문 그대로 명시해 주세요. 추정값이나 자동 변환은 사용하지 않습니다.' for path in missing)
    if status != 'prepared':
        return PreparedFinancialRequest(status, missing=tuple(missing), questions=questions,
                                        issues=tuple(issues + unsupported))
    projections = tuple(dict.fromkeys(candidates))
    groups = {}
    for projection in projections:
        groups.setdefault(projection.bundle_identity, []).append(projection)
    bundles = tuple(FinancialReportBundle(identity, tuple(members)) for identity, members in groups.items())
    return PreparedFinancialRequest(status, projections, bundles,
                                    duplicate_count=len(candidates) - len(projections))


def _bundle_wire(identity):
    result = {key: getattr(identity, key) for key in
              ('source', 'endpoint', 'response_format') + CONTEXT_KEYS}
    if identity.source_profile != 'api' or identity.document_binding is not None:
        from dataclasses import asdict
        from .dart_html_request import validate_local_document_identity
        binding = validate_local_document_identity(identity)
        result.update(source_profile=identity.source_profile, document_binding=asdict(binding))
    return result


def financial_request_to_wire(result):
    """Fresh JSON-safe dict; no mutable alias to input or immutable preparation.

    bundle projection_indices refer to this output's deduplicated projections.
    Identity objects contain exact values, not lossy delimiter-joined keys or
    digests. Neither identity is a cache key or a revision/freshness policy.
    """
    if type(result) is not PreparedFinancialRequest:
        raise ValueError('invalid_prepared_financial_request')
    indices = {projection: i for i, projection in enumerate(result.projections)}
    projections = []
    for projection in result.projections:
        selector = {key: getattr(projection, key) for key in SELECTOR_KEYS}
        if projection.sj_div is not None:
            selector['sj_div'] = projection.sj_div
        if type(projection.account_detail) is _AbsentAccountDetail:
            selector['account_detail'] = {'state': 'absent'}
        projections.append({'identity': {'bundle_identity': _bundle_wire(projection.bundle_identity), **selector},
                            'unique_row_guaranteed': False})
    bundles = [{'identity': _bundle_wire(bundle.identity),
                'request_context': {key: getattr(bundle.identity, key) for key in CONTEXT_KEYS},
                'projection_indices': [indices[p] for p in bundle.projections]}
               for bundle in result.bundles]
    return {'status': result.status, 'stage': 'static_scope_preparation',
            'projections': projections, 'bundles': bundles,
            'missing': list(result.missing), 'questions': list(result.questions),
            'issues': list(result.issues), 'duplicate_count': result.duplicate_count,
            'execution_authorized': False, 'analysis_ready': False,
            'source_received': False, 'registered': False, 'allocation_executed': False,
            'cache_ready': False, 'rights_verified': False, 'row_selection_ready': False,
            'notice': NOTICE}
