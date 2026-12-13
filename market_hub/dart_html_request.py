"""Trusted-local, fixed official HTML profile; never an API-response substitute.

No fetching or credential discovery. Only the two already-pinned documents are
supported. Binding validation is local structure, not rights authentication.
"""
from dataclasses import asdict, replace
from decimal import Decimal
from types import MappingProxyType
from urllib.parse import urlencode
from .financial_request import (ReportBundleIdentity, FinancialProjection,
    FinancialReportBundle, PreparedFinancialRequest, ABSENT_ACCOUNT_DETAIL)
from .financial_contract import FinancialResponse, FinancialRow, FinancialFact, FieldValue
from .dart_html_document import (DartHtmlDocumentBinding, LocalOfficialDartHtmlInput,
    validate_dart_html_document_binding, validate_local_dart_html_input,
    normalize_selected_dart_html, normalize_operating_dart_html,
    OPERATING_PROFILE_VERSION, _accounts_for_version, _raw_profile,
    _expected_row, _profile, _urls)

PROFILE = 'local_official_document'
ACCOUNTS = ('ifrs-full_Revenue', 'ifrs-full_ProfitLoss')

def section_url(binding):
    return 'https://dart.fss.or.kr/report/viewer.do?' + urlencode({
        'rcpNo': binding.rcept_no, 'dcmNo': binding.dcm_no, 'eleId': binding.ele_id,
        'offset': binding.offset, 'length': binding.length, 'dtd': binding.dtd})

def validate_local_document_identity(identity):
    try:
        if type(identity) is not ReportBundleIdentity or identity.source_profile != PROFILE:
            raise ValueError
        binding = validate_dart_html_document_binding(identity.document_binding)
        if (identity.source, identity.endpoint, identity.response_format,
            identity.corp_code, identity.bsns_year, identity.reprt_code, identity.fs_div) != (
            'dart', section_url(binding), 'html', binding.corp_code, binding.bsns_year, '11011', binding.fs_div):
            raise ValueError
        return binding
    except Exception:
        raise ValueError('invalid_local_document_identity') from None

def identity_for_document(document):
    binding = validate_local_dart_html_input(document)
    return ReportBundleIdentity('dart', section_url(binding), 'html', binding.corp_code,
        binding.bsns_year, '11011', binding.fs_div, PROFILE, binding)

def operating_identity_for_document(document):
    identity = identity_for_document(document)
    return replace(identity, document_binding=replace(identity.document_binding,
                   profile_version=OPERATING_PROFILE_VERSION))

def preparation_from_identities(identities):
    if type(identities) is not tuple or not 1 <= len(identities) <= 4 or len(set(identities)) != len(identities):
        raise ValueError('invalid_local_document_scope')
    projections, bundles = [], []
    for identity in identities:
        binding = validate_local_document_identity(identity)
        members = tuple(FinancialProjection(identity, account, ABSENT_ACCOUNT_DETAIL,
                         'thstrm_amount', binding.sj_div) for account in _accounts_for_version(binding.profile_version))
        projections.extend(members)
        bundles.append(FinancialReportBundle(identity, members))
    return PreparedFinancialRequest('prepared', tuple(projections), tuple(bundles))

def prepare_local_document_requests(documents, *, include_operating=False):
    if type(include_operating) is not bool:
        raise ValueError('invalid_local_document_scope')
    if type(documents) is not tuple or not 1 <= len(documents) <= 2 or any(type(d) is not LocalOfficialDartHtmlInput for d in documents):
        raise ValueError('invalid_local_document_scope')
    identities = tuple(identity_for_document(d) for d in documents)
    if include_operating:
        identities += tuple(replace(i, document_binding=replace(i.document_binding,
                            profile_version=OPERATING_PROFILE_VERSION)) for i in identities)
    return preparation_from_identities(identities)

def valid_local_preparation(prepared):
    try:
        if type(prepared) is not PreparedFinancialRequest or type(prepared.bundles) is not tuple:
            return False
        canonical = preparation_from_identities(tuple(b.identity for b in prepared.bundles))
        return prepared == canonical
    except Exception:
        return False

