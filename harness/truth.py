"""Profit truth: joins ad spend, store orders and courier outcomes. Plain arithmetic, no model calls.

Recent COD parcels are still in transit, and returns surface later than deliveries, so a naive
"delivered so far" rate looks too good. Unresolved orders are valued with a return probability
learned from older, settled weeks.
"""

from collections import defaultdict
from datetime import date

EPOCH = date(2027, 1, 4)


def wk(iso):
    return (date.fromisoformat(iso[:10]) - EPOCH).days // 7


def iso(week):
    from datetime import timedelta

    return (EPOCH + timedelta(days=7 * week)).isoformat()


SOURCES = {"meta": "meta", "facebook": "meta", "ig": "meta", "instagram": "meta", "google": "google"}
PRIOR = 15  # orders' worth of brand average blended into each ad's return rate


def unit_values(f, value):
    """(profit if delivered prepaid, profit if delivered COD, profit if returned)"""
    d = value / (1 + f["gst_rate"]) - f["cogs"] - f["ship_forward"]
    return (
        d - f["gateway_fee_rate"] * value,
        d - f["cod_fee"],
        -(f["ship_forward"] + f["ship_return"] + f["rto_handling"]),
    )


def load_orders(client, now):
    ship = {s["channel_order_id"]: s["status"] for s in client.courier_shipments(iso(max(0, now - 8)))["data"]}
    out = []
    for n in client.shopify_orders(iso(max(0, now - 8)))["data"]["orders"]["nodes"]:
        u = (n["customerJourneySummary"]["lastVisit"] or {}).get("utmParameters") or {}
        st = ship.get(n["name"], "IN TRANSIT")
        out.append(
            dict(
                week=wk(n["createdAt"]),
                cod="COD" in n["paymentGatewayNames"][0],
                value=float(n["totalPriceSet"]["shopMoney"]["amount"]),
                src=SOURCES.get((u.get("source") or "").lower(), "untracked"),
                camp=u.get("campaign"),
                ad=None if "{{" in (u.get("content") or "{{") else u["content"],
                state={"RTO DELIVERED": "R", "DELIVERED": "D"}.get(st, "?"),
            )
        )
    return out


def return_model(orders, now):
    """Return rates and how fast each outcome shows up, from settled weeks (4+ weeks old, else whatever is oldest)."""
    m = {}
    for cod in (True, False):
        old = [o for o in orders if o["cod"] == cod and o["week"] <= now - 4] or [
            o for o in orders if o["cod"] == cod and o["state"] != "?"
        ]
        done = [o for o in old if o["state"] != "?"]
        m[cod] = (sum(o["state"] == "R" for o in done) + 1) / (len(done) + 4) if done else (0.35 if cod else 0.05)
    return m


# Share of returns / deliveries still unresolved by age in weeks (courier transit times known to the agency).
OPEN_R, OPEN_D = {1: 1, 2: 1, 3: 0.34}, {1: 1, 2: 0.25, 3: 0}


def p_return(o, p, now):
    if o["state"] != "?":
        return 1.0 if o["state"] == "R" else 0.0
    age = now - o["week"]
    r, d = OPEN_R.get(age, 1 if age < 1 else 0), OPEN_D.get(age, 1 if age < 1 else 0)
    return p * r / (p * r + (1 - p) * d) if p * r + (1 - p) * d else p


def group_profit(f, os, base, now, prior=None):
    """Expected contribution of a set of orders, plus COD share and estimated COD return rate."""
    cod = [o for o in os if o["cod"]]
    p = prior = base[True] if prior is None else prior
    for _ in range(3):
        p = (sum(p_return(o, p, now) for o in cod) + PRIOR * prior) / (len(cod) + PRIOR)
    tot = 0
    for o in os:
        pre, codv, ret = unit_values(f, o["value"])
        q = p_return(o, p if o["cod"] else base[False], now)
        tot += (1 - q) * (codv if o["cod"] else pre) + q * ret
    return tot, (len(cod) / len(os) if os else 0), p


