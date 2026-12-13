"""Offline capability-aware allocation and existing-Hub integration."""
import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path
from market_hub.core import Hub, Instrument, Policy, QuotaLedger, Unavailable, RateLimited
from market_hub import planner as p


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = [1000.0]
        self.ledger = QuotaLedger(':memory:')
        self.kr = Instrument('XKRX', '005930', 'KRW')
        self.us = Instrument('XNAS', 'AAPL', 'USD')
        self.adapters = []

    def tearDown(self):
        self.ledger.close()

    def adapter(self, name, instruments, fields=('price',), permitted=True, group=None):
        outer = self
        class Adapter:
            policy = Policy(name, group or name, 1, 20, 'offline synthetic fixture')
            capability = p.Capability(frozenset(instruments), frozenset(fields), permitted)
            calls = 0
            async def fetch(self, key):
                self.calls += 1
                await asyncio.sleep(0)
                return {'price': '1', 'as_of': outer.now[0], 'synthetic': True}
        a = Adapter()
        self.adapters.append(a)
        return a

    def engine(self):
        h = Hub(self.adapters, self.ledger, now=lambda: self.now[0])
        return p.Planner(h)

    async def test_preassign_disjoint_work_and_reuse_cache(self):
        kr = self.adapter('synthetic-kr', [self.kr])
        us = self.adapter('synthetic-us', [self.us])
        engine = self.engine()
        tasks = [p.Task(self.kr), p.Task(self.us), p.Task(self.us)]
        plan = engine.plan(tasks)
        self.assertEqual([x.provider for x in plan], ['synthetic-kr', 'synthetic-us'])
        self.assertEqual([kr.calls, us.calls], [0, 0])
        results = await engine.execute(tasks)
        self.assertTrue(all(x['status'] == 'ok' for x in results))
        await engine.execute(tasks)
        self.assertEqual([kr.calls, us.calls], [1, 1])

    async def test_permission_fields_and_full_identity(self):
        self.adapter('blocked', [self.us], permitted=False)
        self.adapter('price', [self.us])
        self.adapter('supplement', [self.us], fields=('market_cap',))
        engine = self.engine()
        after = Instrument('XNAS', 'AAPL', 'USD', 'post')
        tasks = [p.Task(self.us), p.Task(self.us, 'market_cap'), p.Task(after),
                 p.Task(self.us, period=('2026-01-01', '2026-01-02'))]
        plan = engine.plan(tasks)
        self.assertEqual([x.provider for x in plan], ['price', 'supplement', None, None])
        result = await engine.execute([tasks[1]])
        self.assertEqual(result[0]['status'], 'execution_unsupported')
        self.assertEqual(sum(a.calls for a in self.adapters), 0)

    async def test_shared_quota_and_external_reservation_rechecked(self):
        self.adapter('one', [self.kr, self.us], group='shared')
        self.adapter('alias', [self.kr, self.us], group='shared')
        engine = self.engine()
        plan = engine.plan([p.Task(self.kr), p.Task(self.us)])
        self.assertIsNotNone(plan[0].provider)
        self.assertIsNone(plan[1].provider)
        self.assertTrue(self.ledger.reserve('shared', 1000, 1, 20))
        result = await engine.execute([p.Task(self.kr)])
        self.assertEqual(result[0]['status'], 'unavailable')
        self.assertEqual(sum(a.calls for a in self.adapters), 0)

    async def test_concurrent_requests_have_one_owner_even_if_plan_changes(self):
        a = self.adapter('one', [self.us])
        b = self.adapter('two', [self.us])
        engine = self.engine()
        results = await asyncio.gather(*(engine.execute([p.Task(self.us)]) for _ in range(10)))
        self.assertEqual(a.calls + b.calls, 1)
        self.assertTrue(all(r[0]['status'] == 'ok' for r in results))

    async def test_failure_does_not_automatically_take_over(self):
        a = self.adapter('one', [self.us])
        b = self.adapter('two', [self.us])
        async def fail(key):
            a.calls += 1
            raise RuntimeError('PRIVATE')
        a.fetch = fail
        result = await self.engine().execute([p.Task(self.us)])
        self.assertEqual(result[0]['status'], 'unavailable')
        self.assertEqual([a.calls, b.calls], [1, 0])
        self.assertNotIn('PRIVATE', str(result))


    async def test_terminal_failure_blocks_later_automatic_takeover(self):
        a = self.adapter('one', [self.us])
        b = self.adapter('two', [self.us])
        engine = self.engine()
        async def fail(key):
            a.calls += 1
            raise RateLimited(30)
        a.fetch = fail
        await engine.execute([p.Task(self.us)])
        self.now[0] += 60
        result = await engine.execute([p.Task(self.us)])
        self.assertEqual(result[0]['reason'], 'failure_requires_review')
        with self.assertRaises(Unavailable):
            await engine.hub.get_quote(self.us)
        self.assertEqual([a.calls, b.calls], [1, 0])

    async def test_timeout_does_not_start_second_provider(self):
        a = self.adapter('one', [self.us])
        b = self.adapter('two', [self.us])
        engine = self.engine()
        engine.hub.timeout = 0.01
        async def pending(key):
            a.calls += 1
            await asyncio.Event().wait()
            return {'price': '1', 'as_of': 1000.0, 'synthetic': True}
        a.fetch = pending
        await engine.execute([p.Task(self.us)])
        self.assertIn(self.us, engine.hub.review_required)
        self.assertEqual([a.calls, b.calls], [1, 0])

    async def test_not_sent_quota_race_is_not_failed_request(self):
        a = self.adapter('one', [self.us])
        engine = self.engine()
        assignment = engine.plan([p.Task(self.us)])[0]
        self.ledger.reserve('one', 1000, 1, 20)
        with self.assertRaises(Unavailable):
            await engine.hub.get_quote(self.us, provider=assignment.provider)
        self.assertNotIn(self.us, engine.hub.review_required)
        self.now[0] += 2
        result = await engine.execute([p.Task(self.us)])
        self.assertEqual(result[0]['status'], 'ok')
        self.assertEqual(a.calls, 1)

    async def test_legacy_quote_and_planned_quote_share_inflight(self):
        a = self.adapter('one', [self.us])
        engine = self.engine()
        await asyncio.gather(engine.hub.get_quote(self.us), engine.execute([p.Task(self.us)]))
        self.assertEqual(a.calls, 1)

    async def test_invalid_tasks_and_unregistered_capability_fail_closed(self):
        with self.assertRaises(ValueError):
            p.Task(self.us, period=('2026-02-01', '2026-01-01'))
        with self.assertRaises(ValueError):
            p.Task(self.us, field='account')
        self.adapter('one', [self.us])
        self.adapters[0].capability = None
        self.assertIsNone(self.engine().plan([p.Task(self.us)])[0].provider)

    async def test_public_offline_demo_reports_preassignment_and_reuse(self):
        result = subprocess.run([sys.executable, '-m', 'market_hub.planner_demo'],
                                cwd=Path(__file__).resolve().parents[1],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report['synthetic'])
        self.assertEqual(report['calls'], {'synthetic-kr': 1, 'synthetic-us': 1})
        self.assertEqual(len(report['plan']), 2)
        self.assertTrue(all(r['value']['cache_hit'] for r in report['second']))
