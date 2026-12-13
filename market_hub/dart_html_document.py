"""First normalization of two fixed local official consolidated DART HTMLs.

This is NOT native API JSON, a network reader, an HTML rendering engine, or an
entitlement/receipt authenticator. Receipt pins describe trusted local provenance.
The profile admits only the frozen originals; layout checks independently bind
statement title, adjacent period/unit metadata, header, exact labels and cells.
No other statement, account alias, attribution row or arithmetic is supported.
"""
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from html.parser import HTMLParser
import re
from types import MappingProxyType
from typing import Any

from .financial_contract import FinancialResponse, FinancialRow, FinancialFact, FieldValue, TEXT_FIELDS


PROFILE_VERSION = 'dart-selected-consolidated-html.v1'
OPERATING_PROFILE_VERSION = 'dart-selected-consolidated-operating-html.v1'
OPERATING_ACCOUNT = 'local-dart_OperatingProfitLoss'
_ERROR = 'unsupported_dart_html_document'
_CAP_BYTES = 262144
_VOID = frozenset(('meta', 'link', 'input', 'img', 'br', 'hr', 'col', 'area', 'base', 'embed', 'param', 'source', 'track', 'wbr'))
_SECTION_TAGS = frozenset(('html', 'head', 'title', 'meta', 'link', 'body', 'p', 'a', 'br', 'table', 'colgroup', 'col', 'thead', 'tbody', 'tr', 'td', 'th'))
_SECTION_ATTRS = frozenset(('style', 'http-equiv', 'content', 'rel', 'type', 'href', 'bgcolor', 'class', 'name', 'width', 'height', 'border', 'align', 'valign', 'colspan', 'rowspan'))
_SECTION_DOCTYPE = 'DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" "http://www.w3.org/TR/html4/loose.dtd"'


@dataclass(frozen=True)
class DartHtmlReceipt:
    url: str
    body_complete_utc: str
    sha256: str
    byte_length: int


@dataclass(frozen=True)
class LocalOfficialDartHtmlInput:
    main_bytes: bytes
    section_bytes: bytes
    main_receipt: DartHtmlReceipt
    section_receipt: DartHtmlReceipt
    company_name: str
    corp_code: str
    bsns_year: str
    fs_div: str
    rcept_no: str
    sj_div: str


@dataclass(frozen=True)
class DartHtmlDocumentBinding:
    profile_version: str
    company_name: str
    corp_code: str
    bsns_year: str
    fs_div: str
    sj_div: str
    rcept_no: str
    dcm_no: str
    ele_id: str
    offset: str
    length: str
    dtd: str
    main_sha256: str
    section_sha256: str


@dataclass(frozen=True)
class DartHtmlNormalizedReport:
    response: FinancialResponse
    binding: DartHtmlDocumentBinding


@dataclass(frozen=True)
class _Profile:
    name: str
    corp: str
    filing: str
    sj: str
    dcm: str
    offset: str
    length: str
    main_hash: str
    section_hash: str
    main_size: int
    section_size: int
    main_utc: str
    section_utc: str
    term: int
    title: str
    labels: tuple
    table_count: int


_PROFILES = (
    _Profile('삼성전자', '00126380', '20260310002820', 'IS', '11104488', '376820', '258279',
             '72cc0474dc0ab62c854e41b6b2d00c2aafbd7afa9f6dc68c1a0587f2633174d8',
             '57ca62cf01fb81de7b229a61e78324c5f50ee4c7c07e6fa0425313a940d892bd',
             111532, 64749, '2026-12-01T06:34:22.492144+00:00', '2026-12-01T06:35:29.953643+00:00',
             57, '2-2. 연결 손익계산서', ('매출액 (주30)', '당기순이익'), 10),
    _Profile('SK하이닉스', '00164779', '20260317000635', 'CIS', '11132576', '314737', '256317',
             '1db88af7b9f1defa3d160a5ffcb7d2c561b7d8385bcad99cce5d5981b030b6cb',
             'd608a3d52e809fab61897175f5cd42426130d95172c32bec0c3550940d7392e9',
             111871, 62495, '2026-12-01T06:34:22.525943+00:00', '2026-12-01T06:35:29.939617+00:00',
             78, '2-2. 연결 포괄손익계산서', ('매출액 (주4,24,31)', '당기순이익(손실)'), 8),
)


