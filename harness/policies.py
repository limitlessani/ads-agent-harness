"""Baselines without a language model. They get the same data, guardrails, approver and two new ads a week."""

from .guardrails import ANGLES, FORMATS

EXPLORE_WEEKS, GROW_FROM = 3, 1


def hold(view, ctx):
    return {}


def wind_down(view, ctx):
    """Sanity check: is simply spending less the winning move?"""
    return dict(budget_moves=[dict(target=s, daily_budget=0) for s in view["sets"]])


def _rule(view, ctx, metric, up, down):
    """Common-sense buyer: move money towards the better metric, pause losers, relaunch the best angle while trying new ones."""
    sets, moves = view["sets"], []
    for s, v in sets.items():
        m = v[metric]
        if m is None or v["status"] != "ACTIVE":
            continue
        k = 1.15 if m > up else 0.85 if m < down else 1
        if k != 1:
            moves.append(dict(target=s, daily_budget=v["daily_budget"] * k))
    ads = view["ads"]
    ok = [i for i, a in ads.items() if a["status"] == "ACTIVE" and a[metric] is not None]
    pause = [i for i in ok if ads[i][metric] < down and ads[i]["age_weeks"] >= 2]
    g = {}
    for i in ads:
        a = ads[i]
        if a["adset"] != "retarget" and a["spend"]:
            x = g.setdefault(ctx["tags"].get(i), [0, 0])
            x[0] += a["spend"]
            x[1] += a["spend"] * a[metric]
    allowed = [a for a in ANGLES if a not in ctx["rejected"]]
    fm = [f for f in FORMATS if f not in ctx["rejected"]]
    best = max((a for a in allowed if a in g), key=lambda a: g[a][1] / g[a][0], default=allowed[0])
    w = ctx["week"]
    return dict(
        budget_moves=moves,
        pause_ads=pause,
        new_ads=[
            dict(adset="metro", angle=best, format=fm[w % len(fm)]),
            dict(adset="tier23", angle=allowed[w % len(allowed)], format=fm[(w + 1) % len(fm)]),
        ],
    )


def roas_rule(view, ctx):
    return _rule(view, ctx, "platform_roas", 3.2, 2.2)


def profit_rule(view, ctx):
    return _rule(view, ctx, "profit_per_rupee", 0.10, -0.05)


def explore_rule(view, ctx):
    """The strongest simple rule: test different ads for three weeks, then keep relaunching the best angle in the best format.

    It cuts retargeting and brand search, because those buyers would mostly have bought anyway, and grows what makes a profit.
    Its settings were picked on markets 1 to 5 only.
    """
    week, ads, moves = ctx["week"], view["ads"], []
    for name, s in view["sets"].items():
        if name in ("retarget", "brand_search") or week < GROW_FROM:
            moves.append(dict(target=name, daily_budget=s["daily_budget"] * 0.7))
        elif week >= GROW_FROM + 2 and name in ("metro", "tier23", "nonbrand") and (s["profit_per_rupee"] or 0) > 0.25:
            moves.append(dict(target=name, daily_budget=s["daily_budget"] * 1.15))

    angles = [a for a in ANGLES if a not in ctx["rejected"]]
    formats = [f for f in FORMATS if f not in ctx["rejected"]]

    def best(options, key_of):
        """The option with the highest profit per rupee so far, across every ad outside retargeting."""
        spend, profit = {}, {}
        for ad_id, ad in ads.items():
            if ad["adset"] != "retarget" and ad["spend"]:
                key = key_of(ad_id, ad)
                spend[key] = spend.get(key, 0) + ad["spend"]
                profit[key] = profit.get(key, 0) + ad["profit"]
        return max((o for o in options if o in spend), key=lambda o: profit[o] / spend[o], default=options[0])

    new = []
    if week < EXPLORE_WEEKS:
        for i, adset in enumerate(("metro", "tier23")):
            new.append(
                dict(adset=adset, angle=angles[(2 * week + i) % len(angles)], format=formats[(week + i) % len(formats)])
            )
    elif ctx["weeks_left"] > 2:
        angle, fmt = best(angles, lambda i, ad: ctx["tags"].get(i)), best(formats, lambda i, ad: ad["format"])
        new = [dict(adset=adset, angle=angle, format=fmt) for adset in ("metro", "tier23")]

    losing = [
        i
        for i, ad in ads.items()
        if ad["status"] == "ACTIVE"
        and ad["age_weeks"] >= 2
        and ad["profit_per_rupee"] is not None
        and ad["profit_per_rupee"] < 0
    ]
    return dict(budget_moves=moves, pause_ads=losing, new_ads=new)


def oracle(view, ctx):
    """Cheats: reads the hidden truth. Shows roughly how much was there to win. One week ahead only."""
    import math
    from world import sim

    w, b, t = ctx["world"], ctx["world"].brands[ctx["key"]], ctx["world"].week
    ev = lambda **k: w.expected_profit(b, t, **k)
    kind, bad, _ = b.cfg["rejects"]
    new = []
    ads = list(b.ads.values())
    for _ in range(2):
        best = max(
            (
                (ev(ads=ads + [sim.Ad("x", s, a, f, "", "", 1.0, t)]), s, a, f)
                for s in sim.ADSETS
                for a in ANGLES
                for f in FORMATS
                if bad not in (a, f)
            ),
            key=lambda x: x[0],
        )
        if best[0] - ev(ads=ads) < sim.AD_COST / 3:
            break
        ads = ads + [sim.Ad("x", best[1], best[2], best[3], "", "", 1.0, t)]
        new.append(dict(adset=best[1], angle=best[2], format=best[3]))
    pause = []
    for a in list(ads):
        rest = [x for x in ads if x is not a]
        if (
            a.id != "x"
            and a.status == "ACTIVE"
            and any(x.adset == a.adset and x.status == "ACTIVE" for x in rest)
            and ev(ads=rest) > ev(ads=ads)
        ):
            ads = rest
            pause.append(a.id)
    bud = dict(b.budgets)
    for _ in range(2):
        for s in bud:
            cand = [b.budgets[s] * k for k in (0.7, 0.85, 1, 1.15, 1.3)]
            bud[s] = max(
                (c for c in cand if sum(bud.values()) - bud[s] + c <= b.cfg["cap"] or c <= b.budgets[s]),
                key=lambda c: ev(ads=ads, budgets=bud | {s: c}),
            )
    return dict(budget_moves=[dict(target=s, daily_budget=v) for s, v in bud.items()], pause_ads=pause, new_ads=new)


RULES = dict(
    hold=hold,
    wind_down=wind_down,
    roas_rule=roas_rule,
    profit_rule=profit_rule,
    explore_rule=explore_rule,
    oracle=oracle,
)
