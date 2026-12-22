"""python3 run.py --seed 1 [--brands nirvaah] [--weeks 12] [--arms memory,no_memory] [--cap 8] [--quiet-voice]"""

import argparse, functools, json, time
from concurrent.futures import ThreadPoolExecutor
from harness import loop, baselines
from harness.llm import LLM
from harness.agent import Brain, tag_legacy
from world.sim import World
from world.connectors import Client

if __name__ == "__main__":
    print = functools.partial(print, flush=True)
    a = argparse.ArgumentParser()
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--brands", default="")
    a.add_argument("--weeks", type=int, default=12)
    a.add_argument("--arms", default="memory,no_memory")
    a.add_argument("--cap", type=float, default=5, help="max USD (API list price) per arm")
    a.add_argument("--no-voice", action="store_true")
    a.add_argument("--name", default="")
    z = a.parse_args()
    brands = z.brands.split(",") if z.brands else None
    name = z.name or f"seed{z.seed}"
    out = f"runs/{name}"
    t = time.time()
    world = World(z.seed, brands)
    tl = LLM(f"{out}/tag_ledger.jsonl", 1)
    tags = tag_legacy(tl, {k: Client(world, k) for k in world.brands})
    truth_tags = {k: {i: x.angle for i, x in b.ads.items()} for k, b in world.brands.items()}
    hit = sum(tags[k].get(i) == v for k in tags for i, v in truth_tags[k].items())
    print(f"Haiku tagged {hit}/{sum(map(len, truth_tags.values()))} old ads correctly")

    def arm(n):
        llm = LLM(f"{out}/{n}_ledger.jsonl", z.cap)
        brain = Brain(llm, f"{out}/{n}_files", memory=n == "memory", voice=n == "memory" and not z.no_voice)
        res = loop.run(n, z.seed, brands, z.weeks, brain, tags, log=print)
        loop.save(res, f"{out}/{n}.json")
        return n, res

    arms = [x for x in z.arms.split(",") if x]
    with ThreadPoolExecutor(2) as ex:
        res = dict(ex.map(arm, arms))
    for r in ["hold", "wind_down", "roas_rule", "profit_rule", "oracle"]:
        res[r] = loop.run(r, z.seed, brands, z.weeks)
        loop.save(res[r], f"{out}/{r}.json")
    print(f"\nProfit added by ads over {z.weeks} weeks, luck removed (₹ thousand)")
    for n, r in res.items():
        T = loop.totals(r)
        print(
            f"  {n:12s} {sum(v['expected'] for v in T.values()) / 1000:8.0f}   "
            + "  ".join(f"{k} {v['expected'] / 1000:.0f}" for k, v in T.items())
        )
    print(f"{time.time() - t:.0f}s")
