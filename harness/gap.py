"""What separates the current harness from the truth-seeing buyer? Replays only, no model calls. python3 -m harness.gap"""

from concurrent.futures import ProcessPoolExecutor
from .explain import replay, load

RUNS = {
    11: "unseen11",
    12: "unseen12",
    31: "trial31",
    32: "trial32",
    33: "trial33",
    34: "trial34",
    35: "trial35",
    36: "trial36",
}
RULES = ("explore_rule", "profit_rule", "roas_rule", "hold", "wind_down")


def world(item):
    s, n = item
    M, O, out = load(n, "memory"), load(n, "oracle"), []
    for k in M["brands"]:
        mm, oo, om, mo = (replay(s, k, b, a)[0] for b, a in ((M, M), (O, O), (O, M), (M, O)))  # budgets from, ads from
        wk = lambda r: [l["expected_ads"] for l in r["ledger"][k]]
        out.append(
            dict(
                seed=s,
                client=k,
                mem=mm,
                oracle=oo,
                budgets=((om - mm) + (oo - mo)) / 2,
                ads=((mo - mm) + (oo - om)) / 2,
                m=wk(M),
                o=wk(O),
                rules={a: sum(l["expected_ads"] for l in load(n, a)["ledger"][k]) for a in RULES},
            )
        )
    return out


if __name__ == "__main__":
    with ProcessPoolExecutor(3) as ex:
        R = [r for w in ex.map(world, RUNS.items()) for r in w]
    L = 1e5
    gap = sum(r["oracle"] - r["mem"] for r in R)
    print(
        f"{len(R)} clients in {len(RUNS)} unseen worlds, ₹ lakh: harness {sum(r['mem'] for r in R) / L:.1f}, truth-seeing buyer {sum(r['oracle'] for r in R) / L:.1f}, gap {gap / L:.1f}"
    )
    print(f"gap from ads {sum(r['ads'] for r in R) / gap:.0%}, from budgets {sum(r['budgets'] for r in R) / gap:.0%}")
    for a, b in ((0, 4), (4, 8), (8, 12)):
        m, o = (sum(sum(r[q][a:b]) for r in R) for q in "mo")
        print(f"weeks {a + 1}-{b}: harness earns {m / o:.0%} of the best possible, {(o - m) / gap:.0%} of the gap")
    for a in RULES:
        print(
            f"{a:12s} earns {sum(r['rules'][a] for r in R) / L:6.1f}, harness ahead in {sum(r['mem'] > r['rules'][a] for r in R)} of {len(R)}"
        )
    print(
        f"ahead of the best of the five rules, picked after the fact for each brand: {sum(r['mem'] > max(r['rules'].values()) for r in R)} of {len(R)}"
    )
