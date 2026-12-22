"""Where does memory's gain come from? Replays saved decisions through the world. No model calls.
python3 -m harness.explain"""

import json, math
from concurrent.futures import ProcessPoolExecutor
from world.sim import World, WARMUP, rng
from .verdict import TRIAL, EARLIER

RUNS = EARLIER | TRIAL | {1: ("dev", "dev")}  # world 1 is the development world: shown, never pooled


def load(run, arm):
    return json.load(open(f"runs/{run}/{arm}.json"))


def replay(seed, k, budgets, ads):
    """Profit for one client when budget and on/off moves come from one saved run and ad choices from another."""
    w = World(seed)
    b = w.brands[k]
    for n in range(12):
        for x in budgets["history"][k][n]["done"]:
            if x["kind"] == "budget":
                b.budgets[x["target"]] = x["to"]
            elif x["kind"] == "status":
                (b.paused.add if x["to"] == "PAUSED" else b.paused.discard)(x["target"])
        for x in ads["history"][k][n]["done"]:
            if x["kind"] == "pause_ad":
                b.ads[x["target"]].status = "PAUSED"
            elif x["kind"] == "new_ad":
                assert w._add(b, x["adset"], x["angle"], x["format"], "", "").id == x["target"]
        w.step()
    return sum(l["expected_ads"] for l in b.ledger[WARMUP:]), b


def strength(b, ad):
    t = b.truth["angle"][ad.angle]
    return t["ctr"] * t["cvr"] * b.truth["fmt"][ad.fmt]


def refreshed(seed, k, N, M):
    """Memory off, unchanged, except it also re-cuts its own latest ad whenever it has launched fewer ads than memory had by then.
    Uses nothing the memory-off buyer could not have known. Copies get average luck."""
    w = World(seed)
    b = w.brands[k]
    ids = {}
    count = lambda r, n: sum(x["kind"] == "new_ad" for h in r["history"][k][: n + 1] for x in h["done"])
    extra = 0
    last = None
    for n in range(12):
        for x in N["history"][k][n]["done"]:
            if x["kind"] == "budget":
                b.budgets[x["target"]] = x["to"]
            elif x["kind"] == "status":
                (b.paused.add if x["to"] == "PAUSED" else b.paused.discard)(x["target"])
            elif x["kind"] == "pause_ad":
                b.ads[ids.get(x["target"], x["target"])].status = "PAUSED"
            else:
                last = w._add(b, x["adset"], x["angle"], x["format"], "", "")
                ids[x["target"]] = last.id
                last.quality = math.exp(
                    rng(seed, k, "q", int(x["target"][-2:])).gauss(0, 0.13)
                )  # same luck as in the saved run
        while last and count(N, n) + extra < count(M, n):
            w._add(b, last.adset, last.angle, last.fmt, "", "").quality = 1.0
            extra += 1
        w.step()
    return sum(l["expected_ads"] for l in b.ledger[WARMUP:]), extra


def client(seed, k, M, N, O):
    s = lambda r: sum(l["expected_ads"] for l in r["ledger"][k])
    mm, bm = replay(seed, k, M, M)
    nn, bn = replay(seed, k, N, N)
    assert max(abs(mm - s(M)), abs(nn - s(N))) < 1500, (
        seed,
        k,
        mm - s(M),
        nn - s(N),
    )  # the replay must reproduce the saved run
    mn, nm = (
        replay(seed, k, M, N)[0],
        replay(seed, k, N, M)[0],
    )  # memory's budgets with the other's ads, and the reverse
    out = dict(
        seed=seed,
        client=k,
        gain=mm - nn,
        budgets=((mn - nn) + (mm - nm)) / 2,
        ads=((nm - nn) + (mm - mn)) / 2,
        refresh=refreshed(seed, k, N, M),
        oracle=s(O),
        mem=mm,
        off=nn,
        cap=bm.cfg["cap"] * 84,
    )
    for tag, r, b in (("m", M, bm), ("n", N, bn)):
        live = [l for l in b.ledger if l["week"] >= WARMUP]
        new = [a for a in b.ads.values() if a.born >= WARMUP]
        pros = [a for a in b.ads.values() if a.adset != "retarget"]
        sp = {a.id: sum(x["spend"] for x in b.stats if x["id"] == a.id and x["week"] >= WARMUP) for a in pros}
        best = max(t["ctr"] * t["cvr"] for t in b.truth["angle"].values()) * max(b.truth["fmt"].values())
        by = {}
        for x in b.stats:
            if x["week"] >= WARMUP:
                by[x["set"]] = by.get(x["set"], 0) + x["spend"]
        out[tag] = dict(
            strength=sum(strength(b, a) * sp[a.id] for a in pros) / (sum(sp.values()) or 1) / best,
            new=len(new),
            spend=sum(l["spend"] for l in live),
            fee=sum(l["creative"] for l in live),
            store=sum(l["orders"] for l in live) / 12,
            combos=len({(a.angle, a.fmt) for a in new}),
            sets={q: v / sum(by.values()) for q, v in by.items()},
            ordersseen=sum(
                h["view"]["sets"][q]["last_week"]["orders"] for h in r["history"][k] for q in h["view"]["sets"]
            )
            / 12,
        )
    return out


