"""오프라인 합성 데모. 실제 주가가 아니며 금융 API를 호출하지 않는다."""
import argparse
import asyncio
import json
import math
import time
from .core import Hub, Instrument, Policy, QuotaLedger, Unavailable

class DemoAdapter:
    def __init__(self,name):
        self.policy=Policy(name,name,0.001,1000,"offline synthetic fixture; no broker permission implied")
    async def fetch(self,key):
        await asyncio.sleep(0)
        return {"price":"1.00","as_of":time.time(),"synthetic":True}

def make_demo():
    ledger=QuotaLedger(":memory:")
    return Hub([DemoAdapter("synthetic-a"),DemoAdapter("synthetic-b")],ledger),ledger

async def run(steps,interval):
    hub,ledger=make_demo()
    try:
        for i in range(steps):
            key=Instrument("XNAS",["AAPL","MSFT","NVDA"][i%3],"USD")
            try: print(json.dumps(await hub.get_quote(key)),flush=True)
            except Unavailable:print(json.dumps({"synthetic":True,"status":"unavailable"}),flush=True)
            if i+1<steps:await asyncio.sleep(interval)
    finally:ledger.close()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--steps",type=int,default=3)
    p.add_argument("--interval",type=float,default=1)
    a=p.parse_args()
    if not 1<=a.steps<=1000 or not math.isfinite(a.interval) or not 0<=a.interval<=60:
        p.error("bounded steps/interval required")
    asyncio.run(run(a.steps,a.interval))

if __name__=="__main__":main()
