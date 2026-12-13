"""Typed trusted-host report port; no executor, transport or wire codec.

Adapters expose policy, financial_capability, synthetic (exact bool), and
async fetch_report(identity) -> FinancialResponse. Capability is an exact scope
claim, NOT RuntimeAdmission or proof of rights. Hub owns actual provider IDs.
"""
from dataclasses import dataclass, fields
from decimal import Decimal
from types import MappingProxyType
from typing import FrozenSet, Union
from .income_statement import (IncomeStatementIdentity, IncomeStatementResponse, RECORD_TYPES,
                               validate_income_identity)
import math

from .financial_contract import (FinancialResponse, FinancialRow, FinancialFact, FieldValue)
from .financial_request import ReportBundleIdentity, CONTEXT_KEYS, prepare_financial_request


def _validate_identity(identity):
    if type(identity) is IncomeStatementIdentity:
        validate_income_identity(identity)
        return
    if (type(identity) is not ReportBundleIdentity
            or any(type(getattr(identity, key)) is not str for key in
                   ('source', 'endpoint', 'response_format') + CONTEXT_KEYS)
            or type(identity.source_profile) is not str):
        raise ValueError('invalid_report_identity')
    if identity.source_profile == 'local_official_document':
        from .dart_html_request import validate_local_document_identity
        validate_local_document_identity(identity)
        return
    if identity.source_profile != 'api' or identity.document_binding is not None:
        raise ValueError('invalid_report_identity')
    prepared = prepare_financial_request({'source': identity.source, 'requests': [{
        'request_context': {k: getattr(identity, k) for k in CONTEXT_KEYS},
        'account_id': 'scope-validation', 'account_detail': {'state': 'absent'},
        'amount_key': 'thstrm_amount'}]})
    if prepared.status != 'prepared' or prepared.bundles[0].identity != identity:
        raise ValueError('invalid_report_identity')


@dataclass(frozen=True)
class FinancialReportTask:
    identity: Union[ReportBundleIdentity, IncomeStatementIdentity]

    def __post_init__(self):
        _validate_identity(self.identity)


@dataclass(frozen=True)
class FinancialReportCapability:
    identities: FrozenSet[Union[ReportBundleIdentity, IncomeStatementIdentity]]
    permitted: bool

    def __post_init__(self):
        if type(self.identities) is not frozenset or type(self.permitted) is not bool:
            raise ValueError('invalid_financial_capability')
        for identity in self.identities:
            _validate_identity(identity)

    def supports(self, task):
        return (type(task) is FinancialReportTask and self.permitted
                and task.identity in self.identities)


def _snapshot(value):
    """Detach normalized DTO containers, not a raw/Decimal wire exporter.

    A frozen dataclass alone does not protect caller-supplied mutable mappings.
    Copy those mappings even if already proxied (their backing dict may alias).
    Only the closed normalized contract types are accepted, not custom objects.
    """
    if type(value) in (FinancialResponse, FinancialRow, FinancialFact, FieldValue) + RECORD_TYPES:
        return type(value)(**{f.name: _snapshot(getattr(value, f.name)) for f in fields(value)})
    if type(value) in (dict, MappingProxyType):
        if any(type(k) is not str for k in value):
            raise ValueError('invalid_normalized_response')
        return MappingProxyType({k: _snapshot(v) for k, v in value.items()})
    if type(value) is tuple:
        return tuple(_snapshot(v) for v in value)
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is Decimal and value.is_finite():
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError('invalid_normalized_response')


@dataclass(frozen=True)
class FinancialReportValue:
    provider: str
    identity: Union[ReportBundleIdentity, IncomeStatementIdentity]
    response: Union[FinancialResponse, IncomeStatementResponse]
    synthetic: bool

    def __post_init__(self):
        _validate_identity(self.identity)
        if type(self.provider) is not str or not self.provider or type(self.synthetic) is not bool:
            raise ValueError('invalid_financial_report_value')
        if ((type(self.identity) is ReportBundleIdentity and type(self.response) is not FinancialResponse)
                or (type(self.identity) is IncomeStatementIdentity and type(self.response) is not IncomeStatementResponse)) :
            raise ValueError('invalid_normalized_response')
        object.__setattr__(self, 'response', _snapshot(self.response))