def _require(condition):
    if not condition:
        raise ValueError(_ERROR)


def _exact(value, cls):
    _require(type(value) is cls and set(vars(value)) == {f.name for f in fields(cls)})


def _profile(corp):
    _require(type(corp) is str)
    found = tuple(p for p in _PROFILES if p.corp == corp)
    _require(len(found) == 1)
    return found[0]


def _binding(p, version=PROFILE_VERSION):
    _require(version in (PROFILE_VERSION, OPERATING_PROFILE_VERSION))
    return DartHtmlDocumentBinding(version, p.name, p.corp, '2025', 'CFS', p.sj,
                                   p.filing, p.dcm, '19', p.offset, p.length, 'dart4.xsd',
                                   p.main_hash, p.section_hash)


def validate_dart_html_document_binding(binding: DartHtmlDocumentBinding) -> DartHtmlDocumentBinding:
    """Exact field/type/profile validation; returns a fresh frozen value copy.

    Valid structure is NOT proof that the caller possesses bytes or rights.
    """
    _exact(binding, DartHtmlDocumentBinding)
    _require(all(type(getattr(binding, f.name)) is str for f in fields(binding)))
    expected = _binding(_profile(binding.corp_code), binding.profile_version)
    _require(binding == expected)
    return expected


def _urls(p):
    return ('https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + p.filing,
            'https://dart.fss.or.kr/report/viewer.do?rcpNo=' + p.filing + '&dcmNo=' + p.dcm +
            '&eleId=19&offset=' + p.offset + '&length=' + p.length + '&dtd=dart4.xsd')


def _receipt(receipt, data, url, digest, size, utc):
    _exact(receipt, DartHtmlReceipt)
    _require(all(type(getattr(receipt, key)) is str for key in ('url', 'sha256', 'body_complete_utc')))
    _require(type(receipt.byte_length) is int)
    _require(type(data) is bytes and 0 < len(data) <= _CAP_BYTES)
    # Exact URL allowlist binds scheme, host, path, all query fields and order;
    # no URL normalization, credentials, ports, fragments, redirects or fetching.
    _require((receipt.url, receipt.sha256, receipt.byte_length, receipt.body_complete_utc) == (url, digest, size, utc))
    _require(len(data) == size and sha256(data).hexdigest() == digest)
    try:
        timestamp = datetime.fromisoformat(receipt.body_complete_utc)
    except ValueError:
        raise ValueError(_ERROR) from None
    _require(timestamp.tzinfo == timezone.utc)


class _Node:
    def __init__(self, tag, attrs, parent, start, content_start):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.start, self.content_start, self.end = start, content_start, content_start
        self.parts = []

    def text(self):
        return ''.join(p.text() if isinstance(p, _Node) else p for p in self.parts)

    def children(self, tag=None):
        return [p for p in self.parts if isinstance(p, _Node) and (tag is None or p.tag == tag)]


