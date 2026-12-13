"""Deterministic offline allocation. No NLP, network, credentials or AI dependency.

Capabilities are trusted local declarations, NOT proof of a provider's permission.
Plans are read-only hints; the existing Hub owns cache, flights and atomic quota.
"""
import math
from dataclasses import dataclass
from datetime import date
from typing import Optional, Tuple, Union
from .core import Hub, Instrument, Unavailable
from .financial_execution import FinancialReportTask


@dataclass(frozen=True)
class Task:
    instrument: Instrument
    field: str = 'price'
    period: Optional[Tuple[str, str]] = None

    def __post_init__(self):
        if not isinstance(self.instrument, Instrument) or self.field not in {'price', 'market_cap', 'volume', 'sector'}:
            raise ValueError('invalid_task')
        if self.period is not None:
            if (type(self.period) is not tuple or len(self.period) != 2
                    or any(type(x) is not str for x in self.period)):
                raise ValueError('invalid_period')
            start, end = (date.fromisoformat(x) for x in self.period)
            if start > end or tuple(x.isoformat() for x in (start, end)) != self.period:
                raise ValueError('invalid_period')


@dataclass(frozen=True)
class Capability:
    instruments: frozenset
    fields: frozenset
    permitted: bool = False
    periods: frozenset = frozenset({None})

    def __post_init__(self):
        if (type(self.instruments) is not frozenset or not self.instruments
                or any(not isinstance(x, Instrument) for x in self.instruments)
                or type(self.fields) is not frozenset or not self.fields
                or not self.fields <= {'price', 'market_cap', 'volume', 'sector'}
                or type(self.permitted) is not bool or type(self.periods) is not frozenset):
            raise ValueError('invalid_capability')
        for period in self.periods:
            Task(next(iter(self.instruments)), period=period)

    def supports(self, task):
        return (self.permitted and task.instrument in self.instruments
                and task.field in self.fields and task.period in self.periods)


@dataclass(frozen=True)
class Assignment:
    task: Union[Task, FinancialReportTask]
    provider: Optional[str]
    status: str