def world(item):
    s, (a, b) = item
    M, N, O = load(a, "memory"), load(b, "no_memory"), load(a, "oracle")
    return [client(s, k, M, N, O) for k in M["brands"]]


def rows():
    with ProcessPoolExecutor(3) as ex:
        return [r for w in ex.map(world, RUNS.items()) for r in w]


if __name__ == "__main__":
    R = rows()
    L = 1e5
    print(
        "₹ lakh       gain = budgets + ads | share of best possible: mem off | ad strength mem off | new ads mem off | tracked orders/wk | spend share of cap mem off"
    )
    for r in sorted(R, key=lambda r: (r["client"], r["seed"])):
        m, n = r["m"], r["n"]
        print(
            f"{r['seed']:3d} {r['client']:8s} {r['gain'] / L:+5.1f} = {r['budgets'] / L:+5.1f} {r['ads'] / L:+5.1f} | {r['mem'] / r['oracle']:.2f} {r['off'] / r['oracle']:.2f} | {m['strength']:.2f} {n['strength']:.2f} | {m['new']:2d} {n['new']:2d} | {n['ordersseen']:4.0f} | {m['spend'] / r['cap']:.2f} {n['spend'] / r['cap']:.2f} | best {r['oracle'] / r['cap']:.2f} | off with {r['refresh'][1]} extra re-cuts {(r['refresh'][0] - r['off']) / L:+.1f}"
        )
    U = [r for r in R if r["seed"] != 1]
    for k in ("nirvaah", "tapri", "loomkin"):
        q = [r for r in U if r["client"] == k]
        avg = lambda f: sum(map(f, q)) / len(q)
        print(
            f"{k:8s} five unseen worlds: gain ₹{avg(lambda r: r['gain']) / L:+.2f} lakh (budgets {avg(lambda r: r['budgets']) / L:+.2f}, ads {avg(lambda r: r['ads']) / L:+.2f}), per ₹100 of cap {avg(lambda r: 100 * r['gain'] / r['cap']):+.1f}, best possible per ₹100 {avg(lambda r: 100 * r['oracle'] / r['cap']):.0f}, off earns {avg(lambda r: 100 * r['off'] / r['cap']):.0f}, tracked orders/wk {avg(lambda r: r['n']['ordersseen']):.0f}, ad fees as share of spend {avg(lambda r: r['m']['fee'] / r['m']['spend']):.1%} v {avg(lambda r: r['n']['fee'] / r['n']['spend']):.1%}"
        )
        for t in "mn":
            print(
                "    ",
                {"m": "memory", "n": "off"}[t],
                {
                    s: round(avg(lambda r: r[t]["sets"].get(s, 0)), 2)
                    for s in ("metro", "tier23", "retarget", "brand_search", "nonbrand", "pmax")
                },
                "combos",
                round(avg(lambda r: r[t]["combos"]), 1),
            )
    for t in ("gain", "budgets", "ads"):
        v = [r[t] / L for r in U]
        print(
            f"all 15 unseen clients, {t}: total {sum(v):+.1f}, ahead for {sum(x > 0 for x in v)}, from {min(v):+.1f} to {max(v):+.1f}"
        )
    T = [r for r in U if r["client"] == "tapri"]
    print(
        f"tapri total {sum(r['gain'] for r in T) / L:+.1f}, of which worlds 31 and 32 {sum(r['gain'] for r in T if r['seed'] in (31, 32)) / L:+.1f}; extra re-cuts would have recovered {sum(r['refresh'][0] - r['off'] for r in T) / L:+.1f}"
    )
    print(
        "share of budget cap spent: memory %.2f, off %.2f"
        % tuple(sum(r[t]["spend"] for r in U) / sum(r["cap"] for r in U) for t in "mn")
    )

    def rank(v):
        o = sorted(range(len(v)), key=v.__getitem__)
        z = [0] * len(v)
        [z.__setitem__(j, i) for i, j in enumerate(o)]
        return z

    def rho(x, y):
        x, y = rank(x), rank(y)
        n = len(x)
        return 1 - 6 * sum((a - b) ** 2 for a, b in zip(x, y)) / (n * (n * n - 1))

    G = [r["mem"] / r["oracle"] - r["off"] / r["oracle"] for r in U]
    C = [r["gain"] / r["cap"] for r in U]
    for nm, f in (
        ("tracked orders a week", lambda r: r["n"]["ordersseen"]),
        ("budget cap", lambda r: r["cap"]),
        ("best possible profit per rupee of cap", lambda r: r["oracle"] / r["cap"]),
        ("improvement in ad strength", lambda r: r["m"]["strength"] - r["n"]["strength"]),
    ):
        print(
            f"rank correlation with {nm}: gain as share {rho([f(r) for r in U], G):+.2f}, gain per rupee of cap {rho([f(r) for r in U], C):+.2f}"
        )
