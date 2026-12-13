"""로컬·개인용 시세 조정기. 네트워크/인증/주문 기능은 포함하지 않는다."""
from __future__ import annotations
import asyncio
import math
import os
import re
import sqlite3
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Optional

class Unavailable(Exception):
    pass

class RateLimited(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after
        super().__init__("provider_rate_limited")

@dataclass(frozen=True)
class Instrument:
    exchange: str
    symbol: str
    currency: str
    session: str = "regular"
    basis: str = "last"

    def __post_init__(self):
        if (self.exchange not in {"XNAS", "XNYS", "XASE", "XKRX"}
                or not isinstance(self.symbol, str)
                or not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,23}", self.symbol)
                or self.currency not in {"USD", "KRW"}
                or self.session not in {"regular", "pre", "post"}
                or self.basis not in {"last", "close"}):
            raise ValueError("invalid_instrument")
        if (self.exchange == "XKRX") != (self.currency == "KRW"):
            raise ValueError("currency_exchange_mismatch")

    @classmethod
    def from_dict(cls, value):
        required = {"exchange", "symbol", "currency", "session", "basis"}
        if not isinstance(value, dict) or set(value) != required:
            raise ValueError("invalid_instrument_fields")
        return cls(**value)

@dataclass(frozen=True)
class Policy:
    name: str
    quota_group: str
    min_interval: float
    daily_limit: int
    contract_reference: str

    def __post_init__(self):
        if (not re.fullmatch(r"[a-z0-9-]{1,40}", self.name)
                or not re.fullmatch(r"[a-z0-9-]{1,40}", self.quota_group)
                or not isinstance(self.min_interval, (float,int))
                or isinstance(self.min_interval,bool)
                or not math.isfinite(self.min_interval) or self.min_interval <= 0
                or type(self.daily_limit) is not int or self.daily_limit < 1
                or not self.contract_reference):
            raise ValueError("invalid_policy")

