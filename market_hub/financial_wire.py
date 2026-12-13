"""Loss-preserving, offline JSON projection of the financial contract.

This trusted-local exporter performs no I/O and is not a redaction boundary.
Raw unknown keys remain intact. Neither source='dart' nor source_ref proves
receipt, synthetic status, analytical suitability, authentication or data rights.
Caller integration lives outside this module. Fixed synthetic demo callers must
label their datasets explicitly; this module does not infer synthetic status.
No arbitrary raw-input endpoint is provided here.
"""
from dataclasses import fields
from decimal import Decimal
import math
from types import MappingProxyType

from .financial_contract import (
    FieldValue, FinancialFact, FinancialResponse, FinancialRow,
)


def income_fact_to_wire(value):
    from .income_statement import IncomeStatementFact, income_to_wire
    if value is not None and type(value) is not IncomeStatementFact:
        raise ValueError('invalid_income_fact')
    return income_to_wire(value)


_RECORD_TYPES = (FinancialResponse, FinancialRow, FinancialFact, FieldValue)


def _to_native(value, active):
    kind = type(value)
    if value is None or kind in (str, bool, int):
        return value
    if kind is Decimal:
        if not value.is_finite():
            raise ValueError('Nonfinite Decimal is not supported')
        # Decimal.__str__ is exact: no arithmetic, quantization or float cast.
        return str(value)
    if kind is float:
        if not math.isfinite(value):
            raise ValueError('Nonfinite float is not supported')
        # Preserve an already-decoded raw JSON float, never create one.
        return value
    if kind not in _RECORD_TYPES + (dict, MappingProxyType, list, tuple):
        raise ValueError('Unsupported financial wire value type')
    identity = id(value)
    if identity in active:
        raise ValueError('Cyclic financial wire value')
    active.add(identity)
    try:
        if kind in _RECORD_TYPES:
            return {field.name: _to_native(getattr(value, field.name), active)
                    for field in fields(value)}
        if kind in (dict, MappingProxyType):
            if any(type(key) is not str for key in value):
                raise ValueError('Financial wire object keys must be strings')
            return {key: _to_native(item, active) for key, item in value.items()}
        return [_to_native(item, active) for item in value]
    finally:
        active.remove(identity)


def financial_fact_to_wire(fact):
    """Public exact codec for a selected fact or explicit no-fact result.

    No row selection, authorization or analysis admission is performed here.
    """
    if fact is not None and type(fact) is not FinancialFact:
        raise ValueError('Expected FinancialFact or None')
    try:
        return _to_native(fact, set())
    except RecursionError:
        raise ValueError('Financial wire nesting exceeds recursion limit') from None


def financial_response_to_wire(response: FinancialResponse) -> dict:
    """Return independent JSON-native containers for all response fields.

    Decimal values become exact strings (including exponent/trailing zeros).
    Existing raw JSON strings/numbers/nulls and absent-field states are retained.
    Finite raw floats remain floats; decimal_string describes Decimal encoding,
    not a conversion of every raw JSON number. Unsupported/custom types,
    non-string keys, nonfinite numbers and cycles raise ValueError without
    stringifying the offending value. This is serialization, not validation of
    financial meaning or authorization; only exact contract record types and
    builtin JSON containers plus MappingProxyType/tuple are supported.
    """
    if type(response) is not FinancialResponse:
        raise ValueError('Expected FinancialResponse')
    try:
        data = _to_native(response, set())
    except RecursionError:
        raise ValueError('Financial wire nesting exceeds recursion limit') from None
    return {'schema_version': 'financial-contract.v1',
            'numeric_encoding': 'decimal_string', 'data': data}
