import json, unittest
from harness import truth, guardrails, loop
from harness.agent import render, stray_numbers
from world.sim import World
from world.connectors import Client

W = World(1)
C = Client(W, "nirvaah")
V = truth.analyse(C, 4)


class Core(unittest.TestCase):
    def test_same_seed_same_world(self):
        self.assertEqual(json.dumps(V), json.dumps(truth.analyse(Client(World(1), "nirvaah"), 4)))

    def test_hidden_truth_never_reaches_the_prompt(self):
        ctx = dict(week=0, weeks_left=12, tags={}, approvals=[], done=[])
        blob = render(V, ctx) + json.dumps(
            [
                C.meta_insights("2027-01-04", "2027-02-01"),
                C.shopify_orders("2027-01-04"),
                C.courier_shipments("2027-01-04"),
                C.meta_ads(),
                C.onboarding(),
            ]
        )
        for w in ("caused", "incr", "quality", "fate", "trap", "rejects", "shock"):
            self.assertNotIn(w, blob)

    def test_unresolved_parcels_stay_hidden(self):
        last = [o.id for o in W.brands["nirvaah"].orders if o.week == 3]
        st = {s["channel_order_id"]: s["status"] for s in C.courier_shipments("2027-01-04")["data"]}
        self.assertEqual({st[i] for i in last}, {"IN TRANSIT"})

    def test_profit_by_hand(self):
        f = dict(
            gst_rate=0.18, cogs=200, ship_forward=65, ship_return=60, rto_handling=20, cod_fee=35, gateway_fee_rate=0.02
        )
        pre, cod, ret = truth.unit_values(f, 899)
        self.assertAlmostEqual(pre, 899 / 1.18 - 265 - 17.98)
        self.assertAlmostEqual(cod, 899 / 1.18 - 300)
        self.assertEqual(ret, -145)

    def test_profit_estimate_is_close_to_what_really_happened(self):
        for seed in range(20, 26):
            w = World(seed)
            for k, b in w.brands.items():
                v = truth.analyse(Client(w, k), 4)
                est = sum(x["est_net_profit"] for x in v["weekly"].values())
                real = sum(l["realised"] for l in b.ledger)
                gross = sum(l["spend"] for l in b.ledger)
                self.assertLess(abs(est - real) / gross, 0.15, (seed, k, est, real))

    def test_newest_week_return_estimate_beats_brand_average(self):
        """Nothing from the newest week has settled, so the campaign's own history must do better than the brand-wide rate."""
        mine = brandwide = 0
        for seed in range(20, 26):
            w = World(seed)
            for k, b in w.brands.items():
                v = truth.analyse(Client(w, k), 4)
                for s, x in v["sets"].items():
                    cod = [o for o in b.orders if o.week == 3 and o.utm.get("campaign") == s and o.pay == "COD"]
                    if len(cod) < 20:
                        continue
                    real = sum(o.fate == "RTO" for o in cod) / len(cod)
                    mine += (x["last_week"]["est_cod_return"] - real) ** 2
                    brandwide += (v["brand_cod_return"] - real) ** 2
        self.assertLess(mine, brandwide, (mine, brandwide))

    def test_guardrails(self):
        p, n = guardrails.check(
            dict(
                budget_moves=[dict(target=s, daily_budget=1e6) for s in V["sets"]] + [dict(target="x", daily_budget=1)],
                pause_ads=list(V["ads"]) + ["nope"],
                new_ads=[dict(adset="metro", angle="urgency", format="static")] * 3
                + [dict(adset="pmax", angle="urgency", format="static")],
            ),
            V,
        )
        self.assertLessEqual(sum(p["budgets"].values()), V["facts"]["daily_budget_cap"])
        self.assertEqual(len(p["new_ads"]), 2)
        self.assertNotIn("x", p["budgets"])
        for s in ("tier23", "retarget"):
            self.assertTrue([i for i, a in V["ads"].items() if a["adset"] == s and i not in p["pause_ads"]])

    def test_cannot_pause_everything(self):
        self.assertEqual(
            guardrails.check(dict(set_status=[dict(target=s, status="PAUSED") for s in V["sets"]]), V)[0]["set_status"],
            {},
        )

    def test_message_number_check(self):
        self.assertEqual(stray_numbers("Profit ₹1,200 and 47% up", {"p": "₹1,200"}), ["47"])

    def test_profit_rule_beats_doing_nothing(self):
        t = lambda a: sum(v["expected"] for v in loop.totals(loop.run(a, 20)).values())
        self.assertGreater(t("profit_rule"), t("hold"))


if __name__ == "__main__":
    unittest.main()
