"""Exact, offline projections over caller-supplied immutable local responses.

No acquisition, executor, cache, arithmetic, aliases or analysis admission.
The mapping and DTOs are trusted local objects, not a sandbox for custom Python
code. source_ref is a caller declaration, never receipt or rights evidence.
A contradictory/missing report dimension anywhere poisons the whole bundle;
selectors cannot hide a response/context conflict in an unselected row.
"""
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Optional, Tuple, Union

from .financial_contract import FinancialFact, FinancialResponse
from .income_statement import (IncomeStatementIdentity, PreparedIncomeRequest, IncomeProjection,
    IncomeStatementFact, validate_income_response, prepare_income_statement_request, income_to_wire)
from .financial_request import (
    ABSENT_ACCOUNT_DETAIL, CONTEXT_KEYS, MAX_REQUESTS, FinancialProjection,
    FinancialReportBundle, PreparedFinancialRequest, ReportBundleIdentity,
    prepare_financial_request, _bundle_wire,
)
# Reuse the existing exact financial codec, not a second Decimal/raw encoder.
from .financial_wire import financial_fact_to_wire

NOTICE = ('신뢰된 로컬 응답의 정확 selector 평가만 수행했습니다. source_ref는 호출자 선언이며 '
          '실수신 증명이 아닙니다. 조회·캐시·공급 실행·권리 검증·분석 완료가 아닙니다.')


@dataclass(frozen=True)
class FinancialProjectionResult:
    projection: Union[FinancialProjection, IncomeProjection]
    status: str
    fact: Optional[Union[FinancialFact, IncomeStatementFact]] = None
    row_pointers: Tuple[str, ...] = ()
    issues: Tuple[str, ...] = ()

    @property
    def analysis_ready(self):
        return False


@dataclass(frozen=True)
class FinancialProjectionEvaluation:
    status: str
    projections: Tuple[FinancialProjectionResult, ...] = ()
    issues: Tuple[str, ...] = ()
    domain: str = 'dart'

    @property
    def analysis_ready(self):
        return False

    @property
    def source_received(self):
        return False

    @property
    def rights_verified(self):
        return False

    @property
    def execution_authorized(self):
        return False


def _valid_preparation(prepared):
    """Revalidate explicit scope via its owner; reject forged/mutable grouping."""
    if (type(prepared.projections) is not tuple or type(prepared.bundles) is not tuple
            or not 1 <= len(prepared.projections) <= MAX_REQUESTS
            or not 1 <= len(prepared.bundles) <= MAX_REQUESTS
            or prepared.missing or prepared.questions or prepared.issues
            or type(prepared.duplicate_count) is not int or prepared.duplicate_count < 0
            or len(prepared.projections) + prepared.duplicate_count > MAX_REQUESTS):
        return False
    if any(type(b) is not FinancialReportBundle for b in prepared.bundles):
        return False
    if any(getattr(b.identity, 'source_profile', 'api') != 'api' for b in prepared.bundles):
        from .dart_html_request import valid_local_preparation
        return valid_local_preparation(prepared)
    requests = []
    for p in prepared.projections:
        if type(p) is not FinancialProjection or type(p.bundle_identity) is not ReportBundleIdentity:
            return False
        b = p.bundle_identity
        if (type(p.account_detail) is not str
                and type(p.account_detail) is not type(ABSENT_ACCOUNT_DETAIL)):
            return False
        requests.append({'request_context': {k: getattr(b, k) for k in CONTEXT_KEYS},
                         'account_id': p.account_id, 'amount_key': p.amount_key,
                         'account_detail': {'state': 'absent'} if p.account_detail == ABSENT_ACCOUNT_DETAIL
                         else p.account_detail})
        if p.sj_div is not None:
            requests[-1]['sj_div'] = p.sj_div
    for b in prepared.bundles:
        if (type(b) is not FinancialReportBundle or type(b.identity) is not ReportBundleIdentity
                or type(b.projections) is not tuple or len(b.projections) > MAX_REQUESTS):
            return False
    canonical = prepare_financial_request({'source': 'dart', 'requests': requests})
    return (canonical.status == 'prepared' and canonical.projections == prepared.projections
            and canonical.bundles == prepared.bundles)


