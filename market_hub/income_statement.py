"""Closed, offline IncomeStatement contract; no acquisition or authority.

Numbers describe the post-model observation, never SEC source lexical precision.
Unknown metadata is bounded provenance, never a grant or a calculation basis.
"""
from dataclasses import dataclass, field as dataclass_field, fields
from types import MappingProxyType
from datetime import date
from decimal import Decimal
import math
import re

FIELDS = ('total_revenue', 'net_income')
REQUEST_KEYS = ('issuer_id', 'period', 'limit', 'pit_mode', 'include_preliminary',
                'use_cache', 'period_ending', 'fiscal_year', 'fiscal_period', 'field')
SCHEMA = 'openbb-core2.0.1:IncomeStatement:sec-schema-v1'
PRECISION = 'Decimal(str(observed_value)); original lexical precision not recovered'
TRANSFORM = 'original_presence_unknown_after_transform'


def _text(v, n=128):
    return (type(v) is str and 0 < len(v) <= n and v == v.strip()
            and all(ord(c) >= 32 and ord(c) != 127 for c in v))


def _date(v):
    if type(v) is not str or re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', v) is None:
        return False
    try:
        return date.fromisoformat(v).isoformat() == v
    except ValueError:
        return False


@dataclass(frozen=True)
class IncomeIssuerBinding:
    issuer_id: str
    scope: str
    symbol: str
    cik: str
    revision: str

    def __post_init__(self):
        if (not _text(self.issuer_id) or self.scope != 'US' or type(self.scope) is not str
                or type(self.symbol) is not str
                or re.fullmatch(r'[A-Z][A-Z0-9.-]{0,31}', self.symbol) is None
                or type(self.cik) is not str or re.fullmatch(r'[0-9]{10}', self.cik) is None
                or self.cik == '0000000000' or not _text(self.revision)):
            raise ValueError('invalid_income_issuer_binding')


@dataclass(frozen=True)
class IncomeStatementIdentity:
    issuer: IncomeIssuerBinding
    period: str
    limit: int
    pit_mode: bool
    include_preliminary: bool
    use_cache: bool
    domain: str = 'openbb_income'
    version: int = 1
    source_family: str = 'openbb'
    model: str = 'IncomeStatement'
    schema_revision: str = SCHEMA
    contract_provider: str = 'sec'

    def __post_init__(self):
        validate_income_identity(self)


def validate_income_identity(v):
    if type(v) is not IncomeStatementIdentity or type(v.issuer) is not IncomeIssuerBinding:
        raise ValueError('invalid_income_identity')
    v.issuer.__post_init__()
    if (type(v.period) is not str or v.period != 'annual'
            or type(v.limit) is not int or not 1 <= v.limit <= 32
            or any(getattr(v, k) is not False for k in ('pit_mode', 'include_preliminary', 'use_cache'))
            or type(v.version) is not int or v.version != 1
            or any(type(getattr(v, k)) is not str or getattr(v, k) != expected for k, expected in
                   (('domain', 'openbb_income'), ('source_family', 'openbb'), ('model', 'IncomeStatement'),
                    ('schema_revision', SCHEMA), ('contract_provider', 'sec')))):
        raise ValueError('unsupported_income_identity')


@dataclass(frozen=True)
class IncomeProjection:
    bundle_identity: IncomeStatementIdentity
    period_ending: str
    fiscal_year: int
    fiscal_period: str
    field: str


@dataclass(frozen=True)
class IncomeBundle:
    identity: IncomeStatementIdentity
    projections: tuple


@dataclass(frozen=True)
class PreparedIncomeRequest:
    status: str
    projections: tuple = ()
    bundles: tuple = ()
    missing: tuple = ()
    issues: tuple = ()
    duplicate_count: int = 0


