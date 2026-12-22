"""The weekly loop: sense, work out true profit, decide, check, approve, act, wait a week, repeat."""

import json, pathlib
from concurrent.futures import ThreadPoolExecutor
from world.sim import World, WARMUP
from world.connectors import Client, Approver
from . import truth, guardrails, policies


def act(client, view, plan, copies=None):
    done = []
    for s, v in plan["budgets"].items():
        old = view["sets"][s]["daily_budget"]
        if view["sets"][s]["kind"] == "meta":
            client.meta_update_adset(s, daily_budget=round(v * 100))
        else:
            client.google_mutate(s, amountMicros=round(v * 1e6))
        if abs(v - old) > 1:
            done.append(dict(kind="budget", target=s, frm=round(old), to=round(v)))
    for s, st in plan["set_status"].items():
        if st == view["sets"][s]["status"]:
            continue
        (client.meta_update_adset if view["sets"][s]["kind"] == "meta" else client.google_mutate)(s, status=st)
        done.append(dict(kind="status", target=s, to=st))
    for i in plan["pause_ads"]:
        client.meta_update_ad(i, "PAUSED")
        done.append(dict(kind="pause_ad", target=i))
    for n, a in enumerate(plan["new_ads"]):
        body = (copies or {}).get(n, a["angle"])
        i = client.meta_create_ad(a["adset"], f"{a['angle']} | {a['format']}", body, a["angle"], a["format"])[
            "id"
        ]  # created paused
        client.meta_update_ad(i, "ACTIVE")
        a["id"] = i
        done.append(dict(kind="new_ad", target=i, adset=a["adset"], angle=a["angle"], format=a["format"]))
    return done


def run(arm, seed, brands=None, weeks=12, brain=None, legacy_tags=None, log=print):
    """Run one arm in its own copy of the world. `brain` is the model-driven agent, or None for a rule."""
    world = World(seed, brands)
    keys = list(world.brands)
    clients = {k: Client(world, k) for k in keys}
    appr = Approver(world)
    tags = {
        k: dict((legacy_tags or {}).get(k) or {i: a.angle for i, a in world.brands[k].ads.items()}) for k in keys
    }  # rules get perfect tags
    rejected = {k: set() for k in keys}
    approvals = {k: [] for k in keys}
    hist = {k: [] for k in keys}

    def one(k):
        w = world.week
        view = truth.analyse(clients[k], w)
        ctx = dict(
            week=w - WARMUP,
            weeks_left=weeks - (w - WARMUP),
            tags=tags[k],
            rejected=rejected[k],
            key=k,
            world=world if arm == "oracle" else None,
            approvals=[a for a in approvals[k] if a["week"] >= w - WARMUP - 4],
            done=[dict(week=h["week"], done=h["done"]) for h in hist[k][-3:]],
        )
        raw = brain.decide(k, view, ctx) if brain else policies.RULES[arm](view, ctx)
        plan, notes = guardrails.check(raw, view)
        keep = []
        for a in plan["new_ads"]:
            ok, why = appr.review(k, a)
            approvals[k].append(dict(week=w - WARMUP, ad=f"{a['angle']} / {a['format']}", ok=ok, why=why))
            if ok:
                keep.append(a)
            else:
                rejected[k].add(a["format"] if "video" in why else a["angle"])
        plan["new_ads"] = keep
        copies = brain.write(k, view, ctx, raw, plan) if brain else {}
        done = act(clients[k], view, plan, copies)
        for a in plan["new_ads"]:
            tags[k][a["id"]] = a["angle"]
        if brain:
            brain.after_action(k, view, ctx, raw, plan)
        hist[k].append(
            dict(
                week=w - WARMUP,
                view=view,
                angles=truth.angle_table(view, tags[k]),
                raw=raw,
                notes=notes,
                done=done,
                approvals=[a for a in approvals[k] if a["week"] == w - WARMUP],
                extra=brain.extra(k) if brain else {},
            )
        )

    for n in range(weeks):
        if brain:
            with ThreadPoolExecutor(3) as ex:
                list(ex.map(one, keys))
            brain.end_of_week(n)
        else:
            for k in keys:
                one(k)
        world.step()
        if brain:
            log(f"{arm} seed {seed}: week {n + 1}/{weeks} done, ${brain.llm.spent:.2f} so far")
    ledger = {
        k: [l | {"week": l["week"] - WARMUP} for l in world.brands[k].ledger if l["week"] >= WARMUP] for k in keys
    }
    return dict(
        arm=arm,
        seed=seed,
        weeks=weeks,
        brands=keys,
        names={k: world.brands[k].cfg["name"] for k in keys},
        history=hist,
        ledger=ledger,
        tags=tags,
        hidden={k: dict(angle=world.brands[k].truth["angle"], fmt=world.brands[k].truth["fmt"]) for k in keys},
    )


def totals(res):
    """expected = profit from ads with the luck removed. realised = whole-store profit including luck."""
    return {
        k: dict(
            expected=sum(l["expected_ads"] for l in v),
            realised=sum(l["realised"] for l in v),
            spend=sum(l["spend"] for l in v),
        )
        for k, v in res["ledger"].items()
    }


def save(res, path):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, default=list))