def validate_report_response(identity, response):
    """Whole-bundle gate for a validated ReportBundleIdentity/local response.

    Return (None, ()) when accepted, otherwise ('mismatch' | 'unavailable',
    issue_tuple). This is the unchanged projection gate, not normalization,
    transport receipt, rights admission, freshness or analysis approval.
    """
    if type(identity) is IncomeStatementIdentity:
        return validate_income_response(identity, response)
    if getattr(identity, 'source_profile', 'api') != 'api':
        from .dart_html_request import validate_local_document_response
        return validate_local_document_response(identity, response)
    unavailable, mismatch = [], []
    if type(response) is not FinancialResponse:
        return 'unavailable', ('invalid_local_response',)
    if response.outcome not in ('ok', 'empty'):
        return 'unavailable', ('response_outcome:' + response.outcome,)

    def source_check(source, ref, prefix):
        if not source:
            unavailable.append(prefix + ':source_absent')
        elif source != identity.source:
            mismatch.append(prefix + ':source_mismatch')
        if type(ref) is not str or not ref.strip():
            unavailable.append(prefix + ':source_ref_absent')

    def issues_check(issues):
        for issue in issues:
            if issue.startswith('request_mismatch') or issue == 'unverified_response_basis_conflict':
                mismatch.append(issue)
            else:
                unavailable.append('response_issue:' + issue)

    source_check(response.source, response.source_ref, 'response')
    issues_check(response.issues)
    for key in CONTEXT_KEYS:
        if key not in response.request_context:
            unavailable.append('request_context_absent:' + key)
        elif response.request_context[key] != getattr(identity, key):
            mismatch.append('request_context_mismatch:' + key)
    for row in response.rows:
        source_check(row.source, row.source_ref, 'row')
        if row.source_ref != response.source_ref:
            mismatch.append('row:source_ref_mismatch')
        issues_check(row.issues)
        for key in ('corp_code', 'bsns_year', 'reprt_code'):
            value = row.fields.get(key)
            if value is None or value.state != 'value':
                unavailable.append('row_metadata_unavailable:' + key)
            elif value.value != getattr(identity, key):
                mismatch.append('row_metadata_mismatch:' + key)
        if row.fs_div.state != 'value' or row.basis_origin != 'request_context':
            unavailable.append('row_basis_unavailable')
        elif row.fs_div.value != identity.fs_div:
            mismatch.append('row_basis_mismatch')
        if 'fs_div' in row.raw and row.raw['fs_div'] != identity.fs_div:
            mismatch.append('unverified_response_basis_conflict')
        for fact in row.facts:
            source_check(fact.source, fact.source_ref, 'fact')
            if fact.source_ref != response.source_ref:
                mismatch.append('fact:source_ref_mismatch')
    issues = tuple(dict.fromkeys(mismatch + unavailable))
    return ('mismatch' if mismatch else 'unavailable' if unavailable else None), issues


def _matches(row, projection):
    if projection.sj_div is not None:
        statement = row.fields.get('sj_div')
        if (statement is None or statement.state != 'value'
                or statement.value != projection.sj_div):
            return False
    account = row.fields.get('account_id')
    detail = row.fields.get('account_detail')
    if account is None or account.state != 'value' or account.value != projection.account_id or detail is None:
        return False
    if projection.account_detail == ABSENT_ACCOUNT_DETAIL:
        return detail.state == 'absent'
    # Text '-' has lexical state dash and value None: match its exact raw text.
    # Never treat absent/null as an empty string or any other literal selector.
    return type(detail.raw) is str and detail.raw == projection.account_detail