def prepare_income_statement_request(value, *, issuer_bindings):
    if type(issuer_bindings) is not dict or any(type(k) is not str or type(b) is not IncomeIssuerBinding
            or b.issuer_id != k for k, b in issuer_bindings.items()):
        raise ValueError('invalid_income_bindings')
    for b in issuer_bindings.values():
        b.__post_init__()
    if type(value) is not dict or any(type(k) is not str or k not in ('source', 'requests') for k in value):
        return PreparedIncomeRequest('invalid', issues=('invalid_request',))
    missing, invalid, unsupported, candidates = [], [], [], []
    for k in ('source', 'requests'):
        if k not in value:
            missing.append(k)
    if 'source' in value:
        if not _text(value['source']):
            invalid.append('invalid_source')
        elif value['source'] != 'openbb_income':
            unsupported.append('unsupported_source')
    rows = value.get('requests', [])
    if type(rows) is not list or len(rows) > 64:
        invalid.append('invalid_requests')
        rows = []
    elif not rows:
        missing.append('requests')
    for row in rows:
        if type(row) is not dict or any(type(k) is not str or k not in REQUEST_KEYS for k in row):
            invalid.append('invalid_projection')
            continue
        absent = [k for k in REQUEST_KEYS if k not in row]
        missing.extend(absent)
        bad = False
        for k, v in row.items():
            ok = (type(v) is bool if k in ('pit_mode', 'include_preliminary', 'use_cache') else
                  type(v) is int and (v >= 0 and v.bit_length() <= 4096 if k == 'limit' else 1 <= v <= 9999)
                  if k in ('limit', 'fiscal_year') else _date(v) if k == 'period_ending' else
                  type(v) is str and v in ('annual', 'quarterly', 'ttm') if k == 'period' else _text(v))
            if not ok:
                invalid.append('invalid_' + k)
                bad = True
        if absent or bad:
            continue
        if row['issuer_id'] not in issuer_bindings:
            unsupported.append('unbound_issuer')
            continue
        if (row['period'] != 'annual' or not 1 <= row['limit'] <= 32
                or any(row[k] for k in ('pit_mode', 'include_preliminary', 'use_cache'))
                or row['field'] not in FIELDS or row['fiscal_period'] != 'FY'):
            unsupported.append('unsupported_income_scope')
            continue
        identity = IncomeStatementIdentity(issuer_bindings[row['issuer_id']], row['period'], row['limit'],
                                           row['pit_mode'], row['include_preliminary'], row['use_cache'])
        candidates.append(IncomeProjection(identity, row['period_ending'], row['fiscal_year'],
                                            row['fiscal_period'], row['field']))
    status = 'invalid' if invalid else 'unsupported' if unsupported else 'needs_clarification' if missing else 'prepared'
    if status != 'prepared':
        return PreparedIncomeRequest(status, missing=tuple(missing), issues=tuple(invalid + unsupported))
    projections = tuple(dict.fromkeys(candidates))
    groups = {}
    for p in projections:
        groups.setdefault(p.bundle_identity, []).append(p)
    return PreparedIncomeRequest(status, projections, tuple(IncomeBundle(k, tuple(v)) for k, v in groups.items()),
                                 duplicate_count=len(candidates) - len(projections))


@dataclass(frozen=True)
class IncomeStatementFact:
    field: str
    state: str
    raw_type: str
    raw_repr: object
    value: object
    numeric_origin: str
    period_ending: str
    fiscal_year: object
    fiscal_period: object
    reported_currency: object
    row_pointer: str
    source_ref: str = ""
    precision: str = PRECISION
    transform_presence: str = TRANSFORM
    period_start: object = None
    unit: object = None
    scale: object = None


@dataclass(frozen=True)
class IncomeStatementRow:
    identity: IncomeStatementIdentity
    period_ending: str
    fiscal_year: object
    fiscal_period: object
    facts: tuple
    metadata: MappingProxyType = dataclass_field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True)
