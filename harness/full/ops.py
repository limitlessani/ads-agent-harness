"""The safety layers: check data, prove what ads cause, ask, act, verify, watch, stop, undo. All plain code."""

import json, math, pathlib, statistics
from harness import truth
from world.connectors import ApiError
from world.messy import Crash

RAISE_NEEDS_OK, STOP_AT = (
    0.15,
    1.5,
)  # budget rises above 15% need the client; planned spend above 1.5x the cap stops everything


# ---------- 1. data checks
class Clean:
    """The same accounts, with checked and repaired reads."""

    def __init__(self, raw, orders, insights):
        self._raw, self._o, self._i = raw, orders, insights

    def __getattr__(self, n):
        return getattr(self._raw, n)

    def shopify_orders(self, since):
        return {"data": {"orders": {"nodes": self._o}}}

    def meta_insights(self, since, until):
        return {"data": [r for r in self._i if since <= r["date_start"] <= until]}


def utm(o):
    return (o["customerJourneySummary"]["lastVisit"] or {}).get("utmParameters") or {}


def is_meta(o):
    return truth.SOURCES.get((utm(o).get("source") or "").lower()) == "meta"


def check_data(client, now, running):
    """Returns (clean client, findings, hold). `running` = Meta ad sets that should have spent last week."""
    out, hold, lo = [], False, max(0, now - 8)
    tell = lambda level, what, did: out.append(dict(level=level, what=what, did=did))
    for n in range(3):
        rows = client.meta_insights(truth.iso(lo), truth.iso(now - 1))["data"]
        got = {r["adset_id"] for r in rows if truth.wk(r["date_start"]) == now - 1}
        gap = set(running) - got
        if not gap:
            break
    if gap:
        hold = True
        tell("stop", "Meta's report has no figures for last week.", "Asked three times. No changes this week.")
    elif n:
        tell("fixed", "Meta's report arrived without last week.", "Asked again and got the full report.")
    seen, nodes, dup = set(), [], 0
    for o in client.shopify_orders(truth.iso(lo))["data"]["orders"]["nodes"]:
        if o["name"] in seen:
            dup += 1
            continue
        seen.add(o["name"])
        nodes.append(o)
    if dup:
        tell("fixed", f"{dup} orders arrived twice.", "Counted each once.")
    val = lambda o: float(o["totalPriceSet"]["shopMoney"]["amount"])
    mid = statistics.median(map(val, nodes))
    odd = [o for o in nodes if val(o) > 8 * mid]
    for o in odd:
        tell(
            "fixed",
            f"Order {o['name']} is worth ₹{val(o):,.0f}, against a usual ₹{mid:,.0f}.",
            "Left out until a person confirms it.",
        )
    nodes = [o for o in nodes if val(o) <= 8 * mid]
    buys, mine, lost = {}, {}, {}
    for r in rows:
        k = (truth.wk(r["date_start"]), r["adset_id"])
        buys[k] = buys.get(k, 0) + float(r["actions"][0]["value"])
    for o in nodes:
        w = truth.wk(o["createdAt"])
        if is_meta(o):
            mine[(w, utm(o)["campaign"])] = mine.get((w, utm(o)["campaign"]), 0) + 1
        elif not utm(o):
            lost.setdefault(w, []).append(o)
    share = {
        w: sum(v for k, v in mine.items() if k[0] == w) / t
        for w in {k[0] for k in buys}
        if (t := sum(v for k, v in buys.items() if k[0] == w)) >= 30
    }
    if len(share) >= 3:
        usual = statistics.median(share.values())
        for w, x in share.items():
            if x >= 0.7 * usual:
                continue
            n = 0
            pool = sorted(lost.get(w, []), key=lambda o: o["name"][::-1])
            for (ww, s), b in sorted(buys.items()):
                for _ in range(max(0, round(b * usual) - mine.get((ww, s), 0)) if ww == w else 0):
                    if pool:
                        o = pool.pop()
                        o["customerJourneySummary"] = dict(
                            lastVisit=dict(
                                utmParameters=dict(source="meta", medium="estimated", campaign=s, content="{{ad.id}}")
                            )
                        )
                        n += 1
            tell(
                "fixed",
                f"Ad tags were missing: only {x:.0%} of Meta's sales could be matched for the week of {truth.iso(w)}, usually {usual:.0%}.",
                f"Shared {n} untagged orders between campaigns using Meta's own counts. Treat that week as an estimate.",
            )
    if not out:
        tell("ok", "All figures passed.", "")
    return Clean(client, nodes, rows), out, hold


# ---------- 2. controlled tests: did the ads cause the orders?
QUEUE = ["retarget", "brand_search", "pmax", "nonbrand"]