class _Parser(HTMLParser):
    """Bounded strict token tree for the frozen DART dialect, not HTML repair."""
    def __init__(self, text, main):
        super().__init__(convert_charrefs=True)
        self.source, self.main = text, main
        self.root = _Node('document', (), None, 0, 0)
        self.stack = [self.root]
        self.nodes, self.tables = [], []
        self.total_text, self.doctypes = 0, 0
        self.line_starts = [0]
        self.line_starts.extend(m.end() for m in re.finditer('\n', text))

    def position(self):
        line, col = self.getpos()
        return self.line_starts[line - 1] + col

    def handle_decl(self, decl):
        self.doctypes += 1
        _require(self.doctypes == 1 and not self.nodes)
        _require(decl == ('DOCTYPE html' if self.main else _SECTION_DOCTYPE))

    def unknown_decl(self, data):
        raise ValueError(_ERROR)

    def handle_pi(self, data):
        raise ValueError(_ERROR)

    def handle_comment(self, data):
        _require(len(data) <= 131072)

    def handle_startendtag(self, tag, attrs):
        _require(tag in _VOID)
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        _require(self.doctypes == 1)
        _require(len(self.nodes) < 8192 and len(self.stack) <= 32)
        _require(len(attrs) <= 32 and len({k for k, v in attrs}) == len(attrs))
        _require(all(len(k) + len(v or '') <= 8192 for k, v in attrs))
        if not self.main:
            _require(tag in _SECTION_TAGS and all(k in _SECTION_ATTRS for k, v in attrs))
        parent = self.stack[-1]
        if tag == 'table':
            _require(all(n.tag != 'table' for n in self.stack) and len(self.tables) < 32)
        if tag in ('thead', 'tbody', 'colgroup'):
            _require(parent.tag == 'table')
        if tag == 'tr':
            _require(parent.tag in ('thead', 'tbody') and len(parent.children('tr')) < 512)
        if tag in ('td', 'th'):
            _require(parent.tag == 'tr' and len(parent.children()) < 32)
        if tag == 'col':
            _require(parent.tag == 'colgroup')
        for key, value in attrs:
            if key in ('rowspan', 'colspan'):
                _require(value is not None and re.fullmatch('[1-9][0-9]?', value) is not None and int(value) <= 32)
        start_tag = self.get_starttag_text()
        if start_tag is None:
            raise ValueError(_ERROR)
        n = _Node(tag, attrs, parent, self.position(), self.position() + len(start_tag))
        parent.parts.append(n)
        self.nodes.append(n)
        if tag == 'table':
            self.tables.append(n)
        if tag not in _VOID:
            self.stack.append(n)

    def handle_endtag(self, tag):
        # The original report dialect explicitly closes COL (an HTML void tag).
        if tag == 'col':
            _require(self.stack[-1].tag == 'colgroup')
            return
        _require(tag not in _VOID and len(self.stack) > 1 and self.stack[-1].tag == tag)
        n = self.stack.pop()
        n.end = self.position()
        if tag in ('td', 'th'):
            _require(len(n.text()) <= 4096)

    def handle_data(self, data):
        self.total_text += len(data)
        _require(len(data) <= 131072 and self.total_text <= 200000)
        _require(not any(ord(c) < 32 and c not in '\t\n\r' for c in data))
        if self.stack[-1].tag in ('document', 'table', 'colgroup', 'thead', 'tbody', 'tr'):
            _require(not data.strip())
        self.stack[-1].parts.append(data)


def _parse_html(data, main=False):
    _require(type(data) is bytes and 0 < len(data) <= _CAP_BYTES)
    try:
        text = data.decode('utf-8', 'strict')
    except UnicodeDecodeError:
        raise ValueError(_ERROR) from None
    _require(not text.startswith('\ufeff') and '\x00' not in text)
    # Markup declarations are checked by callbacks; CDATA-like strings inside
    # the frozen main's inert JavaScript comments are not HTML declarations.
    _require(re.search(r'<!\s*ENTITY|<\?', text, re.I) is None)
    parser = _Parser(text, main)
    try:
        parser.feed(text)
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        raise ValueError(_ERROR) from None
    _require(len(parser.stack) == 1 and parser.doctypes == 1)
    _require([n.tag for n in parser.root.children()] == ['html'])
    html = parser.root.children()[0]
    _require([n.tag for n in html.children()] == ['head', 'body'])
    for table in parser.tables:
        _require(all(n.tag in ('colgroup', 'thead', 'tbody') for n in table.children()))
        rows = [r for group in table.children() for r in group.children('tr')]
        _require(len(rows) <= 512)
        for row in rows:
            _require(all(n.tag in ('td', 'th') for n in row.children()))
    return parser


def _main_observation(data, p):
    parser = _parse_html(data, main=True)
    titles = [n.text() for n in parser.nodes if n.tag == 'title']
    date = p.filing[:4] + '.' + p.filing[4:6] + '.' + p.filing[6:8]
    _require(titles == [p.name + '/사업보고서/' + date])
    corp_nodes = [n for n in parser.nodes if 'openCorpInfoNew(' in n.attrs.get('onclick', '')]
    _require(len(corp_nodes) == 1)
    _require(corp_nodes[0].text() == p.name and corp_nodes[0].attrs['onclick'] ==
             "openCorpInfoNew('" + p.corp + "', 'winCorpInfo', '/dsae001/selectPopup.ax');")
    scripts = '\n'.join(n.text() for n in parser.nodes if n.tag == 'script')
    # Parse only this literal assignment tuple. No eval or JavaScript execution.
    keys = ('text', 'id', 'rcpNo', 'dcmNo', 'eleId', 'offset', 'length', 'dtd')
    pattern = r'\s*'.join(r"node2\['" + key + r"'\]\s*=\s*\"([^\"\r\n]*)\";" for key in keys)
    matches = [v for v in re.findall(pattern, scripts) if v[0] == '2. 연결재무제표']
    _require(matches == [('2. 연결재무제표', '19', p.filing, p.dcm, '19', p.offset, p.length, 'dart4.xsd')])
    _require(scripts.count("node2['text'] = \"2. 연결재무제표\";") == 1)