def evaluate_financial_projections(prepared, responses):
    """Evaluate 1..256 prepared selectors; one mapping lookup per physical bundle.

    ``responses`` maps ReportBundleIdentity to normalized FinancialResponse.
    Only KeyError means absent. Mapping implementation errors propagate, never
    become successful missing data or trigger retries. No iteration/copy of the
    mapping or fetch fallback occurs. Output order equals prepared projections.
    ``evaluated`` means local evaluation completed, not that values are usable.
    ``amount_missing`` retains the exact lexical state, fact and raw pointer;
    ``row_missing`` has no fact; ``ambiguous`` retains every matching row pointer
    without selecting/summing. Any report integrity issue suppresses all facts.
    """
    if type(prepared) is PreparedIncomeRequest:
        return _evaluate_income(prepared, responses)
    if type(prepared) is not PreparedFinancialRequest:
        return FinancialProjectionEvaluation('invalid_preparation', issues=('invalid_prepared_type',))
    if prepared.status != 'prepared':
        return FinancialProjectionEvaluation('not_prepared', issues=('request_not_prepared',))
    if not _valid_preparation(prepared):
        return FinancialProjectionEvaluation('invalid_preparation', issues=('invalid_prepared_scope',))
    if not isinstance(responses, Mapping):
        return FinancialProjectionEvaluation('unavailable', issues=('invalid_response_mapping',))
    results = {}
    for bundle in prepared.bundles:
        try:
            response = responses[bundle.identity]
        except KeyError:
            response = None
        blocked, issues = validate_report_response(bundle.identity, response)
        for projection in bundle.projections:
            if blocked:
                results[projection] = FinancialProjectionResult(projection, blocked, issues=issues)
                continue
            assert isinstance(response, FinancialResponse)  # established by the gate
            matches = tuple(row for row in response.rows if _matches(row, projection))
            pointers = tuple(row.raw_pointer for row in matches)
            if not matches:
                result = FinancialProjectionResult(projection, 'row_missing')
            elif len(matches) > 1:
                result = FinancialProjectionResult(projection, 'ambiguous', row_pointers=pointers,
                                                   issues=('multiple_matching_rows',))
            else:
                facts = tuple(f for f in matches[0].facts if f.amount_key == projection.amount_key)
                if len(facts) != 1:
                    result = FinancialProjectionResult(projection, 'unavailable', row_pointers=pointers,
                                                       issues=('invalid_amount_slot_contract',))
                else:
                    fact = facts[0]
                    status = 'value_unverified' if fact.amount.state == 'value' else 'amount_missing'
                    result = FinancialProjectionResult(projection, status, fact, pointers)
            results[projection] = result
    return FinancialProjectionEvaluation('evaluated', tuple(results[p] for p in prepared.projections))


def _evaluate_income(prepared, responses):
    if prepared.status != 'prepared':
        return FinancialProjectionEvaluation('not_prepared', domain='openbb_income')
    try:
        bindings, requests = {}, []
        for p in prepared.projections:
            if type(p) is not IncomeProjection:
                raise ValueError
            q = p.bundle_identity
            bindings[q.issuer.issuer_id] = q.issuer
            requests.append(dict(issuer_id=q.issuer.issuer_id, period=q.period, limit=q.limit,
                pit_mode=q.pit_mode, include_preliminary=q.include_preliminary, use_cache=q.use_cache,
                period_ending=p.period_ending, fiscal_year=p.fiscal_year, fiscal_period=p.fiscal_period, field=p.field))
        canonical = prepare_income_statement_request({'source': 'openbb_income', 'requests': requests}, issuer_bindings=bindings)
        if (canonical.status != 'prepared' or canonical.projections != prepared.projections
                or canonical.bundles != prepared.bundles or not isinstance(responses, Mapping)):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        return FinancialProjectionEvaluation('invalid_preparation', domain='openbb_income')
    results = {}
    for bundle in prepared.bundles:
        try:
            response = responses[bundle.identity]
        except KeyError:
            response = None
        blocked, issues = validate_report_response(bundle.identity, response)
        for p in bundle.projections:
            if blocked:
                result = FinancialProjectionResult(p, blocked, issues=issues)
            else:
                matches = tuple(r for r in response.rows if r.period_ending == p.period_ending)
                if len(matches) == 1 and (matches[0].fiscal_year != p.fiscal_year or matches[0].fiscal_period != p.fiscal_period):
                    matches = ()
                pointers = tuple(r.facts[0].row_pointer.rsplit('/', 1)[0] for r in matches)
                if not matches:
                    result = FinancialProjectionResult(p, 'row_missing')
                elif len(matches) != 1:
                    result = FinancialProjectionResult(p, 'ambiguous', row_pointers=pointers,
                                                       issues=('multiple_matching_rows',))
                else:
                    fact = next(f for f in matches[0].facts if f.field == p.field)
                    result = FinancialProjectionResult(p, 'value_unverified' if fact.state == 'value' else
                                                       'amount_missing', fact, pointers)
            results[p] = result
    return FinancialProjectionEvaluation('evaluated', tuple(results[p] for p in prepared.projections),
                                         domain='openbb_income')