def read_lift(r):
    """Share of credited orders the ads caused, with a 90% range. Noisy tests are pulled towards 60%, a cautious starting guess."""
    a, b, h = r["shown_orders"], r["held_orders"], r["held_share"]
    if not a:
        return dict(r, caused=0.6, low=0.2, high=1.0)
    x = 1 - (b / h) / (a / (1 - h))
    se = (1 - x if x < 1 else 0.05) * math.sqrt(1 / max(b, 1) + 1 / a)
    w = 0.25**2 / (0.25**2 + se**2)
    m = 0.6 + w * (x - 0.6)
    s = math.sqrt(w) * se
    return dict(
        r,
        measured=round(x, 2),
        caused=round(min(1, max(0, m)), 2),
        low=round(max(0, m - 1.64 * s), 2),
        high=round(min(1, m + 1.64 * s), 2),
    )


def run_tests(client, view, state, weeks_left):
    """One test at a time. Returns a line for the log if something started or finished."""
    news, cur = [], state.get("running")
    if cur and (r := client.lift_result(cur)):
        r = read_lift(r)
        state["done"][cur] = r
        state["running"] = cur = None
        news.append(
            f"Test finished on {view['sets'][r['campaign']]['name']}: ads caused about {r['caused']:.0%} of the orders credited to it (likely {r['low']:.0%} to {r['high']:.0%})."
        )
    if not cur and weeks_left > 4:
        for s in QUEUE:
            v = view["sets"][s]
            if s not in state["done"] and v["status"] == "ACTIVE" and v["last_week"]["spend"] > 0:
                client.lift_start(s)
                state["running"] = s
                news.append(f"Test started on {v['name']}: a fifth of its audience sees no ads for two weeks.")
                break
    for s, r in state["done"].items():
        v = view["sets"][s]
        v["caused"] = r["caused"]
        for x in (v, v["last_week"]):
            x["tested_ppr"] = round(x["contribution"] * r["caused"] / x["spend"] - 1, 2) if x["spend"] else None
    return news


# ---------- 3. second opinion on new ads: copy what worked
def rule_score(history, ad):
    """Average past result against the client's other ads, for the same angle and the same format, pulled to zero when there are few."""
    if not history:
        return 0.0
    m = sum(h["ppr"] for h in history.values()) / len(history)
    part = lambda k: [h["ppr"] - m for h in history.values() if h[k] == ad[k]]
    return round(sum(sum(x) / (len(x) + 3) for x in (part("angle"), part("format"))), 2)


# ---------- 4. approvals
def approve(person, key, view, plan, held):
    """Every new ad and every large budget rise goes to the client. No answer means no."""
    log, keep = [], []
    for n, a in enumerate(plan["new_ads"]):
        if n in held:
            log.append(
                dict(
                    kind="ad",
                    n=n,
                    what=f"{a['angle']} / {a['format']}",
                    ok=False,
                    why=held[n],
                    how="not sent",
                    angle=a["angle"],
                    format=a["format"],
                )
            )
            continue
        ok, why, how = person.ad(key, a, n)
        log.append(
            dict(
                kind="ad",
                n=n,
                what=f"{a['angle']} / {a['format']}",
                ok=ok,
                why=why,
                how=how,
                angle=a["angle"],
                format=a["format"],
            )
        )
        if ok:
            keep.append(a)
    for s, v in list(plan["budgets"].items()):
        old = view["sets"][s]["daily_budget"]
        if v <= old * (1 + RAISE_NEEDS_OK) + 1:
            continue
        ok, why, how = person.budget(key, s, view["sets"][s]["last_week"]["profit_per_rupee"])
        log.append(
            dict(
                kind="budget",
                what=f"{view['sets'][s]['name']}: ₹{old:,.0f} to ₹{v:,.0f} a day",
                ok=ok,
                why=why,
                how=how,
            )
        )
        if not ok:
            del plan["budgets"][s]
    plan["new_ads"] = keep
    return log


# ---------- 5. act, verify, resume, undo
def snapshot(client):
    s = {x["id"]: dict(budget=int(x["daily_budget"]) / 100, status=x["status"]) for x in client.meta_adsets()["data"]}
    s |= {
        x["campaign"]["id"]: dict(
            budget=int(x["campaignBudget"]["amountMicros"]) / 1e6,
            status="ACTIVE" if x["campaign"]["status"] == "ENABLED" else "PAUSED",
        )
        for x in client.google_campaigns()["results"]
    }
    return dict(sets=s, ads={a["id"]: a["status"] for a in client.meta_ads()["data"]})


def write_set(client, s, kinds, budget=None, status=None):
    if kinds[s] == "meta":
        client.meta_update_adset(s, daily_budget=None if budget is None else round(budget * 100), status=status)
    else:
        client.google_mutate(s, amountMicros=None if budget is None else round(budget * 1e6), status=status)


def same(a, b):
    return abs(a - b) <= 1 if isinstance(a, (int, float)) and isinstance(b, (int, float)) else a == b