class Planner:
    """One planner/Hub, one event loop; no process-wide flight claim.

    Explicit caller-supplied instruments/fields define the scope. Ambiguous themes
    must be resolved by the caller; this module never invents sector membership.
    """
    def __init__(self, hub, admission=None, *, local_document_max_cache_age=1):
        if (type(local_document_max_cache_age) not in (int, float)
                or not 0 <= local_document_max_cache_age <= 86400
                or not math.isfinite(local_document_max_cache_age)):
            raise ValueError('invalid_local_document_cache_age')
        if admission is not None:
            from .runtime_admission import RuntimeAdmission
            if type(admission) is not RuntimeAdmission:
                raise ValueError('invalid_runtime_admission')
        if not isinstance(hub, Hub) or hub.capability_filter is not None or hub.inflight:
            raise ValueError('planner_requires_idle_unowned_hub')
        self._local_document_max_cache_age = local_document_max_cache_age
        self.hub = hub
        self.admission = admission
        hub.capability_filter = lambda key: self._eligible(self._task_from_key(key))

    @staticmethod
    def _is_report(task):
        from .financial_execution import FinancialReportTask
        return type(task) is FinancialReportTask

    @classmethod
    def _task_from_key(cls, key):
        return key if cls._is_report(key) else Task(key)

    @classmethod
    def _task_key(cls, task):
        return task if cls._is_report(task) else task.instrument

    @classmethod
    def _executable(cls, task):
        return cls._is_report(task) or (task.field == 'price' and task.period is None)

    @staticmethod
    def _payload_provider(payload):
        from .financial_execution import FinancialReportValue
        return payload.provider if type(payload) is FinancialReportValue else payload['provider']

    @classmethod
    def _returned_provider(cls, value):
        return cls._payload_provider(value['report'] if 'report' in value else value['quote'])

    def _cache_max_age(self, task):
        # Host-only policy for verified fixed document identities, never prices
        # or API/income reports. Validation also rejects forged local bindings.
        if self._is_report(task):
            from .financial_request import ReportBundleIdentity
            from .dart_html_request import validate_local_document_identity
            if (type(task.identity) is ReportBundleIdentity
                    and task.identity.source_profile == 'local_official_document'):
                validate_local_document_identity(task.identity)
                return self._local_document_max_cache_age
        return 1

    async def _get_value(self, task, provider):
        if self._is_report(task):
            age = self._cache_max_age(task)
            if age != 1:
                return await self.hub.get_report(task, provider=provider or '', max_cache_age=age)
            return await self.hub.get_report(task, provider=provider or '')
        return await self.hub.get_quote(task.instrument, provider=provider)

    def _eligible(self, task):
        if self._is_report(task):
            from .financial_execution import FinancialReportCapability
            from .runtime_admission import RuntimeAdmission
            if type(self.admission) is not RuntimeAdmission:
                return []
            return [a for a in self.hub.adapters
                    if type(getattr(a, 'financial_capability', None)) is FinancialReportCapability
                    and a.financial_capability.supports(task)
                    and self.admission.allows(a, task)]
        return [a for a in self.hub.adapters
                if isinstance(getattr(a, 'capability', None), Capability)
                and a.capability.supports(task)
                and (self.admission is None or self.admission.allows(a, task))]

    def plan(self, tasks):
        tasks = tuple(tasks)
        if len(tasks) > 256 or any(not isinstance(t, Task) and not self._is_report(t) for t in tasks):
            raise ValueError('invalid_task_batch')
        claimed, result = set(), []
        for task in dict.fromkeys(tasks):
            key = self._task_key(task)
            spot = self._executable(task)
            eligible = self._eligible(task)
            prior = self.hub.cache.get(key) if spot else None
            prior_admitted = ((self.admission is None and not self._is_report(task)) or
                              (prior is not None and any(a.policy.name == self._payload_provider(prior[0])
                                                       for a in eligible)))
            if prior and prior_admitted and 0 <= self.hub.now() - prior[1] <= self._cache_max_age(task):
                result.append(Assignment(task, self._payload_provider(prior[0]), 'cache'))
                continue
            if spot and key in self.hub.inflight and (self.admission is None or eligible):
                result.append(Assignment(task, None, 'inflight'))
                continue
            if spot and key in self.hub.review_required:
                result.append(Assignment(task, None, 'failure_requires_review'))
                continue
            owner = next((a for a in eligible if a.policy.quota_group not in claimed
                          and self.hub.ledger.available(a.policy.quota_group,
                              self.hub.now(), a.policy.daily_limit)), None)
            if owner:
                claimed.add(owner.policy.quota_group)
            result.append(Assignment(task, owner.policy.name if owner else None,
                                     'assigned' if owner else ('quota_unavailable' if eligible else 'unsupported')))
        return tuple(result)

    async def execute(self, tasks):
        # Freeze the complete allocation before the first remote-capable await.
        plan = self.plan(tasks)
        results = []
        for item in plan:
            task = item.task
            if not self._executable(task):
                results.append({'task': task, 'status': 'execution_unsupported'})
                continue
            if (self._is_report(task) or self.admission is not None) and not self._eligible(task):
                results.append({'task': task, 'status': 'unavailable', 'reason': 'runtime_not_admitted'})
                continue
            # Another caller may have populated the flight/cache after planning.
            key = self._task_key(task)
            reuse = (key in self.hub.inflight or
                     (key in self.hub.cache and
                      0 <= self.hub.now() - self.hub.cache[key][1] <= self._cache_max_age(task)))
            if item.status not in {'assigned', 'cache', 'inflight'} and not reuse:
                results.append({'task': task, 'status': 'unavailable', 'reason': item.status})
                continue
            try:
                value = await self._get_value(task, item.provider)
                # Cache/flight reuse is not permission to deliver a denied source.
                # Recheck after await so replacement host declarations also apply.
                if (self._is_report(task) or self.admission is not None) and not any(
                        a.policy.name == self._returned_provider(value) for a in self._eligible(task)):
                    results.append({'task': task, 'status': 'unavailable', 'reason': 'source_not_admitted'})
                    continue
                results.append({'task': task, 'status': 'ok', 'value': value})
            except Unavailable:
                results.append({'task': task, 'status': 'unavailable'})
        return results
