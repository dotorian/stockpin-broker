"""Read-only onboarding state from trusted host registrations, not credentials.

This is a presentation registry, not an authentication or execution permission gate.
Only trusted local host code supplies evidence; MCP callers cannot register providers.
"""
import re
from dataclasses import dataclass
from typing import Tuple
from .catalog import ProviderCatalog

TASK_TYPES = frozenset({'price', 'financials', 'filings', 'news', 'macro'})


@dataclass(frozen=True)
class Registration:
    provider_id: str
    task_types: frozenset = frozenset()
    implemented: bool = False
    runtime_verified: bool = False
    contract_verified: bool = False
    rights_reference: str = ''
    evidence: Tuple[str, ...] = ()
    connection_required: bool = False
    connection_ready: bool = False
    synthetic: bool = False

    def __post_init__(self):
        if (type(self.provider_id) is not str
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', self.provider_id)
                or type(self.task_types) is not frozenset
                or not self.task_types <= TASK_TYPES
                or (self.implemented and not self.task_types)
                or any(type(v) is not bool for v in (
                    self.implemented, self.runtime_verified, self.contract_verified,
                    self.connection_required, self.connection_ready, self.synthetic))
                or type(self.rights_reference) is not str
                or type(self.evidence) is not tuple
                or any(type(x) is not str or not x.strip() for x in self.evidence)):
            raise ValueError('invalid_registration')

    def status(self):
        if not self.implemented:
            return 'not_implemented'
        if not (self.runtime_verified and self.contract_verified
                and self.rights_reference.strip() and self.evidence):
            return 'verification_required'
        if self.connection_required and not self.connection_ready:
            return 'connection_required'
        return 'ready'


class ReadinessRegistry:
    def __init__(self, registrations):
        self._registrations = tuple(registrations)
        if (any(not isinstance(r, Registration) for r in self._registrations)
                or len({r.provider_id for r in self._registrations}) != len(self._registrations)):
            raise ValueError('invalid_registry')

    def overview(self):
        result = {'ready': [], 'connectable': [], 'unavailable': [],
                  'data_flow': 'user_device_direct_to_provider',
                  'redistribution_server': False,
                  'policy_excluded': ['orders', 'account_access'],
                  'registry_scope': 'trusted_host_declarations_not_authentication',
                  'execution_admission': 'must_be_checked_by_planner_and_provider_policy'}
        for r in sorted(self._registrations, key=lambda item: item.provider_id):
            status = r.status()
            bucket = 'ready' if status == 'ready' else (
                'connectable' if status == 'connection_required' else 'unavailable')
            result[bucket].append({'provider': r.provider_id, 'status': status,
                                   'task_types': sorted(r.task_types),
                                   'synthetic': r.synthetic})
        return result


def default_overview():
    """Current built-in offline profile. No host-wide installed/auth probing."""
    catalogue = ProviderCatalog.builtin().search(limit=100)
    entries = [Registration(provider_id=p['id']) for p in catalogue['providers']]
    entries.append(Registration(
        provider_id='synthetic-demo', task_types=frozenset({'price'}),
        implemented=True, runtime_verified=True, contract_verified=True,
        rights_reference='locally generated synthetic demonstration, no market data',
        evidence=('tests/test_core.py', 'tests/test_interfaces.py'),
        synthetic=True))
    result = ReadinessRegistry(entries).overview()
    result['profile'] = 'built_in_offline_demo'
    result['note'] = 'Only synthetic demo is ready. Catalogue entries are not runtime integrations.'
    return result