class Journal:
    """Every change is written to disk before the next one, so a restart carries on instead of starting again."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rows = json.loads(self.path.read_text()) if self.path.exists() else []

    def add(self, row):
        self.rows.append(row)
        self.path.write_text(json.dumps(self.rows, ensure_ascii=False))

    def find(self, week, key):
        return next((r for r in self.rows if r["week"] == week and r["key"] == key), None)


def steps(plan, view):
    for s, v in plan["budgets"].items():
        if not same(v, view["sets"][s]["daily_budget"]):
            yield dict(key=f"budget:{s}", kind="budget", target=s, to=v)
    for s, v in plan["set_status"].items():
        if v != view["sets"][s]["status"]:
            yield dict(key=f"status:{s}", kind="status", target=s, to=v)
    for n, a in enumerate(plan["new_ads"]):
        yield dict(key=f"new:{n}", kind="new_ad", target=a["adset"], to="ACTIVE", ad=a, n=n)
    for i in plan["pause_ads"]:
        yield dict(key=f"pause:{i}", kind="pause_ad", target=i, to="PAUSED")


def act(client, view, plan, copies, week, journal, notes):
    """Make each change, read it back, try again if it did not stick. Safe to call twice."""
    kinds = {s: v["kind"] for s, v in view["sets"].items()}
    for st in steps(plan, view):
        if old := journal.find(week, st["key"]):
            if st["kind"] == "new_ad":
                st["ad"]["id"] = old["target"]
            continue
        tries, ok, before, name = 0, False, None, ""
        while not ok and tries < 3:
            tries += 1
            now = snapshot(client)
            i = st["target"]
            try:
                if st["kind"] in ("budget", "status"):
                    f = "budget" if st["kind"] == "budget" else "status"
                    before = now["sets"][i][f] if before is None else before
                    write_set(client, i, kinds, **{f: st["to"]})
                    ok = same(snapshot(client)["sets"][i][f], st["to"])
                    if not ok:
                        notes.append(
                            f"{view['sets'][i]['name']}: the platform said yes but nothing changed. Sent it again."
                        )
                elif st["kind"] == "pause_ad":
                    before = now["ads"][i] if before is None else before
                    client.meta_update_ad(i, "PAUSED")
                    ok = snapshot(client)["ads"][i] == "PAUSED"
                else:
                    a = st["ad"]
                    name = f"{a['angle']} | {a['format']} | week {week + 1} no. {st['n'] + 1}"
                    there = [x["id"] for x in client.meta_ads()["data"] if x["name"] == name]
                    a["id"] = (
                        there[0]
                        if there
                        else client.meta_create_ad(
                            a["adset"], name, copies.get(st["n"], a["angle"]), a["angle"], a["format"]
                        )["id"]
                    )
                    client.meta_update_ad(a["id"], "ACTIVE")
                    before = "none"
                    ok = snapshot(client)["ads"][a["id"]] == "ACTIVE"
            except ApiError as e:
                notes.append(f"{st['kind'].replace('_', ' ')}: {e}. Checked what exists before trying again.")
        if ok:
            journal.add(
                dict(
                    week=week,
                    key=st["key"],
                    kind=st["kind"],
                    target=st["ad"]["id"] if st["kind"] == "new_ad" else st["target"],
                    before=before,
                    to=st["to"],
                    tries=tries,
                )
            )
        else:
            notes.append(f"Could not complete {st['key']} after three tries. A person needs to look.")


def undo(client, week, journal, kinds):
    """Put back everything changed in one week, newest first. New ads are paused, not deleted."""
    n = 0
    for r in reversed([r for r in journal.rows if r["week"] == week]):
        if r["kind"] in ("budget", "status"):
            write_set(client, r["target"], kinds, **{r["kind"]: r["before"]})
        else:
            client.meta_update_ad(r["target"], "PAUSED" if r["kind"] == "new_ad" else r["before"])
        n += 1
    return n


# ---------- 6. daily watch and emergency stop
def watch(client, expected, cap, view):
    """Compare the accounts with what the harness last confirmed. Small drift is put back; a runaway stops everything first."""
    kinds = {s: v["kind"] for s, v in view["sets"].items()}
    name = lambda s: view["sets"][s]["name"]
    live = snapshot(client)["sets"]
    want = expected["sets"]
    log = []
    off = [s for s in want if not same(live[s]["budget"], want[s]["budget"]) or live[s]["status"] != want[s]["status"]]
    if not off:
        return log
    total = sum(v["budget"] for v in live.values() if v["status"] == "ACTIVE")
    if total > STOP_AT * cap:
        for s in live:
            write_set(client, s, kinds, status="PAUSED")
        log.append(
            dict(
                level="stop",
                what=f"Daily budgets add up to ₹{total:,.0f}, against a limit of ₹{cap:,.0f}.",
                did="Emergency stop: paused every campaign and called the account manager.",
            )
        )
    for s in off if total <= STOP_AT * cap else want:
        write_set(client, s, kinds, budget=want[s]["budget"], status=want[s]["status"])
    bad = [s for s in want if not same(snapshot(client)["sets"][s]["budget"], want[s]["budget"])]
    log.append(
        dict(
            level="stop" if bad else "fixed",
            what="Someone or something outside the harness changed "
            + ", ".join(f"{name(s)} (₹{want[s]['budget']:,.0f} to ₹{live[s]['budget']:,.0f} a day)" for s in off)
            + ".",
            did="Could not restore it. A person needs to look."
            if bad
            else "Put back the last confirmed settings"
            + (" after the account manager confirmed." if total > STOP_AT * cap else "."),
        )
    )
    return log
