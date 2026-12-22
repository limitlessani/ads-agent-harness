"""Does memory help? Shares of the truth-seeing buyer's profit, with a 90% interval from resampling worlds, then clients.
python3 -m harness.verdict"""

import json, random

TRIAL = {31: ("trial31", "trial31_off"), 32: ("trial32", "trial32_off"), 33: ("trial33", "trial33_off")}
EARLIER = {11: ("unseen11", "unseen11"), 12: ("unseen12", "unseen12")}


def shares(pair):
    g = lambda run, arm: json.load(open(f"runs/{run}/{arm}.json"))
    m, o, t, p = g(pair[0], "memory"), g(pair[1], "no_memory"), g(pair[0], "oracle"), g(pair[0], "profit_rule")
    s = lambda r, k: sum(l["expected_ads"] for l in r["ledger"][k])
    return {k: tuple(s(x, k) / s(t, k) for x in (m, o, p)) for k in t["brands"]}


def verdict(W, n=20000):
    D = [[v[0] - v[1] for v in w.values()] for w in W.values()]
    r = random.Random(0)
    flat = [x for w in D for x in w]
    boot = sorted(
        sum(q) / len(q) for q in ([x for w in r.choices(D, k=len(D)) for x in r.choices(w, k=len(w))] for _ in range(n))
    )
    al = [v for w in W.values() for v in w.values()]
    return dict(
        memory=sum(v[0] for v in al) / len(al),
        off=sum(v[1] for v in al) / len(al),
        effect=sum(flat) / len(flat),
        low=boot[int(0.05 * n)],
        high=boot[int(0.95 * n)],
        wins=sum(x > 0 for x in flat),
        clients=len(flat),
    )


if __name__ == "__main__":
    A = {w: shares(p) for w, p in TRIAL.items()}
    B = {w: shares(p) for w, p in EARLIER.items()}
    for w, v in (B | A).items():
        for k, (m, o, p) in v.items():
            print(f"world {w} {k:8s} memory {m:.2f}  off {o:.2f}  profit rule {p:.2f}")
    for name, W in (("New worlds 31-33 (main result)", A), ("All five unseen worlds", B | A)):
        x = verdict(W)
        al = [v for w in W.values() for v in w.values()]
        print(
            f"{name}: memory {sum(v[0] for v in al) / len(al):.2f}, off {sum(v[1] for v in al) / len(al):.2f}, rule {sum(v[2] for v in al) / len(al):.2f}; effect {x['effect']:+.3f}, 90% interval {x['low']:+.3f} to {x['high']:+.3f}; ahead for {x['wins']} of {x['clients']} clients"
        )