def _plain(cell):
    _require(not cell.children() and 'colspan' not in cell.attrs and 'rowspan' not in cell.attrs)
    return cell.text().strip()


def _amount(lexical):
    _require(type(lexical) is str and len(lexical) <= 40)
    pattern = r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)'
    _require(re.fullmatch(r'(?:-?' + pattern + r'|\(' + pattern + r'\))', lexical) is not None)
    negative = lexical.startswith('(')
    canonical = lexical[1:-1] if negative else lexical
    return Decimal(('-' if negative else '') + canonical.replace(',', ''))


def _section_observation(data, corp_code, *, operating=False) -> dict[str, Any]:
    _require(type(operating) is bool)
    p = _profile(corp_code)
    parser = _parse_html(data)
    _require(len(parser.tables) == p.table_count)
    body = next(n for n in parser.nodes if n.tag == 'body')
    body_nodes = body.children()
    section = [n for n in body_nodes if n.tag == 'p' and n.attrs.get('class') == 'section-2']
    _require(len(section) == 1 and section[0].text() == '2. 연결재무제표')
    titles = [n for n in body_nodes if n.tag == 'p' and n.text() == p.title]
    _require(len(titles) == 1 and titles[0].attrs.get('class') == 'table-group-xbrl')
    title = titles[0]
    _require(body_nodes.index(section[0]) < body_nodes.index(title))
    i = body_nodes.index(title)
    _require(i + 2 < len(body_nodes))
    metadata, table = body_nodes[i+1:i+3]
    _require(metadata.tag == 'table' and metadata.attrs.get('class') == 'nb' and table.tag == 'table' and table.attrs.get('border') == '1')
    _require(not metadata.children('thead') and len(metadata.children('tbody')) == 1)
    meta_rows = metadata.children('tbody')[0].children('tr')
    _require(len(meta_rows) == 5 and all(len(row.children()) == 1 for row in meta_rows))
    meta_text = tuple(_plain(row.children()[0]) for row in meta_rows)
    expected_dates = tuple('제 %d 기 %d.01.01 부터 %d.12.31 까지' % (p.term - j, 2025 - j, 2025 - j) for j in range(3))
    _require(meta_text == (p.title.split('. ', 1)[1],) + expected_dates + ('(단위 : 백만원)',))
    heads, bodies = table.children('thead'), table.children('tbody')
    _require(len(heads) == len(bodies) == 1 and len(heads[0].children('tr')) == 1)
    header_cells = heads[0].children('tr')[0].children()
    _require(len(header_cells) == 4 and all(n.tag == 'th' for n in header_cells))
    header = tuple(_plain(n) for n in header_cells)
    _require(header == ('',) + tuple('제 %d 기' % (p.term - j) for j in range(3)))
    table_rows = bodies[0].children('tr')
    _require(all(len(row.children()) == 4 and all(c.tag == 'td' for c in row.children()) for row in table_rows))
    # Never expand spans; every cell in the selected table is a simple scalar.
    for row in table_rows:
        for cell in row.children():
            _plain(cell)
    observed = []
    labels = (_operating_label(p.corp),) if operating else p.labels
    for label in labels:
        matches = [(j, row) for j, row in enumerate(table_rows, 1) if _plain(row.children()[0]) == label]
        _require(len(matches) == 1)
        j, row = matches[0]
        cell = row.children()[1]
        lexical = _plain(cell)
        _amount(lexical)
        observed.append(dict(label=label, label_cell_text=row.children()[0].text(), amount_lexical=lexical,
                             amount_cell_text=cell.text(), amount_cell_html=parser.source[cell.content_start:cell.end],
                             row_index=j, column_index=1))
    return dict(table_index=parser.tables.index(table), table_title=p.title, metadata=meta_text,
                header=header, period_label=header[1], unit=meta_text[-1], rows=tuple(observed))


