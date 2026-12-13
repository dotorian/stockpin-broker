"""Fail-closed admission from explicit, trusted local host declarations only.

This predicate does not authenticate a provider or independently prove execution,
contract or data-use rights. Evidence references are declarations, not verified
artifacts; synthetic fixture references are NOT actual brokerage approval.
Never construct registrations from MCP user-supplied readiness claims. There is
no discovery, credential/environment probing, networking, fetching or allocation.

A True result is only eligibility for the exact task, not execution completion,
quota reservation or permission to bypass the existing Planner/Hub gates. Period
capability may be admitted even when the executor cannot execute period data.
Snapshots do not track revocation: the trusted host must replace the admission
object when declarations change. This is not a sandbox against local Python code.
"""
from dataclasses import dataclass, replace
from typing import Tuple
from .onboarding import Registration
from .planner import Capability, Task
from .core import Instrument


@dataclass(frozen=True, init=False)
class RuntimeAdmission:
    """An immutable, detached snapshot of validated host Registrations.

    Invalid entries (including lookalikes/subclasses) or duplicate provider IDs
    raise ValueError('invalid_runtime_registrations'); empty input denies all.
    """

    _registrations: Tuple[Registration, ...]

    def __init__(self, registrations):
        try:
            rows = tuple(registrations)
            if any(type(row) is not Registration for row in rows):
                raise ValueError
            # Reconstruct with the existing validator; never keep caller objects.
            snapshot = tuple(replace(row) for row in rows)
            if len({row.provider_id for row in snapshot}) != len(snapshot):
                raise ValueError
        except Exception:
            raise ValueError('invalid_runtime_registrations') from None
        object.__setattr__(self, '_registrations', snapshot)

    def declared_registrations(self) -> tuple:
        """Return detached, revalidated declarations; never an authority grant."""
        try:
            if (type(self._registrations) is not tuple
                    or any(type(row) is not Registration for row in self._registrations)):
                raise ValueError
            snapshot = tuple(replace(row) for row in self._registrations)
            if len({row.provider_id for row in snapshot}) != len(snapshot):
                raise ValueError
            return snapshot
        except Exception:
            raise ValueError('invalid_runtime_registrations') from None

    def allows(self, adapter, task) -> bool:
        """Require ready registration AND exact existing capability support.

        Malformed/missing runtime structures and ordinary attribute/validation
        exceptions deny without exposing diagnostic details. Adapter code is
        trusted local code, not an untrusted plugin execution boundary.
        """
        try:
            from .financial_execution import FinancialReportTask, FinancialReportCapability
            if type(task) is FinancialReportTask:
                task.__post_init__()
                name = adapter.policy.name
                row = next((r for r in self._registrations if r.provider_id == name), None)
                if row is None or row.status() != 'ready' or 'financials' not in row.task_types:
                    return False
                capability = adapter.financial_capability
                if type(capability) is not FinancialReportCapability:
                    return False
                capability.__post_init__()
                return capability.supports(task) is True
            if type(task) is not Task or type(task.instrument) is not Instrument:
                return False
            task.instrument.__post_init__()
            task.__post_init__()
            name = adapter.policy.name
            if type(name) is not str:
                return False
            row = next((r for r in self._registrations if r.provider_id == name), None)
            if row is None or row.status() != 'ready' or task.field not in row.task_types:
                return False
            capability = adapter.capability
            if type(capability) is not Capability:
                return False
            capability.__post_init__()
            return capability.supports(task) is True
        except Exception:
            return False
