"""Facts-only ad memory against the current memory, by the rules in docs/trial-plan-2.md. python3 -m harness.verdict2"""

import json
from .verdict import verdict
from .explain import replay, load

SEEDS = (34, 35, 36)
L = 1e5

if __name__ == "__main__":
    W, rows = {}, []
    for s in SEEDS:
        F, M, O, P = (load(f"trial{s}", a) for a in ("facts", "memory", "oracle", "profit_rule"))
        W[s] = {}
        for k in O["brands"]:
            t = lambda r: sum(l["expected_ads"] for l in r["ledger"][k])
            W[s][k] = (t(F) / t(O), t(M) / t(O), t(P) / t(O))
            ff, mm, fm, mf = (replay(s, k, b, a)[0] for b, a in ((F, F), (M, M), (F, M), (M, F)))
            assert abs(ff - t(F)) < 1500 and abs(mm - t(M)) < 1500
            b, a = ((fm - mm) + (ff - mf)) / 2, ((mf - mm) + (ff - fm)) / 2
            rows.append((s, k, t(F), t(M), b, a))
            print(
                f"world {s} {k:8s} share: facts {W[s][k][0]:.2f} current {W[s][k][1]:.2f} rule {W[s][k][2]:.2f} | ₹ lakh facts {t(F) / L:5.1f} current {t(M) / L:5.1f} | difference {(t(F) - t(M)) / L:+.1f} = budgets {b / L:+.1f}, ads {a / L:+.1f}"
            )
        tot = lambda a: sum(l["expected_ads"] for v in load(f"trial{s}", a)["ledger"].values() for l in v) / L
        print(
            f"world {s} totals: "
            + ", ".join(f"{a} {tot(a):.1f}" for a in ("facts", "memory", "profit_rule", "roas_rule", "hold", "oracle"))
        )
    x = verdict(W)
    print(
        f"share facts {x['memory']:.3f}, current {x['off']:.3f}; difference {x['effect']:+.3f}, 90% interval {x['low']:+.3f} to {x['high']:+.3f}; ahead for {x['wins']} of {x['clients']}"
    )
    print(
        "DECISION:",
        "adopt" if x["low"] > 0 else "not adopted, promising but unproven" if x["effect"] > 0 else "rejected",
    )
    print(
        f"₹ lakh total: facts {sum(r[2] for r in rows) / L:.1f}, current {sum(r[3] for r in rows) / L:.1f}; from budgets {sum(r[4] for r in rows) / L:+.1f}, from ads {sum(r[5] for r in rows) / L:+.1f}; ads range {min(r[5] for r in rows) / L:+.1f} to {max(r[5] for r in rows) / L:+.1f}"
    )
