import asyncio
import importlib
import tempfile
import unittest
from pathlib import Path

try:
    c = importlib.import_module("market_hub.core")
except ModuleNotFoundError as e:
    if e.name != "market_hub.core":
        raise
    c = None

class CoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.assertIsNotNone(c, "시세 통합 엔진이 아직 구현되지 않았다")
        self.now = [1000.0]
        self.ledger = c.QuotaLedger(":memory:")
        self.key = c.Instrument("XNAS", "AAPL", "USD", "regular", "last")
        self.adapters = []

    def tearDown(self):
        if c is not None and hasattr(self, "ledger"):
            self.ledger.close()

    def adapter(self, name="demo-a", group=None, response=None):
        outer = self
        class Adapter:
            calls = 0
            policy = c.Policy(name, group or name, 1.0, 20, "synthetic offline fixture")
            async def fetch(self, key):
                self.calls += 1
                await asyncio.sleep(0)
                if isinstance(response, Exception):
                    raise response
                return response or {"price":"100.00", "as_of":outer.now[0], "synthetic":True}
        a = Adapter()
        self.adapters.append(a)
        return a

    def hub(self, *adapters):
        return c.Hub(list(adapters), self.ledger, now=lambda:self.now[0], timeout=0.02)

    async def test_deduplicate_concurrent_consumers(self):
        a = self.adapter()
        h = self.hub(a)
        values = await asyncio.gather(*(h.get_quote(self.key) for _ in range(20)))
        self.assertEqual(a.calls, 1)
        self.assertTrue(all(v["quote"]["provider"] == "demo-a" for v in values))

    async def test_fresh_cache_avoids_duplicate_fetch(self):
        a = self.adapter(); h = self.hub(a)
        await h.get_quote(self.key)
        r = await h.get_quote(self.key)
        self.assertTrue(r["cache_hit"])
        self.assertEqual(a.calls, 1)

    async def test_partition_different_symbols_without_exceeding_provider_spacing(self):
        a = self.adapter(); b = self.adapter("demo-b")
        h = self.hub(a,b)
        x = await h.get_quote(self.key)
        y = await h.get_quote(c.Instrument("XNAS","MSFT","USD","regular","last"))
        self.assertEqual([x["quote"]["provider"], y["quote"]["provider"]], ["demo-a","demo-b"])
        self.assertEqual([a.calls,b.calls], [1,1])

    async def test_shared_quota_group_is_not_extra_capacity(self):
        a=self.adapter(group="same-broker");b=self.adapter("demo-b",group="same-broker")
        h=self.hub(a,b)
        await h.get_quote(self.key)
        with self.assertRaises(c.Unavailable):
            await h.get_quote(c.Instrument("XNAS","MSFT","USD","regular","last"))
        self.assertEqual(a.calls+b.calls,1)

    async def test_quota_survives_restart_and_clock_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"quota.sqlite"
            l=c.QuotaLedger(str(p));self.assertTrue(l.reserve("g",1000,1,1));l.close()
            l=c.QuotaLedger(str(p))
            self.assertFalse(l.reserve("g",1000.5,1,1))
            self.assertFalse(l.reserve("g",900,1,1))
            self.assertFalse(l.reserve("g",1002,1,1));l.close()

    async def test_reject_account_fields_without_echoing_value(self):
        a=self.adapter(response={"price":"100","as_of":1000,"synthetic":True,"account":"DO_NOT_ECHO"})
        with self.assertRaises(c.Unavailable) as e:
            await self.hub(a).get_quote(self.key)
        self.assertNotIn("DO_NOT_ECHO",str(e.exception))

    async def test_invalid_price_and_future_timestamp_fail_closed(self):
        for data in [{"price":"NaN","as_of":1000,"synthetic":True},
                     {"price":"-1","as_of":1000,"synthetic":True},
                     {"price":"100","as_of":2000,"synthetic":True}]:
            a=self.adapter(name="demo-"+str(len(self.adapters)),response=data)
            with self.assertRaises(c.Unavailable):
                await self.hub(a).get_quote(self.key)

    async def test_failure_retains_prior_quote_with_stale_flag(self):
        a=self.adapter();h=self.hub(a)
        await h.get_quote(self.key);self.now[0]+=2
        async def fail(key):
            raise RuntimeError("SECRET_TOKEN_SHOULD_NOT_ESCAPE")
        a.fetch=fail
        r=await h.get_quote(self.key,max_cache_age=0)
        self.assertTrue(r["stale"])
        self.assertEqual(r["quote"]["price"],"100.00")
        self.assertNotIn("SECRET_TOKEN",str(r))

    async def test_source_age_is_not_refresh_time(self):
        a=self.adapter(response={"price":"100","as_of":500,"synthetic":True})
        r=await self.hub(a).get_quote(self.key)
        self.assertTrue(r["stale"])
        self.assertEqual(r["source_age_seconds"],500)

    async def test_sessions_do_not_share_cache(self):
        h=self.hub(self.adapter(),self.adapter("demo-b"))
        x=await h.get_quote(self.key)
        k=c.Instrument("XNAS","AAPL","USD","post","last")
        y=await h.get_quote(k)
        self.assertNotEqual(x["quote"]["session"],y["quote"]["session"])

    async def test_rate_limit_stops_current_request_not_rotate_keys(self):
        a=self.adapter(response=c.RateLimited(30));b=self.adapter("demo-b")
        with self.assertRaises(c.Unavailable):
            await self.hub(a,b).get_quote(self.key)
        self.assertEqual(b.calls,0)
        self.assertFalse(self.ledger.reserve("demo-a",1001,1,20))

    async def test_cancelled_waiter_does_not_cancel_shared_request(self):
        a=self.adapter(); event=asyncio.Event()
        async def slow(key):
            a.calls+=1;await event.wait()
            return {"price":"100","as_of":1000,"synthetic":True}
        a.fetch=slow;h=self.hub(a)
        one=asyncio.create_task(h.get_quote(self.key));two=asyncio.create_task(h.get_quote(self.key))
        await asyncio.sleep(0);await asyncio.sleep(0)
        one.cancel()
        with self.assertRaises(asyncio.CancelledError):await one
        event.set();r=await two
        self.assertEqual(a.calls,1);self.assertEqual(r["quote"]["price"],"100")

    async def test_instrument_rejects_url_or_account_payload(self):
        with self.assertRaises(ValueError):c.Instrument("XNAS","https://evil","USD","regular","last")
        with self.assertRaises(ValueError):c.Instrument.from_dict({"symbol":"AAPL","account":"x"})

    async def test_conflicting_group_policies_rejected(self):
        a=self.adapter(group="shared");b=self.adapter("demo-b",group="shared")
        b.policy=c.Policy("demo-b","shared",0.1,100,"synthetic offline fixture")
        with self.assertRaises(ValueError):self.hub(a,b)

if __name__ == "__main__":unittest.main()