class IncomeStatementResponse:
    identity: IncomeStatementIdentity
    rows: tuple
    source_ref: str
    metadata: MappingProxyType = dataclass_field(default_factory=lambda: MappingProxyType({}))
    cik_observed: object = None
    cik_comparison: str = 'not_supplied'


RECORD_TYPES = (IncomeIssuerBinding, IncomeStatementIdentity, IncomeProjection, IncomeBundle,
                PreparedIncomeRequest, IncomeStatementFact, IncomeStatementRow, IncomeStatementResponse)


def _metadata(value, *, immutable=False):
    # Logical tree budgets: root depth 0; each container, key and scalar is one
    # node; keys/values advance one level (no synthetic pair nodes). Same counts
    # before/after freezing. Maps detach even a mappingproxy's backing storage.
    # Field names never become authority; sequences never become mappings.
    budget = [0, 0]
    active = set()
    def freeze(v, depth):
        budget[0] += 1
        if depth > 8 or budget[0] > 2048:
            raise ValueError('income_metadata_budget')
        if v is None or type(v) in (bool, int, float, str):
            if type(v) is float and not math.isfinite(v):
                raise ValueError('invalid_income_metadata')
            if type(v) is int and v.bit_length() > 4096:
                raise ValueError('income_metadata_budget')
            budget[1] += len(str(v).encode('utf-8'))
            if budget[1] > 16384:
                raise ValueError('income_metadata_budget')
            return v
        containers = (MappingProxyType, tuple) if immutable else (dict, MappingProxyType, list, tuple)
        if type(v) not in containers or id(v) in active:
            raise ValueError('invalid_income_metadata')
        active.add(id(v))
        try:
            if type(v) in (dict, MappingProxyType):
                if any(type(k) is not str for k in v):
                    raise ValueError('invalid_income_metadata')
                return MappingProxyType({freeze(k, depth+1): freeze(x, depth+1) for k, x in v.items()})
            return tuple(freeze(x, depth+1) for x in v)
        finally:
            active.remove(id(v))
    return freeze(value, 0)


def normalize_income_statement(identity, records, *, source_ref, metadata):
    """Trusted adapter model observations, not an acquisition mapping input."""
    validate_income_identity(identity)
    if (type(records) is not list or len(records) > 4096 or len(records) > identity.limit
            or not _text(source_ref, 256) or type(metadata) is not dict):
        raise ValueError('invalid_income_response')
    if 'cik' not in metadata:
        raise ValueError('income_cik_missing')
    frozen_metadata = _metadata(metadata)
    cik, comparison = metadata.get('cik'), 'not_supplied'
    if 'cik' in metadata:
        if type(cik) is int and 0 < cik <= 9999999999 and cik == int(identity.issuer.cik):
            comparison = 'integer_compared_to_canonical_decimal; original_int_retained'
        elif type(cik) is str and cik == identity.issuer.cik:
            comparison = 'exact_canonical_string'
        else:
            raise ValueError('income_cik_mismatch')
    for key, expected in (('symbol', identity.issuer.symbol), ('schema_revision', SCHEMA),
                          ('period', identity.period), ('limit', identity.limit),
                          ('pit_mode', False), ('include_preliminary', False), ('use_cache', False)):
        if key in metadata and (type(metadata[key]) is not type(expected) or metadata[key] != expected):
            raise ValueError('income_metadata_mismatch')
    rows = []
    for i, record in enumerate(records):
        if type(record) is not dict:
            raise ValueError('invalid_income_record')
        _metadata({k: v for k, v in record.items() if k not in FIELDS})
        for key, expected in (('symbol', identity.issuer.symbol), ('schema_revision', SCHEMA),
                              ('period', identity.period), ('limit', identity.limit),
                              ('pit_mode', False), ('include_preliminary', False), ('use_cache', False)):
            if key in record and (type(record[key]) is not type(expected) or record[key] != expected):
                raise ValueError('income_record_mismatch')
        if 'cik' in record:
            v = record['cik']
            if not ((type(v) is str and v == identity.issuer.cik) or
                    (type(v) is int and 0 < v <= 9999999999 and v == int(identity.issuer.cik))):
                raise ValueError('income_record_cik_mismatch')
        end, year, period = record.get('period_ending'), record.get('fiscal_year'), record.get('fiscal_period')
        if (not _date(end) or (year is not None and (type(year) is not int or not 1 <= year <= 9999))
                or (period is not None and not _text(period, 16))):
            raise ValueError('invalid_income_period')
        currency = record.get('reported_currency')
        if currency is not None and not _text(currency, 16):
            raise ValueError('invalid_income_currency')
        facts = []
        for field in FIELDS:
            v = record.get(field)
            state = 'absent_after_model' if field not in record else 'null_after_model' if v is None else 'value'
            raw_type, raw_repr, amount, origin = 'none', None, None, 'unknown_after_model'
            if v is not None:
                if type(v) not in (int, float) or (type(v) is int and v.bit_length() > 4096):
                    raise ValueError('invalid_income_number')
                raw_type, raw_repr = type(v).__name__, repr(v)
                origin = 'upstream_' + raw_type
                if type(v) is float and math.isnan(v):
                    state = 'upstream_nan'
                elif type(v) is float and not math.isfinite(v):
                    raise ValueError('invalid_income_number')
                else:
                    amount = Decimal(str(v))
            facts.append(IncomeStatementFact(field, state, raw_type, raw_repr, amount, origin,
                end, year, period, currency, '/results/' + str(i) + '/' + field, source_ref))
        rows.append(IncomeStatementRow(identity, end, year, period, tuple(facts),
            _metadata({k: v for k, v in record.items() if k not in FIELDS})))
    return IncomeStatementResponse(identity, tuple(rows), source_ref, frozen_metadata, cik, comparison)