def _income_evaluation_wire(result):
    from .financial_wire import income_fact_to_wire
    from .income_statement import validate_income_fact, validate_income_projection

    def text_tuple(value):
        return type(value) is tuple and all(type(v) is str for v in value)

    if (type(result.projections) is not tuple or not text_tuple(result.issues)
            or result.status not in ('evaluated', 'not_prepared', 'invalid_preparation', 'unavailable')
            or (result.status != 'evaluated' and result.projections)):
        raise ValueError('invalid_income_evaluation')
    rows = []
    for item in result.projections:
        if (type(item) is not FinancialProjectionResult
                or item.status not in ('value_unverified', 'amount_missing', 'row_missing',
                                       'ambiguous', 'unavailable', 'mismatch')
                or not text_tuple(item.row_pointers) or not text_tuple(item.issues)):
            raise ValueError('invalid_income_projection')
        validate_income_projection(item.projection)
        if (item.status in ('value_unverified', 'amount_missing')) != (item.fact is not None):
            raise ValueError('contradictory_income_fact')
        if item.fact is not None:
            validate_income_fact(item.fact)
            if (any(getattr(item.fact, k) != getattr(item.projection, k)
                    for k in ('field', 'period_ending', 'fiscal_year', 'fiscal_period'))
                    or (item.fact.state == 'value') != (item.status == 'value_unverified')
                    or item.row_pointers != (item.fact.row_pointer.rsplit('/', 1)[0],)):
                raise ValueError('contradictory_income_fact')
        rows.append(dict(identity=income_to_wire(item.projection), field=item.projection.field,
                         status=item.status, fact=income_fact_to_wire(item.fact),
                         row_pointers=list(item.row_pointers), issues=list(item.issues), analysis_ready=False))
    return dict(schema_version='financial-projection.v2', domain='openbb_income',
                numeric_encoding='decimal_string', status=result.status, projections=rows,
                issues=list(result.issues), source_received=False, rights_verified=False,
                identity_verified=False, execution_authorized=False, analysis_ready=False,
                comparability_approved=False, notice=NOTICE)


def financial_projection_to_wire(result):
    """Fresh detached JSON containers; existing codec preserves exact Decimals."""
    if type(result) is not FinancialProjectionEvaluation:
        raise ValueError('invalid_financial_projection_evaluation')
    if result.domain == 'openbb_income':
        return _income_evaluation_wire(result)
    if result.domain != 'dart':
        raise ValueError('invalid_financial_domain')
    projections = []
    for item in result.projections:
        p = item.projection
        identity = _bundle_wire(p.bundle_identity)
        detail = {'state': 'absent'} if p.account_detail == ABSENT_ACCOUNT_DETAIL else p.account_detail
        projections.append({'identity': {'bundle_identity': identity, 'account_id': p.account_id,
                                         'account_detail': detail, 'amount_key': p.amount_key},
                            'status': item.status, 'row_pointers': list(item.row_pointers),
                            'issues': list(item.issues), 'analysis_ready': False,
                            'fact': financial_fact_to_wire(item.fact)})
        if p.sj_div is not None:
            projections[-1]['identity']['sj_div'] = p.sj_div
    return {'schema_version': 'financial-projection.v1', 'numeric_encoding': 'decimal_string',
            'stage': 'trusted_local_projection_evaluation', 'status': result.status,
            'projections': projections, 'issues': list(result.issues),
            'source_received': False, 'rights_verified': False, 'execution_authorized': False,
            'analysis_ready': False, 'notice': NOTICE}