def validate_local_document_response(identity, response):
    """Whole-response coherence gate, not a second normalizer or authenticator."""
    try:
        b = validate_local_document_identity(identity)
        accounts = _accounts_for_version(b.profile_version)
        profile = _profile(b.corp_code)
        if (type(response) is not FinancialResponse or response.outcome != 'ok'
            or response.source != 'dart' or response.source_ref != identity.endpoint
            or response.issues or type(response.rows) is not tuple or len(response.rows) != len(accounts)
            or response.status.state != 'absent' or response.message.state != 'absent'
            or dict(response.request_context) != dict(corp_code=b.corp_code, bsns_year=b.bsns_year, reprt_code='11011', fs_div=b.fs_div)):
            raise ValueError
        if (response.raw.get('profile') != _raw_profile(b.profile_version)
            or response.raw.get('source_profile') != b.profile_version
            or response.raw.get('main_url') != _urls(profile)[0]
            or response.raw.get('main_body_complete_utc') != profile.main_utc
            or response.raw.get('section_body_complete_utc') != profile.section_utc
            or response.raw.get('main_sha256') != b.main_sha256
            or response.raw.get('section_sha256') != b.section_sha256
            or response.raw.get('section_url') != identity.endpoint):
            raise ValueError
        for row, account in zip(response.rows, accounts):
            label, lexical, row_index = _expected_row(b.corp_code, b.profile_version, account)
            pointer = '/document/section/table/3/row/%d' % row_index
            header = ('',) + tuple('제 %d 기' % (profile.term-j) for j in range(3))
            metadata = (profile.title.split('. ', 1)[1],) + tuple(
                '제 %d 기 %d.01.01 부터 %d.12.31 까지' % (profile.term-j,2025-j,2025-j)
                for j in range(3)) + ('(단위 : 백만원)',)
            if (type(row) is not FinancialRow or row.source != 'dart'
                or row.source_ref != identity.endpoint or row.issues
                or row.basis_origin != 'official_document_table' or row.fs_div.value != 'CFS'
                or row.fields['account_id'].value != account or row.fields['account_id'].raw is not None
                or row.fields['account_detail'].state != 'absent'
                or row.fields['corp_code'].value != b.corp_code
                or row.fields['sj_div'].value != b.sj_div
                or type(row.facts) is not tuple or len(row.facts) != 1
                or row.raw.get('account_id_origin') != 'local_profile_semantic_mapping'
                or row.raw.get('source_account_id') is not None
                or row.raw.get('main_sha256') != b.main_sha256
                or row.raw.get('section_sha256') != b.section_sha256):
                raise ValueError
            fact = row.facts[0]
            if (row.raw_pointer != pointer or row.raw.get('locator') != pointer+'/column/1'
                or row.raw.get('profile') != _raw_profile(b.profile_version)
                or row.raw.get('source_profile') != b.profile_version
                or row.raw.get('source_ref') != identity.endpoint
                or row.raw.get('account_id') != account
                or row.raw.get('label') != label or row.raw.get('label_cell_text') != label
                or row.raw.get('amount_lexical') != lexical
                or row.raw.get('amount_cell_text') != lexical or row.raw.get('amount_cell_html') != lexical
                or row.raw.get('table_title') != profile.title
                or row.raw.get('table_header') != header or row.raw.get('adjacent_metadata') != metadata
                or row.raw.get('unit') != '(단위 : 백만원)'
                or type(row.raw.get('scale')) is not int or row.raw.get('scale') != 1000000
                or row.raw.get('slot') != 'thstrm_amount'
                or row.fields['account_nm'] != FieldValue(label,label,'value')
                or row.fields['thstrm_nm'] != FieldValue(header[1],header[1],'value')
                or row.fields['rcept_no'] != FieldValue(b.rcept_no,b.rcept_no,'value')
                or row.fields['bsns_year'] != FieldValue('2025','2025','value')
                or row.fields['account_detail'] != FieldValue(None,None,'absent')
                or fact.period_label != FieldValue(header[1],header[1],'value')
                or fact.currency != FieldValue('(단위 : 백만원)','KRW','value')):
                raise ValueError
            if (type(fact) is not FinancialFact or type(fact.amount) is not FieldValue
                or fact.source != 'dart' or fact.source_ref != identity.endpoint
                or fact.amount.state != 'value' or type(fact.amount.value) is not Decimal
                or fact.amount.raw != row.raw.get('amount_lexical')
                or fact.amount.value != Decimal(fact.amount.raw.replace(',', ''))
                or fact.raw_pointer != row.raw.get('locator')
                or fact.amount_key != 'thstrm_amount' or fact.relative_period != 'current'
                or fact.period_kind != 'annual' or fact.fiscal_year != '2025'
                or fact.period_start != '2025-01-01' or fact.period_end != '2025-12-31'
                or fact.unit != 'KRW' or type(fact.scale) is not int or fact.scale != 1000000
                or fact.currency.value != 'KRW' or fact.missing_reasons):
                raise ValueError
        return None, ()
    except Exception:
        return 'mismatch', ('invalid_local_document_response',)

class LocalOfficialDartHtmlAdapter:
    """Local file-backed implementation of the existing typed report port."""
    def __init__(self, policy, *, documents, include_operating=False):
        from .financial_execution import FinancialReportCapability
        prepared = prepare_local_document_requests(documents, include_operating=include_operating)
        # Detach validated frozen host inputs/receipts; bytes are already exact
        # immutable bytes. This is ordinary API ownership, not a Python sandbox.
        snapshots = tuple(replace(d, main_receipt=replace(d.main_receipt),
                                  section_receipt=replace(d.section_receipt)) for d in documents)
        if prepare_local_document_requests(snapshots, include_operating=include_operating) != prepared:
            raise ValueError('invalid_local_document_scope')
        self.policy = policy
        by_corp = {d.corp_code: d for d in snapshots}
        self._documents = MappingProxyType({b.identity: by_corp[b.identity.corp_code] for b in prepared.bundles})
        self.financial_capability = FinancialReportCapability(frozenset(self.documents), True)
        self.permitted = True
        self.synthetic = False  # Saved real documents, not a live-provider assertion.
        self.counts = dict.fromkeys(self.documents, 0)
        self.reports = {}
    @property
    def documents(self):
        return self._documents

    async def fetch_report(self, identity):
        validate_local_document_identity(identity)
        document = self.documents[identity]
        self.counts[identity] += 1
        normalizer = (normalize_operating_dart_html if identity.document_binding.profile_version == OPERATING_PROFILE_VERSION
                      else normalize_selected_dart_html)
        normalized = normalizer(document)
        if normalized.binding != identity.document_binding:
            raise ValueError('invalid_local_document_response')
        self.reports[identity] = normalized.response
        return normalized.response