def _validated(document, *, operating=False):
    _require(type(operating) is bool)
    _exact(document, LocalOfficialDartHtmlInput)
    _require(all(type(getattr(document, key)) is str for key in ('company_name', 'corp_code', 'bsns_year', 'fs_div', 'rcept_no', 'sj_div')))
    p = _profile(document.corp_code)
    _require((document.company_name, document.bsns_year, document.fs_div, document.rcept_no, document.sj_div) == (p.name, '2025', 'CFS', p.filing, p.sj))
    main_url, section_url = _urls(p)
    _receipt(document.main_receipt, document.main_bytes, main_url, p.main_hash, p.main_size, p.main_utc)
    _receipt(document.section_receipt, document.section_bytes, section_url, p.section_hash, p.section_size, p.section_utc)
    _require(document.main_receipt.body_complete_utc < document.section_receipt.body_complete_utc)
    _main_observation(document.main_bytes, p)
    version = OPERATING_PROFILE_VERSION if operating else PROFILE_VERSION
    return _binding(p, version), _section_observation(document.section_bytes, p.corp, operating=operating)


def validate_local_dart_html_input(document: LocalOfficialDartHtmlInput) -> DartHtmlDocumentBinding:
    """Validate bytes, trusted local receipts, exact identity and selected semantics."""
    return _validated(document)[0]


def _freeze(value) -> Any:
    # Recursively copy even MappingProxy backing storage; no mutable aliases escape.
    if type(value) in (dict, MappingProxyType):
        _require(all(type(k) is str for k in value))
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if type(value) in (list, tuple):
        return tuple(_freeze(v) for v in value)
    _require(value is None or type(value) in (str, int, bool))
    return value


def normalize_selected_dart_html(document: LocalOfficialDartHtmlInput) -> DartHtmlNormalizedReport:
    """Create new complete facts; never read or enrich an existing API response."""
    return _normalize(document, operating=False)


def normalize_operating_dart_html(document: LocalOfficialDartHtmlInput) -> DartHtmlNormalizedReport:
    """Normalize only the selected operating row from the same pinned HTML."""
    return _normalize(document, operating=True)


