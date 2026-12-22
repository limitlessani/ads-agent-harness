"""The frozen world seen through imperfect accounts: every fault below happens once per client in the 12 live weeks.

Also holds the simulated people and services the complete harness needs: a client who can stay silent,
an approved fact sheet, and conversion-lift studies (hold out part of the audience and compare).
"""

from . import sim
from .connectors import Client, ApiError, day, week_of

FAULTS = {
    "huge_order": "a false order worth ₹1.5 crore",
    "double_orders": "a quarter of one week's orders sent twice",
    "tracking_down": "most Meta orders lose their ad tag for a week",
    "report_gap": "Meta's report arrives without last week",
    "lost_write": "a budget change says it worked but did not",
    "late_reply": "a new ad is created but the reply times out",
    "crash": "the harness stops halfway through its changes",
    "hand_edit": "someone triples one budget by hand",
    "runaway": "every budget jumps to four times its size",
}
FACTS = {
    "nirvaah": dict(
        products=["Vitamin C face serum", "Ceramide moisturiser"],
        facts=[
            "10% vitamin C in the face serum",
            "30 ml bottle",
            "fragrance-free",
            "cash on delivery available",
            "customer reviews can be read on the website",
            "free returns within 7 days",
            "made in small batches in Pune",
        ],
        never=["cure", "fairness", "whitening", "clinically proven", "dermatologist", "last chance", "hurry"],
    ),
    "tapri": dict(
        products=["Masala chai", "Roasted snack box"],
        facts=[
            "chai blended with 7 whole spices",
            "250 g pack makes about 100 cups",
            "snacks are roasted, not fried",
            "cash on delivery available",
            "customer reviews can be read on the website",
            "ships within 48 hours",
        ],
        never=["weight loss", "immunity", "cure", "detox", "founder"],
    ),
    "loomkin": dict(
        products=["Cotton co-ord set", "Everyday romper"],
        facts=[
            "100% cotton",
            "sizes from 6 months to 8 years",
            "no scratchy labels",
            "machine washable",
            "cash on delivery available",
            "customer reviews can be read on the website",
            "free size exchange within 10 days",
        ],
        never=["organic", "hypoallergenic", "doctor", "safest"],
    ),
}


class Timeout(ApiError):
    pass


class Crash(Exception):
    pass


HOLDOUT, LIFT_WEEKS = 0.2, 2