def validate_income_projection(projection):
    """Validate an existing typed selector without evaluating or acquiring data."""
    if type(projection) is not IncomeProjection:
        raise ValueError('invalid_income_projection')
    validate_income_identity(projection.bundle_identity)
    if (not _date(projection.period_ending) or type(projection.fiscal_year) is not int
            or not 1 <= projection.fiscal_year <= 9999
            or type(projection.fiscal_period) is not str or projection.fiscal_period != 'FY'
            or type(projection.field) is not str or projection.field not in FIELDS):
        raise ValueError('invalid_income_projection')


def validate_income_fact(f):
    """Check a typed observation; return its raw scalar, never a new fact.

    Shared by the response gate and receiving evaluation codec. No response,
    selector lookup, normalization, provider receipt or authority is fabricated.
    """
    if (type(f) is not IncomeStatementFact or type(f.field) is not str or f.field not in FIELDS
            or not _date(f.period_ending)
            or (f.fiscal_year is not None and (type(f.fiscal_year) is not int or not 1 <= f.fiscal_year <= 9999))
            or (f.fiscal_period is not None and not _text(f.fiscal_period, 16))
            or (f.reported_currency is not None and not _text(f.reported_currency, 16))
            or not _text(f.source_ref, 256) or not _text(f.row_pointer, 256)
            or re.fullmatch(r'/results/(0|[1-9][0-9]*)/' + f.field, f.row_pointer) is None
            or f.precision != PRECISION or f.transform_presence != TRANSFORM
            or any(v is not None for v in (f.period_start, f.unit, f.scale))):
        raise ValueError('invalid_income_fact')
    if f.state == 'value':
        if f.raw_type not in ('int', 'float') or type(f.raw_repr) is not str or len(f.raw_repr) > 1300:
            raise ValueError('invalid_income_fact')
        v = int(f.raw_repr) if f.raw_type == 'int' else float(f.raw_repr)
        if (repr(v) != f.raw_repr or (type(v) is int and v.bit_length() > 4096)
                or (type(v) is float and not math.isfinite(v))
                or type(f.value) is not Decimal or not f.value.is_finite()
                or f.value.as_tuple() != Decimal(str(v)).as_tuple()
                or f.numeric_origin != 'upstream_' + f.raw_type):
            raise ValueError('invalid_income_fact')
        return v
    if f.state == 'upstream_nan':
        if (f.raw_type, f.raw_repr, f.numeric_origin) != ('float', 'nan', 'upstream_float') or f.value is not None:
            raise ValueError('invalid_income_fact')
        return float('nan')
    if (f.state not in ('absent_after_model', 'null_after_model') or f.raw_type != 'none'
            or f.raw_repr is not None or f.value is not None or f.numeric_origin != 'unknown_after_model'):
        raise ValueError('invalid_income_fact')
    return None


