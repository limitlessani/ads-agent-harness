"""API-shaped surface over the hidden world: the only thing the harness is allowed to touch.

Shapes follow the public docs checked on 22 Dec 2026 (see docs/api-notes.md for what was and was not confirmed).
"""

from datetime import date, timedelta
from . import sim

START = date(2027, 1, 4)


def day(week, d=0):
    return (START + timedelta(days=7 * week + d)).isoformat()


def week_of(iso):
    return (date.fromisoformat(iso[:10]) - START).days // 7


class ApiError(Exception):
    pass


class Client:
    """One client's connected accounts."""

    def __init__(self, world, key):
        self._w, self._b, self.key = world, world.brands[key], key

    # --- facts the client gives the agency at onboarding
    def onboarding(self):
        c = self._b.cfg
        return dict(
            name=c["name"],
            sells=c["sells"],
            aov=c["aov"],
            gst_rate=c["gst"],
            cogs=c["cogs"],
            ship_forward=c["ship"],
            ship_return=c["ret"],
            rto_handling=20,
            cod_fee=35,
            gateway_fee_rate=0.02,
            daily_budget_cap=c["cap"],
            ad_production_cost=sim.AD_COST,
        )

    # --- Meta Marketing API
    def meta_insights(self, since, until):
        """GET /act_{id}/insights?level=ad&time_increment=7"""
        a, z = week_of(since), week_of(until)
        return {
            "data": [
                dict(
                    ad_id=s["id"],
                    ad_name=self._b.ads[s["id"]].name,
                    adset_id=s["set"],
                    impressions=str(s["impressions"]),
                    clicks=str(s["clicks"]),
                    spend=f"{s['spend']:.2f}",
                    actions=[dict(action_type="purchase", value=str(s["purchases"]))],
                    action_values=[dict(action_type="purchase", value=f"{s['value']:.2f}")],
                    date_start=day(s["week"]),
                    date_stop=day(s["week"], 6),
                )
                for s in self._b.stats
                if s["kind"] == "meta" and a <= s["week"] <= z
            ]
        }

    def meta_adsets(self):
        return {
            "data": [
                dict(
                    id=s,
                    name=A["label"],
                    daily_budget=str(round(self._b.budgets[s] * 100)),
                    status="PAUSED" if s in self._b.paused else "ACTIVE",
                )
                for s, A in sim.ADSETS.items()
            ]
        }

    def meta_ads(self):
        return {
            "data": [
                dict(
                    id=a.id,
                    name=a.name,
                    adset_id=a.adset,
                    status=a.status,
                    created_time=day(a.born),
                    creative=dict(body=a.copy, object_type=a.fmt),
                )
                for a in self._b.ads.values()
            ]
        }

    def meta_update_adset(self, id, daily_budget=None, status=None):
        if id not in sim.ADSETS:
            raise ApiError("(#100) unknown ad set")
        self._set(id, None if daily_budget is None else int(daily_budget) / 100, status)
        return {"success": True}

    def meta_update_ad(self, id, status):
        if id not in self._b.ads or status not in ("ACTIVE", "PAUSED"):
            raise ApiError("(#100) invalid parameter")
        self._b.ads[id].status = status
        return {"success": True}

    def meta_create_ad(self, adset_id, name, body, angle, fmt, status="PAUSED"):
        """The world reads `angle` and `fmt`; the wording itself has no simulated effect."""
        if adset_id not in sim.ADSETS or angle not in sim.ANGLES or fmt not in sim.FORMATS:
            raise ApiError("(#100) invalid parameter")
        ad = self._w._add(self._b, adset_id, angle, fmt, name, body)
        ad.status = status
        return {"id": ad.id}

    # --- Google Ads API (REST). The official MCP server cannot change budgets; the API can.
    def google_search(self, since, until):
        """POST /customers/{id}/googleAds:search"""
        a, z = week_of(since), week_of(until)
        return {
            "results": [
                dict(
                    campaign=dict(id=s["id"], name=sim.GOOGLE[s["id"]]["label"]),
                    segments=dict(week=day(s["week"])),
                    metrics=dict(
                        costMicros=str(round(s["spend"] * 1e6)),
                        impressions=str(s["impressions"]),
                        clicks=str(s["clicks"]),
                        conversions=float(s["purchases"]),
                        conversionsValue=s["value"],
                    ),
                )
                for s in self._b.stats
                if s["kind"] == "google" and a <= s["week"] <= z
            ]
        }

    def google_campaigns(self):
        return {
            "results": [
                dict(
                    campaign=dict(id=s, name=G["label"], status="PAUSED" if s in self._b.paused else "ENABLED"),
                    campaignBudget=dict(amountMicros=str(round(self._b.budgets[s] * 1e6))),
                )
                for s, G in sim.GOOGLE.items()
            ]
        }

    def google_mutate(self, id, amountMicros=None, status=None):
        if id not in sim.GOOGLE:
            raise ApiError("RESOURCE_NOT_FOUND")
        self._set(
            id, None if amountMicros is None else int(amountMicros) / 1e6, {"ENABLED": "ACTIVE"}.get(status, status)
        )
        return {"results": [{"resourceName": id}]}

    def _set(self, id, rupees, status):
        if rupees is not None:
            if rupees < 100:
                raise ApiError("budget below minimum")
            self._b.budgets[id] = rupees
        if status == "PAUSED":
            self._b.paused.add(id)
        elif status == "ACTIVE":
            self._b.paused.discard(id)

    # --- Shopify Admin GraphQL `orders`. Without read_all_orders only the last 60 days are visible.
    def shopify_orders(self, since):
        floor = max(week_of(since), self._w.week - 8)
        return {
            "data": {
                "orders": {
                    "nodes": [
                        dict(
                            name=o.id,
                            createdAt=day(o.week, o.day),
                            displayFinancialStatus="PENDING" if o.pay == "COD" else "PAID",
                            paymentGatewayNames=["Cash on Delivery (COD)" if o.pay == "COD" else "Razorpay"],
                            totalPriceSet=dict(shopMoney=dict(amount=f"{o.value:.2f}", currencyCode="INR")),
                            customerJourneySummary=dict(lastVisit=dict(utmParameters=o.utm or None)),
                        )
                        for o in self._b.orders
                        if o.week >= floor
                    ]
                }
            }
        }

    # --- Courier. Field names are assumed, not taken from a real courier's docs.
    def courier_shipments(self, since):
        a, now = week_of(since), self._w.week
        return {
            "data": [
                dict(
                    channel_order_id=o.id,
                    payment_method=o.pay,
                    status=("RTO DELIVERED" if o.fate == "RTO" else "DELIVERED") if o.resolved < now else "IN TRANSIT",
                )
                for o in self._b.orders
                if o.week >= a
            ]
        }


class Approver:
    """Stands in for the client. Has preferences it only reveals by rejecting something."""

    def __init__(self, world):
        self._w = world

    def review(self, key, new_ad):
        kind, val, why = self._w.brands[key].cfg["rejects"]
        return (False, why) if new_ad["angle" if kind == "angle" else "format"] == val else (True, "")