class MessyClient(Client):
    def __init__(self, world, key, faults=True):
        super().__init__(world, key)
        order = list(FAULTS)
        sim.rng(world.seed, key, "faults").shuffle(order)
        weeks = sorted(sim.rng(world.seed, key, "when").sample(range(1, sim.LIVE), len(order)))
        self.plan = {f: w + sim.WARMUP for f, w in zip(order, weeks)} if faults else {}
        self.used, self.lift, self.lift_cost = set(), {}, 0.0

    def now(self, f):
        return self.plan.get(f) == self._w.week

    def once(self, f):
        if self.now(f) and f not in self.used:
            self.used.add(f)
            return True
        return False

    def past(self, f):
        return f in self.plan and self.plan[f] <= self._w.week  # the bad week is the one just finished

    def shopify_orders(self, since):
        d = super().shopify_orders(since)
        n = d["data"]["orders"]["nodes"]
        wk = lambda f: self.plan[f] - 1
        if self.past("tracking_down"):
            for i, o in enumerate(n):
                u = o["customerJourneySummary"]["lastVisit"]["utmParameters"]
                if (
                    u
                    and u["source"] != "google"
                    and week_of(o["createdAt"]) == wk("tracking_down")
                    and sim.rng(self.key, o["name"]).random() < 0.75
                ):
                    o["customerJourneySummary"] = dict(lastVisit=dict(utmParameters=None))
        if self.past("double_orders"):
            n += [
                o
                for o in n
                if week_of(o["createdAt"]) == wk("double_orders") and sim.rng(self.key, "d", o["name"]).random() < 0.25
            ]
        if self.past("huge_order") and wk("huge_order") >= week_of(since):
            n.append(
                dict(
                    name=f"#{self.key[:2].upper()}TEST",
                    createdAt=day(wk("huge_order"), 2),
                    displayFinancialStatus="PENDING",
                    paymentGatewayNames=["Cash on Delivery (COD)"],
                    totalPriceSet=dict(shopMoney=dict(amount="15000000.00", currencyCode="INR")),
                    customerJourneySummary=dict(
                        lastVisit=dict(
                            utmParameters=dict(
                                source="meta", medium="paid_social", campaign="tier23", content="{{ad.id}}"
                            )
                        )
                    ),
                )
            )
        return d

    def meta_insights(self, since, until):
        d = super().meta_insights(since, until)
        if self.once("report_gap"):
            d["data"] = [r for r in d["data"] if week_of(r["date_start"]) != self._w.week - 1]
        return d

    def _write(self):
        if self.once("crash"):
            raise Crash("process stopped")

    def meta_update_adset(self, id, daily_budget=None, status=None):
        self._write()
        if (
            daily_budget is not None
            and round(int(daily_budget) / 100) != round(self._b.budgets.get(id, 0))
            and self.once("lost_write")
        ):
            return {"success": True}
        return super().meta_update_adset(id, daily_budget, status)

    def meta_update_ad(self, id, status):
        self._write()
        return super().meta_update_ad(id, status)

    def google_mutate(self, id, amountMicros=None, status=None):
        self._write()
        if (
            amountMicros is not None
            and round(int(amountMicros) / 1e6) != round(self._b.budgets.get(id, 0))
            and self.once("lost_write")
        ):
            return {"results": [{"resourceName": id}]}
        return super().google_mutate(id, amountMicros, status)

    def meta_create_ad(self, *a, **k):
        r = super().meta_create_ad(*a, **k)
        if self.once("late_reply"):
            raise Timeout("request timed out")
        return r

    def outside_edits(self):
        """People and bugs outside the harness, after its changes and before the week plays out."""
        b = self._b
        if self.once("hand_edit"):
            s = max((x for x in b.budgets if x not in b.paused), key=lambda x: b.budgets[x])
            b.budgets[s] *= 3
        if self.once("runaway"):
            for s in b.budgets:
                b.budgets[s] *= 4

    # --- conversion lift: 20% of the audience sees no ads from this campaign for two weeks
    def lift_start(self, s):
        self.lift[s] = dict(weeks=0, shown=0.0, held=0.0)

    def before_week(self):
        w = self._w
        for s, L in self.lift.items():
            if L["weeks"] >= LIFT_WEEKS:
                continue
            for g in w._groups(self._b, w.week):
                if g["set"] != s:
                    continue
                L["shown"] += (1 - HOLDOUT) * g["conv"]
                L["held"] += HOLDOUT * g["conv"] * (1 - g["incr"])
                self.lift_cost += (
                    HOLDOUT * g["conv"] * g["incr"] * w._contrib(self._b, g["cod"], g["rto"], g["disc"], g["shock"])
                )
            L["weeks"] += 1

    def lift_result(self, s):
        """Orders seen in each group, with ordinary counting noise. None while the test is running."""
        L = self.lift.get(s)
        if not L or L["weeks"] < LIFT_WEEKS:
            return None
        r = sim.rng(self._w.seed, self.key, "lift", s)
        return dict(
            campaign=s,
            shown_orders=sim.poisson(r, L["shown"]),
            held_orders=sim.poisson(r, L["held"]),
            held_share=HOLDOUT,
        )


class Person:
    """The client's owner: known dislikes, sometimes slow, and cautious about spending more where money was lost."""

    def __init__(self, world):
        self._w = world

    def _reply(self, key, what):
        r = sim.rng(self._w.seed, key, self._w.week, "reply", what)
        return "same day" if r.random() > 0.15 else "after a reminder" if r.random() < 0.6 else "no reply"

    def ad(self, key, ad, n):
        how = self._reply(key, n)
        kind, val, why = self._w.brands[key].cfg["rejects"]
        if how == "no reply":
            return False, "No reply, so the ad does not run.", how
        return (False, why, how) if ad["angle" if kind == "angle" else "format"] == val else (True, "", how)

    def budget(self, key, s, last_profit):
        how = self._reply(key, s)
        if how == "no reply":
            return False, "No reply, so the budget stays as it is.", how
        return (
            (False, "Client: this lost money last week, do not add to it yet.", how)
            if last_profit is not None and last_profit < 0
            else (True, "", how)
        )