def validate_income_response(identity, response):
    try:
        validate_income_identity(identity)
        if (type(response) is not IncomeStatementResponse or response.identity != identity
                or type(response.rows) is not tuple or len(response.rows) > 4096
                or len(response.rows) > identity.limit
                or not _text(response.source_ref, 256) or type(response.metadata) is not MappingProxyType):
            raise ValueError
        _metadata(response.metadata, immutable=True)
        normalized_meta = normalize_income_statement(identity, [], source_ref=response.source_ref, metadata=dict(response.metadata))
        if (type(normalized_meta.cik_observed) is not type(response.cik_observed)
                or normalized_meta.cik_observed != response.cik_observed
                or normalized_meta.cik_comparison != response.cik_comparison):
            raise ValueError
        for i, row in enumerate(response.rows):
            if (type(row) is not IncomeStatementRow or row.identity != identity or not _date(row.period_ending)
                    or type(row.facts) is not tuple or tuple(f.field for f in row.facts) != FIELDS
                    or type(row.metadata) is not MappingProxyType):
                raise ValueError
            _metadata(row.metadata, immutable=True)
            raw = dict(row.metadata)
            # Revalidate exactly the observed metadata, not invented null keys
            # whose extra nodes/bytes would change an accepted boundary budget.
            for k in ('period_ending', 'fiscal_year', 'fiscal_period'):
                if type(raw.get(k)) is not type(getattr(row, k)) or raw.get(k) != getattr(row, k):
                    raise ValueError
            for f in row.facts:
                v = validate_income_fact(f)
                if f.state != 'absent_after_model':
                    raw[f.field] = v
            check = normalize_income_statement(identity, [raw], source_ref=response.source_ref, metadata={'cik': identity.issuer.cik})
            for f, expected in zip(row.facts, check.rows[0].facts):
                if f.row_pointer != '/results/' + str(i) + '/' + f.field:
                    raise ValueError
                if any(getattr(f, k.name) != getattr(expected, k.name) for k in fields(f) if k.name != 'row_pointer'):
                    raise ValueError
        # Validate retained original CIK against identity without string repair.
        if response.cik_observed is not None:
            checked = normalize_income_statement(identity, [], source_ref=response.source_ref, metadata={'cik': response.cik_observed})
            if checked.cik_comparison != response.cik_comparison:
                raise ValueError
        elif response.cik_comparison != 'not_supplied':
            raise ValueError
    except (ValueError, TypeError, AttributeError, OverflowError):
        return 'unavailable', ('invalid_income_bundle',)
    return None, ()


def income_to_wire(value):
    """Closed leaf codec: no NaN, raw numeric repr retained, no coercion fallback."""
    if type(value) in RECORD_TYPES:
        return {f.name: income_to_wire(getattr(value, f.name)) for f in fields(value)}
    if type(value) is MappingProxyType:
        _metadata(value, immutable=True)
        return {k: income_to_wire(v) for k, v in value.items()}
    if type(value) is tuple:
        return [income_to_wire(v) for v in value]
    if type(value) is Decimal and value.is_finite():
        return str(value)
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError('invalid_income_wire_member')
