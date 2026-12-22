"""Did memory pick better ads, or draw luckier ones? No model calls. python3 -m harness.explain_ads"""

from concurrent.futures import ProcessPoolExecutor
from .explain import *


def rep(seed, k, B, A, even=True, concept=None):
    w = World(seed)
    b = w.brands[k]
    for n in range(12):
        for x in B["history"][k][n]["done"]:
            if x["kind"] == "budget":
                b.budgets[x["target"]] = x["to"]
            elif x["kind"] == "status":
                (b.paused.add if x["to"] == "PAUSED" else b.paused.discard)(x["target"])
        for x in A["history"][k][n]["done"]:
            if x["kind"] == "pause_ad":
                b.ads[x["target"]].status = "PAUSED"
            elif x["kind"] == "new_ad":
                a = w._add(b, x["adset"], x["angle"], x["format"], "", "")
                if even:
                    a.quality = 1.0
        w.step()
    return sum(l["expected_ads"] for l in b.ledger[WARMUP:]), b


def unitprofit(w, b, a):  # hidden profit per rupee of a fresh concept in Metro at a middling budget, luck aside
    from world.sim import ADSETS, clip

    A = ADSETS["metro"]
    t = b.truth["angle"][a[0]]
    c = b.cfg
    e = t["ctr"] * t["cvr"] * b.truth["fmt"][a[1]]
    return (
        b.truth["epr"]
        * e
        * (2**-0.65)
        * A["cvr"]
        / A["cpm"]
        * A["incr"]
        * w._contrib(
            b,
            clip(c["cod"] + A["cod"] + t["cod"], 0.05, 0.9),
            clip(c["rto"] * A["rto"] * t["rto"], 0.03, 0.8),
            0.9 if a[0] == "price_offer" else 1,
        )
        - 1
    )


def job(it):
    s, (m, n) = it
    M, N = load(m, "memory"), load(n, "no_memory")
    out = []
    for k in M["brands"]:
        w = World(s)
        b = w.brands[k]
        from world.sim import ANGLES, FORMATS

        bad = {"nirvaah": "urgency", "tapri": "founder_story", "loomkin": "demo_video"}[k]
        U = {(a, f): unitprofit(w, b, (a, f)) for a in ANGLES for f in FORMATS if bad not in (a, f)}
        order = sorted(U, key=U.get, reverse=True)
        gain = lambda e: (rep(s, k, M, M, e)[0] - rep(s, k, N, N, e)[0]) / 1e5
        d = {}
        for t, r in (("mem", M), ("off", N)):
            ads = [
                (h["week"] + 1, x["angle"], x["format"], x["adset"])
                for h in r["history"][k]
                for x in h["done"]
                if x["kind"] == "new_ad"
            ]
            d[t] = dict(
                mean=sum(U.get(a[1:3], 0) for a in ads) / len(ads),
                first=next((a[0] for a in ads if a[1:3] in order[:3]), None),
                rank=[(a[0], order.index(a[1:3]) + 1 if a[1:3] in order else 0) for a in ads],
            )
        out.append(
            (
                s,
                k,
                gain(True),
                gain(False),
                d,
                [(a[:9], f[:6], round(U[a, f], 2)) for a, f in order[:3]],
                round(sorted(U.values())[len(U) // 2], 2),
            )
        )
    return out


if __name__ == "__main__":
    with ProcessPoolExecutor(3) as ex:
        R = [x for r in ex.map(job, RUNS.items()) for x in r]
    for x in sorted(R, key=lambda x: (x[1], x[0])):
        print(
            x[0],
            x[1],
            f"gain {x[3]:+.1f}, luck evened {x[2]:+.1f}",
            "launch quality mem %.2f off %.2f" % (x[4]["mem"]["mean"], x[4]["off"]["mean"]),
            "first top-3 wk",
            x[4]["mem"]["first"],
            x[4]["off"]["first"],
            "best",
            x[5],
            "median",
            x[6],
        )
    for k in ("nirvaah", "tapri", "loomkin"):
        q = [x for x in R if x[1] == k and x[0] != 1]
        print(
            k,
            "unseen mean gain",
            round(sum(x[3] for x in q) / 5, 2),
            "luck evened",
            round(sum(x[2] for x in q) / 5, 2),
            "launch quality",
            round(sum(x[4]["mem"]["mean"] for x in q) / 5, 2),
            round(sum(x[4]["off"]["mean"] for x in q) / 5, 2),
        )
    for x in R:
        if x[1] == "tapri" and x[0] in (31, 32):
            print(x[0], "mem (week, rank of 20)", x[4]["mem"]["rank"], "\n   off", x[4]["off"]["rank"])
    for s in (31, 32):
        r = load(RUNS[s][0], "memory")
        for h in r["history"]["tapri"][:7]:
            print("\nMEM", s, "wk", h["week"] + 1)
            [
                print("  ", a["angle"], a["format"], a["adset"], "|", a.get("hypothesis", "")[:330])
                for a in h["raw"]["new_ads"]
            ]
        print("LESSONS wk8", r["history"]["tapri"][7]["extra"]["lessons"][:1800])