def _normalize(document, *, operating):
    binding, obs = _validated(document, operating=operating)
    raw_profile = _raw_profile(binding.profile_version)
    source_ref = document.section_receipt.url
    absent = FieldValue(None, None, 'absent')
    value = lambda raw, interpreted=None: FieldValue(raw, raw if interpreted is None else interpreted, 'value')
    rows = []
    for record, account in zip(obs['rows'], _accounts_for_version(binding.profile_version)):
        pointer = '/document/section/table/%d/row/%d' % (obs['table_index'], record['row_index'])
        fact_pointer = pointer + '/column/1'
        lexical = record['amount_lexical']
        currency = value(obs['unit'], 'KRW')
        fact = FinancialFact('thstrm_amount', value(lexical, _amount(lexical)), 'current',
                             value(obs['period_label']), 'annual', '2025', '2025-01-01', '2025-12-31',
                             currency, 'KRW', 1000000, (), 'dart', source_ref, fact_pointer)
        row_fields = {key: absent for key in TEXT_FIELDS}
        row_fields.update(rcept_no=value(binding.rcept_no), bsns_year=value('2025'), corp_code=value(binding.corp_code),
                          sj_div=value(obs['table_title'], binding.sj_div), sj_nm=value(obs['metadata'][0]),
                          account_id=FieldValue(None, account, 'value'), account_nm=value(record['label']),
                          thstrm_nm=value(obs['period_label']), currency=currency)
        raw = dict(profile=raw_profile, source_profile=binding.profile_version,
                   main_sha256=binding.main_sha256, section_sha256=binding.section_sha256,
                   source_ref=source_ref, locator=fact_pointer, table_title=obs['table_title'],
                   table_header=obs['header'], adjacent_metadata=obs['metadata'], unit=obs['unit'],
                   label=record['label'], label_cell_text=record['label_cell_text'],
                   amount_cell_text=record['amount_cell_text'], amount_cell_html=record['amount_cell_html'],
                   amount_lexical=lexical, text_transform=('HTMLParser character-reference decoding', 'str.strip outer Unicode whitespace; no internal whitespace change'),
                   numeric_transform='exact Decimal: remove grouping commas; enclosing parentheses mean negative; no scaling of amount.value',
                   account_id=account, account_id_origin='local_profile_semantic_mapping', source_account_id=None,
                   slot='thstrm_amount', slot_origin='local_profile_slot_mapping', source_api_amount_key=None,
                   currency_mapping='백만원 -> KRW with scale 1000000', scale=1000000,
                   date_mapping='adjacent current term 2025.01.01 부터 2025.12.31 까지 -> annual 2025-01-01/2025-12-31',
                   sj_div_mapping='exact selected document title -> ' + binding.sj_div,
                   fs_div_mapping='2. 연결재무제표 and selected 연결 statement title -> CFS')
        rows.append(FinancialRow(MappingProxyType(dict(row_fields)), value('2. 연결재무제표', 'CFS'),
                                 'official_document_table', (fact,), document.main_receipt.url, 'dart',
                                 source_ref, pointer, _freeze(raw), (), ()))
    response_raw = _freeze(dict(profile=raw_profile, source_profile=binding.profile_version,
                               main_sha256=binding.main_sha256, section_sha256=binding.section_sha256,
                               main_url=document.main_receipt.url, section_url=source_ref,
                               main_body_complete_utc=document.main_receipt.body_complete_utc,
                               section_body_complete_utc=document.section_receipt.body_complete_utc,
                               provenance='trusted local frozen receipt metadata; not external rights or receipt authentication',
                               transformation='initial HTML table normalization, not native API JSON'))
    context = _freeze(dict(corp_code=binding.corp_code, bsns_year='2025', reprt_code='11011', fs_div='CFS'))
    response = FinancialResponse('ok', absent, absent, tuple(rows), response_raw, context, 'dart', source_ref, source_ref, ())
    return DartHtmlNormalizedReport(response, binding)


def is_supported_dart_html_binding_claim(value) -> bool:
    """고정 profile의 메타데이터 주장만 비교한다. 진위·권한 증명이 아니다.

    JSON 입력을 trusted DTO로 재구성하지 않으며 실패 시 False만 반환한다.
    아래 binding은 입력이 아닌 컴파일된 상수에서만 생성한다.
    """
    if type(value) is not dict or len(value) != len(fields(DartHtmlDocumentBinding)):
        return False
    if not all(type(k) is str and type(v) is str for k, v in value.items()):
        return False
    for profile in _PROFILES:
        for version in (PROFILE_VERSION, OPERATING_PROFILE_VERSION):
            expected = vars(_binding(profile, version))
            if value.keys() == expected.keys() and all(value[k] == v for k, v in expected.items()):
                return True
    return False


def _accounts_for_version(version):
    _require(type(version) is str and version in (PROFILE_VERSION, OPERATING_PROFILE_VERSION))
    return (OPERATING_ACCOUNT,) if version == OPERATING_PROFILE_VERSION else ('ifrs-full_Revenue', 'ifrs-full_ProfitLoss')


def _raw_profile(version):
    _accounts_for_version(version)
    return 'dart-html-operating-observation.v1' if version == OPERATING_PROFILE_VERSION else 'dart-html-observation.v1'


def _operating_label(corp):
    p = _profile(corp)
    return '영업이익 (주30)' if p.corp == '00126380' else '영업이익(손실)'


def _expected_row(corp, version, account):
    """Coherence oracle for the fixed bodies, not a fact producer or registry."""
    p = _profile(corp)
    _require(account in _accounts_for_version(version))
    if account == OPERATING_ACCOUNT:
        return _operating_label(corp), ('43,601,051' if corp == '00126380' else '47,206,319'), 5
    index = ('ifrs-full_Revenue', 'ifrs-full_ProfitLoss').index(account)
    amounts = ('333,605,938', '45,206,805') if corp == '00126380' else ('97,146,675', '42,947,902')
    return p.labels[index], amounts[index], (1, 13)[index]
