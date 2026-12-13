"""Bounded same-batch queue on the existing Planner and Hub.

Offline library seam only, not wired into MCP. Host-supplied RuntimeAdmission is
mandatory. A plan is an immutable allocation hint, never a quota reservation.
No second cache, quota SQL, automatic retry or provider takeover is introduced.
"""
import asyncio
import math

from .core import Unavailable
from .planner import Assignment, Planner
from .runtime_admission import RuntimeAdmission


class QueuedPlanner(Planner):
    """Same Hub/event-loop scope as Planner; the host owns admission updates.

    ``plan_queue(tasks)`` returns the existing Assignment tuple, adding ``queued``
    only for cold spot tasks excluded by this batch's claimed quota groups while
    the current ledger hint is available. Existing denials remain denials.

    ``execute_queue(tasks, max_wait_seconds=1.0)`` returns Planner-shaped rows.
    The strict int/float 0..5 budget is one monotonic batch deadline for quota
    waiting (including time already spent fetching). It is NOT a total fetch
    timeout: Hub's own timeout and shielded single-flight remain authoritative.
    Zero permits immediately available work and reuse, but no quota waiting.
    At most one Hub call per task; a pre-send reserve race returns unavailable.
    A returned stale observation retains the Hub's stale/failure semantics.
    """

    def __init__(self, hub, admission=None, *, local_document_max_cache_age=1):
        if type(admission) is not RuntimeAdmission:
            raise ValueError('invalid_runtime_admission')
        super().__init__(hub, admission=admission,
                         local_document_max_cache_age=local_document_max_cache_age)

    def _eligible(self, task):
        # Removing/replacing admission with a malformed value must not activate
        # the bare Planner's trusted-host compatibility bypass.
        if type(self.admission) is not RuntimeAdmission:
            return []
        return super()._eligible(task)

    def plan_queue(self, tasks):
        plan = super().plan(tasks)
        claimed = set()
        result = []
        for item in plan:
            if item.status == 'assigned':
                owner = next(a for a in self.hub.adapters
                             if a.policy.name == item.provider)
                claimed.add(owner.policy.quota_group)
            elif (item.status == 'quota_unavailable'
                  and self._executable(item.task)):
                owner = next((a for a in self._eligible(item.task)
                              if a.policy.quota_group in claimed
                              and self.hub.ledger.available(a.policy.quota_group,
                                  self.hub.now(), a.policy.daily_limit)), None)
                if owner is not None:
                    item = Assignment(item.task, owner.policy.name, 'queued')
            result.append(item)
        return tuple(result)

    def _reusable(self, key):
        prior = self.hub.cache.get(key)
        return (key in self.hub.inflight or
                (prior is not None and
                 0 <= self.hub.now() - prior[1] <= self._cache_max_age(self._task_from_key(key))))

    async def execute_queue(self, tasks, max_wait_seconds=1.0):
        if (type(max_wait_seconds) not in (int, float)
                or not 0 <= max_wait_seconds <= 5
                or not math.isfinite(max_wait_seconds)):
            raise ValueError('invalid_queue_wait')
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_wait_seconds
        plan = self.plan_queue(tasks)  # Entire allocation before any fetch/await.
        results = []
        for item in plan:
            task, key = item.task, self._task_key(item.task)
            row = {'task': task, 'status': 'unavailable'}
            if not self._executable(task):
                results.append({'task': task, 'status': 'execution_unsupported'})
                continue
            while True:
                eligible = self._eligible(task)
                if not eligible:
                    row['reason'] = 'runtime_not_admitted'
                    break
                reuse = self._reusable(key)
                # A cache/flight may belong to another provider; its actual
                # source is checked after await, never substituted or retried.
                if reuse:
                    break
                if key in self.hub.review_required:
                    row['reason'] = 'failure_requires_review'
                    break
                if item.status not in {'assigned', 'queued', 'cache'}:
                    row['reason'] = item.status
                    break
                owner = next((a for a in eligible if a.policy.name == item.provider), None)
                if owner is None:
                    row['reason'] = 'runtime_not_admitted'
                    break
                if self.hub.ledger.available(owner.policy.quota_group,
                                             self.hub.now(), owner.policy.daily_limit):
                    break
                remaining = deadline - loop.time()
                if remaining <= 0:
                    row['reason'] = 'queue_wait_exhausted'
                    break
                # Hint only: reserve is exclusively Hub._fetch's atomic gate.
                await asyncio.sleep(min(0.01, remaining))
            if 'reason' in row:
                results.append(row)
                continue
            try:
                # None in an inflight/unassigned plan means reuse-only, not
                # permission to select a new owner if that flight disappears.
                # Empty name cannot match any valid Policy; Hub can still reuse.
                value = await self._get_value(task, item.provider or '')
            except Unavailable:
                row['reason'] = ('failure_requires_review' if key in self.hub.review_required
                                 else 'quota_or_source_unavailable')
            else:
                if not any(a.policy.name == self._returned_provider(value)
                           for a in self._eligible(task)):
                    row['reason'] = 'source_not_admitted'
                else:
                    row.update(status='ok', value=value)
            results.append(row)
        return results
