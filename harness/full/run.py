"""The complete weekly loop, in simulation. python3 -m harness.full.run --seed 41 --brain
Monday 06:00 import and checks, 07:00 decide, 09:00 ask the client, Tuesday 10:00 act, then a watch every day."""

import argparse, copy, json, pathlib, shutil, time
from concurrent.futures import ThreadPoolExecutor
from harness import truth, guardrails, policies, loop
from world.sim import World, WARMUP
from world.connectors import Client, Approver, ApiError
from world.messy import MessyClient, Person, Crash, FACTS
from . import ops

ROOT = pathlib.Path(__file__).resolve().parents[2]


def tested_rule(view, ctx):
    """The free profit rule, reading tested profit where a controlled test has finished."""
    v = copy.deepcopy(view)
    off = []
    for s, x in v["sets"].items():
        if x.get("tested_ppr") is None:
            continue
        x["profit_per_rupee"] = x["tested_ppr"]
        if x["tested_ppr"] < -0.1 and x["status"] == "ACTIVE":
            off.append(dict(target=s, status="PAUSED"))
    return policies.profit_rule(v, ctx) | dict(set_status=off)


def run(seed, folder, brands=None, weeks=12, brain=None, tags=None, protect=True, tests=True, faults=True, log=print):
    folder = pathlib.Path(folder)
    shutil.rmtree(folder / "journal", ignore_errors=True)
    world = World(seed, brands)
    keys = list(world.brands)
    cl = {k: MessyClient(world, k, faults) for k in keys}
    person, old_appr = Person(world), Approver(world)
    tags = {k: dict((tags or {}).get(k) or {i: a.angle for i, a in world.brands[k].ads.items()}) for k in keys}
    rejected = {k: set() for k in keys}
    st = {
        k: dict(approvals=[], done=[], lift=dict(done={}, running=None), ads={}, opinions=[], expected=None, hist=[])
        for k in keys
    }

    def one(k):
        c, s, w = cl[k], st[k], world.week
        n = w - WARMUP
        ev = []
        say = lambda when, layer, text, level="ok": ev.append(dict(when=when, layer=layer, text=text, level=level))
        src, checks, hold = c, [], False
        if protect:
            running = [
                x
                for x, v in (s["expected"] or ops.snapshot(c))["sets"].items()
                if v["status"] == "ACTIVE" and x in ("metro", "tier23", "retarget")
            ]
            src, checks, hold = ops.check_data(c, w, running)
        for x in checks:
            say("Mon 06:00", "Data check", f"{x['what']} {x['did']}".strip(), x["level"])
        view = truth.analyse(src, w)
        news = ops.run_tests(c, view, s["lift"], weeks - n) if tests else []
        for x in news:
            say("Mon 06:30", "Controlled test", x)
        for i, a in view["ads"].items():
            if a["spend"] and a["age_weeks"] <= 4 and a["adset"] != "retarget":
                s["ads"][i] = dict(ppr=a["profit_per_rupee"], angle=tags[k].get(i, "?"), format=a["format"])
        ctx = dict(
            week=n,
            weeks_left=weeks - n,
            tags=tags[k],
            rejected=rejected[k],
            key=k,
            world=None,
            approvals=[
                dict(week=a["week"], ad=a["what"], ok=a["ok"], why=a["why"])
                for a in s["approvals"]
                if a["week"] >= n - 4
            ],
            done=s["done"][-3:],
            checks=[x for x in checks if x["level"] != "ok"],
            tests=s["lift"],
            facts=FACTS[k],
        )
        raw = (
            {}
            if hold
            else brain.decide(k, view, ctx)
            if brain
            else (tested_rule if tests else policies.profit_rule)(view, ctx)
        )
        say(
            "Mon 07:00",
            "Decide",
            raw.get("diagnosis", "No changes while the data is incomplete." if hold else "Rule-based plan."),
        )
        plan, notes = guardrails.check(raw, view)
        lock = s["lift"]["running"]
        if lock:
            if plan["budgets"].pop(lock, None) not in (None, view["sets"][lock]["daily_budget"]) or plan[
                "set_status"
            ].pop(lock, None):
                notes.append(f"{view['sets'][lock]['name']} is being tested, so its settings stay fixed")
        for x in notes:
            say("Mon 07:10", "Limits", x, "fixed")
        for a in plan["new_ads"]:
            a["rule_score"] = ops.rule_score(s["ads"], a)
        made = brain.write(k, view, ctx, raw, plan) if brain and not hold else {}
        held = {i: x["held"] for i, x in made.items() if x.get("held")}
        copies = {i: x["text"] for i, x in made.items()}
        for i, x in made.items():
            say(
                "Mon 08:00",
                "Claims check",
                f"Ad {i + 1}: "
                + (x["held"] if x.get("held") else "passed" + (" after a rewrite" if x["tries"] > 1 else "") + "."),
                "stop" if x.get("held") else "fixed" if x["tries"] > 1 else "ok",
            )
        asked = [dict(a) for a in plan["new_ads"]]
        if protect:
            appr = ops.approve(person, k, view, plan, held)
        else:
            appr, keep = [], []
            for a in plan["new_ads"]:
                ok, why = old_appr.review(k, a)
                appr.append(
                    dict(
                        kind="ad",
                        what=f"{a['angle']} / {a['format']}",
                        ok=ok,
                        why=why,
                        how="same day",
                        angle=a["angle"],
                        format=a["format"],
                    )
                )
                keep += [a] if ok else []
            plan["new_ads"] = keep
        s["approvals"] += [dict(a, week=n) for a in appr]
        for a in appr:
            say(
                "Mon 09:00",
                "Approval",
                f"{a['what']}: "
                + ("approved" if a["ok"] else "not approved. " + a["why"])
                + ("" if a["how"] in ("same day", "not sent") else f" ({a['how']})"),
                "ok" if a["ok"] else "fixed",
            )
            if not a["ok"] and a["why"].startswith(("Founder", "Client")) and a["kind"] == "ad":
                bad = world.brands[k].cfg["rejects"][0]
                rejected[k].add(a["format" if bad == "format" else "angle"])
        # approved ads keep the wording that was approved, whatever was dropped before them
        copies = {
            j: copies.get(
                next(
                    (
                        i
                        for i, b in enumerate(asked)
                        if b["angle"] == a["angle"] and b["format"] == a["format"] and b["adset"] == a["adset"]
                    ),
                    j,
                ),
                a["angle"],
            )
            for j, a in enumerate(plan["new_ads"])
        }
        if protect:
            path, extra = folder / "journal" / f"{k}.json", []
            J = ops.Journal(path)
            try:
                ops.act(c, view, plan, copies, n, J, extra)
            except Crash:
                say(
                    "Tue 10:01",
                    "Schedule",
                    "The harness stopped halfway. It restarted, read its journal and finished only what was left.",
                    "fixed",
                )
                J = ops.Journal(path)
                ops.act(c, view, plan, copies, n, J, extra)
            for x in extra:
                say("Tue 10:00", "Act and verify", x, "fixed")
            rows = [r for r in J.rows if r["week"] == n]
            s["expected"] = ops.snapshot(c)
            c.outside_edits()
            for x in ops.watch(c, s["expected"], view["facts"]["daily_budget_cap"], view):
                say("Tue 18:00", "Daily watch", f"{x['what']} {x['did']}", x["level"])
        else:
            rows = []
            try:
                naive(c, view, plan, copies, rows)
            except Crash:
                pass
            c.outside_edits()
        done = [
            dict(kind="budget", target=r["target"], frm=round(r["before"]), to=round(r["to"]))
            if r["kind"] == "budget"
            else dict(
                kind="new_ad",
                target=r["target"],
                **{
                    q: next(a for a in plan["new_ads"] if a.get("id") == r["target"])[q]
                    for q in ("adset", "angle", "format")
                },
            )
            if r["kind"] == "new_ad"
            else dict(kind=r["kind"], target=r["target"], to=r["to"])
            for r in rows
        ]
        say(
            "Tue 10:05",
            "Act and verify",
            f"{len(done)} change{'s' if len(done) != 1 else ''} made and read back." if done else "No changes to make.",
        )
        for a in plan["new_ads"]:
            if a.get("id"):
                tags[k][a["id"]] = a["angle"]
                s["opinions"].append(dict(ad=a["id"], week=n, rule=a["rule_score"], ai=a.get("prediction")))
        plan["new_ads"] = [a for a in plan["new_ads"] if a.get("id")]
        if brain:
            brain.after_action(k, view, ctx, raw, plan)
        s["done"].append(dict(week=n, done=done))
        order = ["Mon", "Tue"]
        s["hist"].append(
            dict(
                week=n,
                view=view,
                raw=raw,
                asked=asked,
                approvals=appr,
                done=done,
                events=sorted(ev, key=lambda e: (order.index(e["when"][:3]), e["when"][4:])),
                made=made,
                tests=copy.deepcopy(s["lift"]),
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
        for k in keys:
            cl[k].before_week()
        world.step()
        if brain:
            log(f"week {n + 1}/{weeks} done, ${brain.llm.spent:.2f} so far")
    led = {k: [l | dict(week=l["week"] - WARMUP) for l in world.brands[k].ledger if l["week"] >= WARMUP] for k in keys}
    ops_ = {k: [dict(o, actual=st[k]["ads"].get(o["ad"], {}).get("ppr")) for o in st[k]["opinions"]] for k in keys}
    return dict(
        seed=seed,
        weeks=weeks,
        brands=keys,
        names={k: world.brands[k].cfg["name"] for k in keys},
        history={k: st[k]["hist"] for k in keys},
        ledger=led,
        test_cost={k: cl[k].lift_cost for k in keys},
        opinions=ops_,
        faults={k: {f: w - WARMUP for f, w in cl[k].plan.items()} for k in keys},
        truth_caused={g: x["incr"] for g, x in __import__("world.sim", fromlist=["GOOGLE"]).GOOGLE.items()}
        | {"retarget": 0.35},
    )


def naive(c, view, plan, copies, rows):
    """What version 1 does: send each change once and believe the answer."""
    for s in ops.steps(plan, view):
        kinds = {x: v["kind"] for x, v in view["sets"].items()}
        t = s["target"]
        try:
            if s["kind"] in ("budget", "status"):
                ops.write_set(c, t, kinds, **{s["kind"]: s["to"]})
                before = view["sets"][t]["daily_budget"]
            elif s["kind"] == "pause_ad":
                c.meta_update_ad(t, "PAUSED")
                before = "ACTIVE"
            else:
                a = s["ad"]
                a["id"] = t = c.meta_create_ad(a["adset"], a["angle"], copies.get(s["n"], ""), a["angle"], a["format"])[
                    "id"
                ]
                c.meta_update_ad(t, "ACTIVE")
                before = "none"
            rows.append(dict(kind=s["kind"], target=t, before=before, to=s["to"]))
        except ApiError:
            continue


def score(r):
    return {k: sum(l["expected_ads"] for l in v) - r["test_cost"][k] for k, v in r["ledger"].items()}


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--seed", type=int, default=41)
    a.add_argument("--brain", action="store_true")
    a.add_argument("--cap", type=float, default=8)
    a.add_argument("--weeks", type=int, default=12)
    a.add_argument("--name", default="")
    z = a.parse_args()
    t = time.time()
    out = ROOT / "runs" / (z.name or f"complete{z.seed}")
    out.mkdir(parents=True, exist_ok=True)
    brain = tags = None
    if z.brain:
        from harness.llm import LLM
        from harness.agent import tag_legacy
        from .brain import FullBrain

        w = World(z.seed)
        tags = tag_legacy(LLM(out / "tag_ledger.jsonl", 1), {k: Client(w, k) for k in w.brands})
        brain = FullBrain(LLM(out / "ledger.jsonl", z.cap), out / "files")
    r = run(z.seed, out, weeks=z.weeks, brain=brain, tags=tags, log=lambda *x: print(*x, flush=True))
    r["rules"] = {}
    for n in ("profit_rule", "hold", "oracle"):
        r["rules"][n] = {k: v["expected"] for k, v in loop.totals(loop.run(n, z.seed, weeks=z.weeks)).items()}
    (out / "complete.json").write_text(json.dumps(r, default=list, ensure_ascii=False))
    print(
        "complete",
        {k: round(v) for k, v in score(r).items()},
        round(sum(score(r).values())),
        "| no faults, for scale:",
        {n: round(sum(v.values())) for n, v in r["rules"].items()},
        f"{time.time() - t:.0f}s",
    )