def analyse(client, now, window=4):
    """Everything the decision maker sees about the last `window` complete weeks. `now` = the week about to start."""
    f = client.onboarding()
    lo = max(0, now - window)
    orders = load_orders(client, now)
    base = return_model(orders, now)
    ads = {a["id"]: a for a in client.meta_ads()["data"]}
    sets = {
        s["id"]: dict(name=s["name"], status=s["status"], daily_budget=int(s["daily_budget"]) / 100, kind="meta")
        for s in client.meta_adsets()["data"]
    }
    sets |= {
        c["campaign"]["id"]: dict(
            name=c["campaign"]["name"],
            status="ACTIVE" if c["campaign"]["status"] == "ENABLED" else "PAUSED",
            daily_budget=int(c["campaignBudget"]["amountMicros"]) / 1e6,
            kind="google",
        )
        for c in client.google_campaigns()["results"]
    }
    rows = []
    for r in client.meta_insights(iso(lo), iso(now - 1))["data"]:
        rows.append(
            dict(
                week=wk(r["date_start"]),
                id=r["ad_id"],
                set=r["adset_id"],
                spend=float(r["spend"]),
                imp=int(r["impressions"]),
                clicks=int(r["clicks"]),
                buys=float(r["actions"][0]["value"]),
                value=float(r["action_values"][0]["value"]),
            )
        )
    for r in client.google_search(iso(lo), iso(now - 1))["results"]:
        m = r["metrics"]
        i = r["campaign"]["id"]
        rows.append(
            dict(
                week=wk(r["segments"]["week"]),
                id=i,
                set=i,
                spend=int(m["costMicros"]) / 1e6,
                imp=int(m["impressions"]),
                clicks=int(m["clicks"]),
                buys=m["conversions"],
                value=m["conversionsValue"],
            )
        )
    recent = [o for o in orders if o["week"] >= lo]

    # A campaign's own history is the starting guess for its newest week and for each of its ads.
    # Without this, a week with no settled parcels looks like the brand average and flatters bad campaigns.
    prior = {s: group_profit(f, [o for o in orders if o["camp"] == s], base, now)[2] for s in sets}

    def summary(rs, os, scale=1.0, prior=None):
        spend = sum(r["spend"] for r in rs)
        c, cod, rto = group_profit(f, os, base, now, prior)
        c *= scale
        return dict(
            spend=round(spend),
            platform_roas=round(sum(r["value"] for r in rs) / spend, 2) if spend else None,
            orders=round(len(os) * scale),
            cod_share=round(cod, 2),
            est_cod_return=round(rto, 2),
            contribution=round(c),
            profit=round(c - spend),
            profit_per_rupee=round((c - spend) / spend, 2) if spend else None,
            ctr=round(100 * sum(r["clicks"] for r in rs) / max(1, sum(r["imp"] for r in rs)), 2),
        )

    by_set, by_ad, weekly = {}, {}, {}
    for s, meta in sets.items():
        so = [o for o in recent if o["camp"] == s]
        sr = [r for r in rows if r["set"] == s]
        by_set[s] = meta | summary(sr, so, prior=prior[s])
        last = [r for r in sr if r["week"] == now - 1]
        by_set[s]["last_week"] = summary(last, [o for o in so if o["week"] == now - 1], prior=prior[s])
        tagged = sum(1 for o in so if o["ad"])
        k = len(so) / tagged if tagged else 1  # spread unresolved {{ad.id}} orders
        if meta["kind"] == "meta":
            for i, a in ads.items():
                if a["adset_id"] != s:
                    continue
                ar = [r for r in sr if r["id"] == i]
                if not ar and a["status"] == "PAUSED":
                    continue
                by_ad[i] = dict(
                    name=a["name"],
                    body=a["creative"]["body"],
                    format=a["creative"]["object_type"],
                    adset=s,
                    status=a["status"],
                    age_weeks=now - wk(a["created_time"]),
                    **summary(ar, [o for o in so if o["ad"] == i], k, prior[s]),
                )
    for w in range(lo, now):
        os = [o for o in recent if o["week"] == w]
        spend = sum(r["spend"] for r in rows if r["week"] == w)
        cod, rto = group_profit(f, os, base, now)[1:]
        c = (
            sum(group_profit(f, [o for o in os if o["camp"] == s], base, now, prior[s])[0] for s in sets)
            + group_profit(f, [o for o in os if o["camp"] not in sets], base, now)[0]
        )
        weekly[w] = dict(
            orders=len(os),
            untracked=sum(o["src"] == "untracked" for o in os),
            google=sum(o["src"] == "google" for o in os),
            meta=sum(o["src"] == "meta" for o in os),
            spend=round(spend),
            est_net_profit=round(c - spend),
            cod_share=round(cod, 2),
            est_cod_return=round(rto, 2),
            spend_by_set={s: round(sum(r["spend"] for r in rows if r["week"] == w and r["set"] == s)) for s in sets},
        )
    return dict(
        facts=f,
        sets=by_set,
        ads=by_ad,
        weekly=weekly,
        brand_cod_return=round(base[True], 2),
        brand_prepaid_return=round(base[False], 2),
        spend=sum(v["spend"] for v in weekly.values()),
    )


def angle_table(view, tags):
    """Same profit numbers grouped by creative angle (prospecting ad sets only, so retargeting does not flatter an angle)."""
    g = defaultdict(lambda: [0, 0, 0])
    for i, a in view["ads"].items():
        if a["adset"] == "retarget" or not a["spend"]:
            continue
        x = g[tags.get(i, "unknown")]
        x[0] += a["spend"]
        x[1] += a["profit"]
        x[2] += a["orders"]
    return {k: dict(spend=s, orders=o, profit_per_rupee=round(p / s, 2)) for k, (s, p, o) in g.items()}
