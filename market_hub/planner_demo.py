"""Finite offline allocation demonstration; all observations are synthetic."""
import asyncio
import json
from dataclasses import asdict
from .core import Hub, Instrument, QuotaLedger
from .demo import DemoAdapter
from .planner import Capability, Planner, Task


class ScopedDemoAdapter(DemoAdapter):
    capability: Capability


async def run():
    kr = Instrument('XKRX', '005930', 'KRW')
    us = Instrument('XNAS', 'AAPL', 'USD')
    adapters = [ScopedDemoAdapter('synthetic-kr'), ScopedDemoAdapter('synthetic-us')]
    counts = {a.policy.name: 0 for a in adapters}
    for adapter, instrument in zip(adapters, (kr, us)):
        adapter.capability = Capability(frozenset({instrument}), frozenset({'price'}), True)
        original = adapter.fetch
        async def counted(key, original=original, name=adapter.policy.name):
            counts[name] += 1
            return await original(key)
        adapter.fetch = counted
    ledger = QuotaLedger(':memory:')
    try:
        planner = Planner(Hub(adapters, ledger))
        tasks = [Task(kr), Task(us), Task(us)]
        plan = [asdict(x) for x in planner.plan(tasks)]
        first = await planner.execute(tasks)
        second = await planner.execute(tasks)
        def serial(rows):
            return [{**r, 'task': asdict(r['task'])} for r in rows]
        print(json.dumps({'synthetic': True, 'plan': plan, 'first': serial(first),
                          'second': serial(second), 'calls': counts}, ensure_ascii=False))
    finally:
        ledger.close()


def main():
    asyncio.run(run())


if __name__ == '__main__':
    main()