class QuotaLedger:
    """동일 기기의 프로세스 간 SQLite 원자적 예약. 일 한도는 UTC 기준 원형."""
    def __init__(self, path):
        if path != ":memory:":
            p = Path(path)
            p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Refuse symbolic links; the trusted owner chooses the local state path.
            if p.is_symlink():
                raise ValueError("state_symlink_refused")
            fd = os.open(str(p), os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        self.db = sqlite3.connect(path, timeout=1, isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS quota (g TEXT PRIMARY KEY, next REAL NOT NULL, calls INTEGER NOT NULL, day TEXT NOT NULL)")

    def reserve(self, group, now, interval, daily_limit):
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT next,calls,day FROM quota WHERE g=?", (group,)).fetchone()
            next_at, calls, oldday = row or (0.0, 0, day)
            if oldday < day:
                calls = 0
            if now < next_at or oldday > day or calls >= daily_limit:
                self.db.execute("COMMIT")
                return False
            self.db.execute("INSERT OR REPLACE INTO quota VALUES (?,?,?,?)", (group, now+interval, calls+1, day))
            self.db.execute("COMMIT")
            return True
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def available(self, group, now, daily_limit):
        """Read-only planning hint; reserve remains the authoritative atomic gate."""
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        row = self.db.execute("SELECT next,calls,day FROM quota WHERE g=?", (group,)).fetchone()
        if row is None:
            return True
        next_at, calls, oldday = row
        return now >= next_at and oldday <= day and (oldday < day or calls < daily_limit)

    def cooldown(self, group, until):
        self.db.execute("UPDATE quota SET next=MAX(next,?) WHERE g=?", (until,group))

    def close(self):
        self.db.close()

class Hub:
    def __init__(self, adapters, ledger, now=time.time, timeout: float = 3):
        if not adapters or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("invalid_hub")
        groups, names = {}, set()
        for a in adapters:
            p = a.policy
            limits = (p.min_interval,p.daily_limit)
            if p.name in names or (p.quota_group in groups and groups[p.quota_group] != limits):
                raise ValueError("conflicting_provider_policy")
            names.add(p.name);groups[p.quota_group] = limits
        self.adapters, self.ledger, self.now, self.timeout = adapters, ledger, now, timeout
        self.lock = asyncio.Lock()
        self.inflight = {}
        self.closing = False
        self.cache = OrderedDict()
        self.cursor = 0
        self.capability_filter: Optional[Callable] = None
        self.review_required = set()

    def providers(self):
        return [{"provider":a.policy.name,"quota_group":a.policy.quota_group,
                 "min_interval_seconds":a.policy.min_interval,"daily_limit":a.policy.daily_limit,
                 "scope":"personal_local","redistribution_enabled":False}
                for a in self.adapters]

    async def get_quote(self, key, max_cache_age=1, max_source_age=30, *, provider=None):
        if not isinstance(key, Instrument):
            raise ValueError("instrument_required")
        for value in (max_cache_age,max_source_age):
            if type(value) not in (int,float) or not math.isfinite(value) or not 0 <= value <= 3600:
                raise ValueError("invalid_freshness")
        value, cache_hit, degraded = await self._get_shared(key, provider, max_cache_age)
        return self._view(value, cache_hit, degraded, max_source_age)

    async def get_report(self, task, *, provider, max_cache_age=1):
        """Trusted-host report entry; explicit owner or '' (reuse only).

        Returns {'report': FinancialReportValue, 'cache_hit': bool,
        'degraded': bool}. Cache/flight reuse can return another actual provider;
        the admitted Planner MUST reapprove result['report'].provider after await.
        capability_filter receives exact FinancialReportTask for reports and the
        existing Instrument for prices. Host admission belongs to that shared
        hook/Planner, not to this low-level method. No source as_of is invented.
        """
        from .financial_execution import FinancialReportTask
        if type(task) is not FinancialReportTask:
            raise ValueError('financial_report_task_required')
        FinancialReportTask(task.identity)  # Revalidate at execution boundary.
        if type(provider) is not str:
            raise ValueError('explicit_report_provider_required')
        from .financial_request import ReportBundleIdentity
        maximum = 1
        if (type(task.identity) is ReportBundleIdentity
                and task.identity.source_profile == 'local_official_document'):
            from .dart_html_request import validate_local_document_identity
            validate_local_document_identity(task.identity)
            maximum = 86400
        if (type(max_cache_age) not in (int, float)
                or not 0 <= max_cache_age <= maximum or not math.isfinite(max_cache_age)):
            raise ValueError('invalid_freshness')
        value, cache_hit, degraded = await self._get_shared(task, provider, max_cache_age)
        return {'report': value, 'cache_hit': cache_hit, 'degraded': degraded}

    async def quiesce(self, *, deadline: float) -> bool:
        """Close admission and observe existing producers; never cancel or close.

        The absolute deadline belongs to the caller's running-loop clock. A
        false result requires the embedded owner to retain loop/ledger/Hub.
        """
        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            raise ValueError('invalid_shutdown_deadline')
        async with self.lock:
            self.closing = True
            tasks = tuple(self.inflight.values())
        pending = tuple(t for t in tasks if not t.done())
        remaining = max(0.0, deadline - asyncio.get_running_loop().time())
        if pending and remaining:
            await asyncio.wait(pending, timeout=remaining)
        return all(t.done() for t in tasks)

    async def _get_shared(self, key, provider, max_cache_age):
        async with self.lock:
            if self.closing:
                raise Unavailable('hub_closing')
            prior = self.cache.get(key)
            if prior and 0 <= self.now()-prior[1] <= max_cache_age:
                return prior[0], True, key in self.review_required
            task = self.inflight.get(key)
            if task is None:
                if len(self.inflight) >= 64:
                    raise Unavailable("local_concurrency_limit")
                task = asyncio.create_task(self._fetch(key, provider))
                self.inflight[key] = task
                def complete(t):
                    if self.inflight.get(key) is t:
                        self.inflight.pop(key,None)
                    if not t.cancelled():
                        t.exception()  # Consume failure even if every waiter cancelled.
                task.add_done_callback(complete)
        value, degraded = await asyncio.shield(task)
        return value, False, degraded

    def _view(self, quote, cache_hit, degraded, max_source_age):
        age = max(0.0, self.now()-quote["as_of"])
        return {"quote":dict(quote),"cache_hit":cache_hit,
                "stale":degraded or age > max_source_age,"source_age_seconds":age}

    def _normalize(self, key, provider, value):
        if not isinstance(value,dict) or set(value) != {"price","as_of","synthetic"}:
            raise ValueError("invalid_quote_fields")
        price = value["price"]
        if not isinstance(price,str) or not 1 <= len(price) <= 40:
            raise ValueError("invalid_price")
        try:
            amount = Decimal(price)
        except InvalidOperation:
            raise ValueError("invalid_price") from None
        as_of = value["as_of"]
        if (not amount.is_finite() or not 0 < amount <= Decimal("1e12")
                or type(as_of) not in (int,float) or not math.isfinite(as_of)
                or as_of <= 0 or as_of > self.now()+5 or type(value["synthetic"]) is not bool):
            raise ValueError("invalid_quote")
        return {**asdict(key),"provider":provider,"price":price,"as_of":as_of,
                "synthetic":value["synthetic"]}

    async def _fetch(self, key, provider=None):
        from .financial_execution import FinancialReportTask, FinancialReportCapability, FinancialReportValue
        from .financial_projection import validate_report_response
        report = type(key) is FinancialReportTask
        if key in self.review_required:
            if key in self.cache:
                return self.cache[key][0], True
            raise Unavailable("failure_requires_review")
        routed = self.capability_filter is not None or provider is not None
        if report and provider == '':
            candidates = []  # Reuse-only never reassigns a disappeared flight.
        else:
            candidates = (self.capability_filter(key) if self.capability_filter else
                          self.adapters if report else
                          self.adapters[self.cursor:] + self.adapters[:self.cursor])
        if provider is not None:
            candidates = [a for a in candidates if a.policy.name == provider]
        for a in candidates:
            if report:
                capability = getattr(a, 'financial_capability', None)
                if (a not in self.adapters or type(capability) is not FinancialReportCapability
                        or not capability.supports(key) or type(getattr(a, 'synthetic', None)) is not bool
                        or not callable(getattr(a, 'fetch_report', None))):
                    continue
            p = a.policy
            if not self.ledger.reserve(p.quota_group,self.now(),p.min_interval,p.daily_limit):
                continue
            if not report:
                self.cursor = (self.adapters.index(a)+1) % len(self.adapters)
            try:
                if report:
                    value = await asyncio.wait_for(a.fetch_report(key.identity), timeout=self.timeout)
                    quote = FinancialReportValue(p.name, key.identity, value, a.synthetic)
                    blocked, _ = validate_report_response(key.identity, quote.response)
                    if blocked:
                        raise ValueError('invalid_report_response')
                else:
                    value = await asyncio.wait_for(a.fetch(key),timeout=self.timeout)
                    quote = self._normalize(key,p.name,value)
            except asyncio.CancelledError:
                if report or routed:
                    # Caller cancellation is shielded; adapter/flight cancellation
                    # after reserve is still possibly sent, not retry permission.
                    self.review_required.add(key)
                    try:
                        self.ledger.cooldown(p.quota_group, self.now()+30)
                    except sqlite3.Error:
                        # The local fence survives; failed storage is not proof
                        # of cooldown. Preserve the original cancellation.
                        pass
                raise
            except RateLimited as e:
                if routed:
                    self.review_required.add(key)
                retry = e.retry_after
                if type(retry) not in (float,int) or not math.isfinite(retry) or retry < 1:
                    retry = 60
                self.ledger.cooldown(p.quota_group,self.now()+min(retry,86400))
                break  # Never rotate identities in response to a broker 429.
            except Exception:
                # Never copy provider exception messages/headers/tokens into output.
                self.ledger.cooldown(p.quota_group,self.now()+30)
                if routed:
                    self.review_required.add(key)
                    break  # A possibly sent/failed request is not a safe takeover signal.
                continue
            prior = self.cache.get(key)
            if not report and prior:
                assert isinstance(quote, dict)  # Closed quote/report dispatch above.
                if quote["as_of"] < prior[0]["as_of"]:
                    return prior[0], True
            self.cache[key] = (quote,self.now())
            self.cache.move_to_end(key)
            while len(self.cache) > 256:
                self.cache.popitem(last=False)
            return quote, False
        if key in self.cache:
            return self.cache[key][0], True
        raise Unavailable("no_admissible_report" if report else "no_admissible_quote")