def capability_overview(*, planner, catalog) -> dict:
    """Describe this host's bounded explicit scope, without acquiring authority.

    Discovery is an unchanged, detached default search page. Runtime coverage
    describes ONLY explicit spot-price and closed report identities, not all
    models, markets, selectors or possible requests. Public planning remains a
    momentary hint, never a reservation. No execution state is created here.
    The caller is trusted local Python, not an untrusted-plugin sandbox.
    """
    # Local imports avoid the admission -> onboarding -> planner cycle.
    from dataclasses import asdict
    from hashlib import sha256
    import json
    from .core import Hub, Instrument, Policy
    from .planner import Planner, Capability, Task
    from .queued_planner import QueuedPlanner
    from .runtime_admission import RuntimeAdmission
    from .financial_execution import FinancialReportCapability, FinancialReportTask
    from .financial_request import ReportBundleIdentity

    task_limit, adapter_limit = 256, 64  # Public Planner batch bound is 256.
    flags = dict.fromkeys(('live', 'source_received', 'rights_verified',
                           'identity_verified', 'execution_authorized', 'analysis_ready',
                           'comparability_verified', 'quota_reserved'), False)
    level = 'trusted_host_declarations_not_independent_verification'
    runtime = dict(rows=[], coverage_complete=False,
                   coverage_scope='explicit_spot_price_and_closed_report_identities_only',
                   planning_status='not_configured', task_limit=task_limit,
                   adapter_limit=adapter_limit, verification_level=level)
    if type(catalog) is not ProviderCatalog:
        raise ValueError('invalid_capability_overview_host')
    result = dict(schema_version='capability-overview.v1', discovery=catalog.search(),
                  runtime=runtime, limitations=[
                      'arbitrary_selectors', 'annual_meaning_not_verified',
                      'all_fields_not_guaranteed', 'comparison_not_verified',
                      'calculation_not_completed', 'catalog_is_not_runtime_support',
                      'planning_is_not_reservation_or_authorization'], **flags)
    if planner is None:
        return result

    def overflow():
        runtime.update(rows=[], coverage_complete=False,
                       planning_status='scope_limit_requires_explicit_request')
        return result

    try:
        if (type(planner) not in (Planner, QueuedPlanner)
                or type(planner.admission) is not RuntimeAdmission
                or not isinstance(planner.hub, Hub)):
            raise ValueError
        admission = planner.admission
        registrations = admission.declared_registrations()
        adapters = planner.hub.adapters
        # Do not consume generators or inspect an unbounded adapter collection.
        if type(adapters) not in (list, tuple):
            raise ValueError
        if len(adapters) > adapter_limit or len(registrations) > adapter_limit:
            return overflow()
        declarations = {r.provider_id: r for r in registrations}
        candidates, names = [], set()
        unknown = False
        for adapter in adapters:
            policy = adapter.policy
            if type(policy) is not Policy:
                raise ValueError
            policy.__post_init__()
            if type(policy.name) is not str or policy.name in names:
                raise ValueError
            names.add(policy.name)
            price = getattr(adapter, 'capability', None)
            report = getattr(adapter, 'financial_capability', None)
            if price is not None:
                if type(price) is not Capability:
                    unknown = True
                else:
                    if type(price.instruments) is not frozenset or type(price.periods) is not frozenset:
                        raise ValueError
                    if len(price.instruments) > task_limit or len(price.periods) > task_limit:
                        return overflow()
                    price.__post_init__()
                    for instrument in price.instruments:
                        if (type(instrument) is not Instrument
                                or any(type(v) is not str for v in vars(instrument).values())):
                            raise ValueError
                        instrument.__post_init__()
                    if 'price' in price.fields and None in price.periods:
                        for instrument in sorted(price.instruments, key=lambda i: (
                                i.exchange, i.symbol, i.currency, i.session, i.basis)):
                            candidates.append((adapter, Task(instrument), price))
            if report is not None:
                if type(report) is not FinancialReportCapability:
                    unknown = True
                else:
                    if type(report.identities) is not frozenset:
                        raise ValueError
                    if len(report.identities) > task_limit:
                        return overflow()
                    report.__post_init__()
                    for identity in sorted(report.identities, key=lambda i: json.dumps(asdict(i), sort_keys=True)):
                        candidates.append((adapter, FinancialReportTask(identity), report))
            if price is None and report is None:
                unknown = True
            if len(candidates) > task_limit:
                return overflow()

        tasks = tuple(dict.fromkeys(task for _, task, _ in candidates))
        # Unknown capabilities may be inspected by the original planner; never
        # call it on that host and never invent a replacement eligibility path.
        assignments = {}
        if not unknown:
            planned = (planner.plan_queue(tasks) if type(planner) is QueuedPlanner
                       else planner.plan(tasks))
            assignments = {item.task: item for item in planned}
        if planner.admission is not admission:
            raise ValueError
        for adapter, task, capability in candidates:
            declaration = declarations.get(adapter.policy.name)
            task_type = 'price' if type(task) is Task else 'financials'
            host_status = declaration.status() if declaration is not None else 'unknown'
            matches = declaration is not None and task_type in declaration.task_types
            supports = capability.supports(task) is True
            admitted = admission.allows(adapter, task) is True
            state = 'verification_required'
            if not supports:
                state = 'denied'
            elif matches and host_status == 'connection_required':
                state = 'connection_required'
            elif matches and admitted:
                state = 'admitted_host_declaration'
            if type(task) is Task:
                task_view = dict(kind='price', instrument=asdict(task.instrument),
                                 field='price', period=None)
                scope = 'explicit_spot_price_only'
            else:
                identity = task.identity
                if type(identity) is ReportBundleIdentity:
                    from .financial_request import _bundle_wire
                    identity_record = _bundle_wire(identity)
                else:
                    identity_record = asdict(identity)
                token = sha256(json.dumps(identity_record, sort_keys=True,
                                          separators=(',', ':')).encode('utf-8')).hexdigest()
                if type(identity) is ReportBundleIdentity:
                    domain, identity_scope = 'dart_report', identity_record
                else:
                    # Free-form local issuer IDs and revision labels are private.
                    domain = 'openbb_income'
                    identity_scope = dict(symbol=identity.issuer.symbol, cik=identity.issuer.cik,
                                          scope=identity.issuer.scope, period=identity.period,
                                          limit=identity.limit, model=identity.model)
                task_view = dict(kind='financial_report', domain=domain,
                                 identity_token=token, scope=identity_scope)
                scope = 'exact_report_identity_only'
            hint = assignments.get(task)
            runtime['rows'].append(dict(
                provider=adapter.policy.name, task=task_view, executor_supported_scope=scope,
                host_declaration_status=host_status, runtime_status=state,
                synthetic=declaration.synthetic if declaration is not None else False,
                planning_hint=hint.status if hint is not None else 'not_planned',
                planned_provider=hint.provider if hint is not None else None,
                verification_level=level, **flags))
        runtime.update(coverage_complete=not unknown,
                       planning_status='verification_required' if unknown else 'planned')
        return result
    except Exception:
        # Do not reflect host diagnostics, raw fields, or rights references.
        raise ValueError('invalid_capability_overview_host') from None
