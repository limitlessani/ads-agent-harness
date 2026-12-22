import json, pathlib, tempfile, unittest
from harness import truth
from harness.full import ops
from harness.full.brain import quick_check
from harness.full.run import run, score
from world.sim import World, ADSETS, GOOGLE
from world.connectors import Client
from world.messy import MessyClient, Crash, FACTS, FAULTS


def at(fault, seed=60, key="tapri"):
    """A world stopped at the week one fault shows, with every other fault removed."""
    w = World(seed)
    c = MessyClient(w, key)
    c.plan = {fault: 6}
    while w.week < 6:
        w.step()
    return w, c, truth.analyse(Client(w, key), 6)


def clean(c):
    return ops.check_data(c, 6, ["metro", "tier23", "retarget"])


PLAN = lambda: dict(
    budgets={"metro": 4000, "pmax": 2500},
    set_status={"retarget": "PAUSED"},
    pause_ads=["tapri-ad01"],
    new_ads=[dict(adset="metro", angle="urgency", format="static")],
)


class Full(unittest.TestCase):
    def test_no_false_alarms(self):
        for seed in range(60, 66):
            w = World(seed)
            for k in w.brands:
                c = MessyClient(w, k, faults=False)
                _, f, hold = ops.check_data(c, 4, ["metro", "tier23", "retarget"])
                self.assertEqual([x["level"] for x in f], ["ok"], (seed, k, f))
                self.assertFalse(hold)

    def test_bad_orders_are_removed_exactly(self):
        for f in ("huge_order", "double_orders"):
            w, c, v = at(f)
            src, found, hold = clean(c)
            self.assertEqual(json.dumps(truth.analyse(src, 6)), json.dumps(v))
            self.assertEqual(found[0]["level"], "fixed")
            self.assertNotEqual(json.dumps(truth.analyse(c, 6)), json.dumps(v))

    def test_missing_tags_are_mostly_repaired(self):
        w, c, v = at("tracking_down")
        raw, fix = truth.analyse(c, 6), truth.analyse(clean(c)[0], 6)
        err = lambda x: sum(
            abs(x["sets"][s]["last_week"]["orders"] - v["sets"][s]["last_week"]["orders"]) for s in ADSETS
        )
        self.assertLess(err(fix), 0.25 * err(raw))

    def test_report_gap_asks_again_then_holds(self):
        w, c, v = at("report_gap")
        src, f, hold = clean(c)
        self.assertFalse(hold)
        self.assertEqual(json.dumps(truth.analyse(src, 6)), json.dumps(v))
        c.once = lambda f: f == "report_gap"
        self.assertTrue(clean(c)[2])

    def _act(self, fault):
        w, c, v = at(fault)
        d = pathlib.Path(tempfile.mkdtemp()) / "j.json"
        J, notes, p = ops.Journal(d), [], PLAN()
        crashed = False
        try:
            ops.act(c, v, p, {0: "x"}, 2, J, notes)
        except Crash:
            crashed = True
            J = ops.Journal(d)
            ops.act(c, v, p, {0: "x"}, 2, J, notes)
        s = ops.snapshot(c)
        self.assertEqual(
            (
                s["sets"]["metro"]["budget"],
                s["sets"]["pmax"]["budget"],
                s["sets"]["retarget"]["status"],
                s["ads"]["tapri-ad01"],
            ),
            (4000, 2500, "PAUSED", "PAUSED"),
        )
        self.assertEqual([a.angle for a in w.brands["tapri"].ads.values() if a.born == 6], ["urgency"])
        self.assertEqual(s["ads"][p["new_ads"][0]["id"]], "ACTIVE")
        return w, c, v, J, notes, crashed

    def test_every_change_lands_once_despite_faults(self):
        for f in ("lost_write", "late_reply"):
            self.assertTrue(self._act(f)[4], f)
        self.assertTrue(self._act("crash")[5])

    def test_undo_restores_everything(self):
        w, c, v, J, _, _ = self._act("late_reply")
        self.assertEqual(ops.undo(c, 2, J, {s: x["kind"] for s, x in v["sets"].items()}), 5)
        s = ops.snapshot(c)
        for k, x in v["sets"].items():
            self.assertEqual((s["sets"][k]["budget"], s["sets"][k]["status"]), (x["daily_budget"], x["status"]))
        self.assertEqual(s["ads"]["tapri-ad01"], "ACTIVE")

    def test_watch_restores_and_stops(self):
        for f, lines in (("hand_edit", 1), ("runaway", 2)):
            w, c, v = at(f)
            before = ops.snapshot(c)
            c.outside_edits()
            self.assertNotEqual(before, ops.snapshot(c))
            log = ops.watch(c, before, v["facts"]["daily_budget_cap"], v)
            self.assertEqual(before, ops.snapshot(c))
            self.assertEqual(len(log), lines)
            self.assertEqual(log[0]["level"] == "stop", f == "runaway")
        self.assertEqual(ops.watch(c, before, v["facts"]["daily_budget_cap"], v), [])

    def test_no_answer_means_no(self):
        class Silent:
            def ad(self, *a):
                return False, "No reply", "no reply"

            budget = ad

        w, c, v = at("crash")
        p = PLAN()
        p["budgets"] = {
            "metro": v["sets"]["metro"]["daily_budget"] * 1.3,
            "pmax": v["sets"]["pmax"]["daily_budget"] * 0.8,
        }
        ops.approve(Silent(), "tapri", v, p, {})
        self.assertEqual(p["new_ads"], [])
        self.assertEqual(list(p["budgets"]), ["pmax"])

    def test_lift_estimates_are_honest(self):
        true = {s: x["incr"] for s, x in (ADSETS | GOOGLE).items()}
        inside, err, n = 0, 0, 0
        for seed in range(60, 66):
            w = World(seed)
            for k in w.brands:
                c = MessyClient(w, k, False)
                for s in ops.QUEUE:
                    c.lift_start(s)
            cs = {k: MessyClient(w, k, False) for k in w.brands}
            for c in cs.values():
                [c.lift_start(s) for s in ops.QUEUE]
            for _ in range(2):
                [c.before_week() for c in cs.values()]
                w.step()
            for c in cs.values():
                for s in ops.QUEUE:
                    r = ops.read_lift(c.lift_result(s))
                    n += 1
                    inside += r["low"] <= true[s] <= r["high"]
                    err += r["caused"] - true[s]
        self.assertGreater(inside / n, 0.78, inside / n)

    def test_claims(self):
        ad = dict(
            headline="Chai at home",
            text="Blended with 7 whole spices. 250 g makes about 100 cups.",
            scenes=["Pour. Sip."],
            angle="social_proof",
        )
        self.assertEqual(quick_check(ad, FACTS["tapri"]), [])
        for t in ("Boosts immunity", "Loved by 12,000 homes", "Now [offer]", "10% off today"):
            self.assertTrue(quick_check(ad | dict(text=t), FACTS["tapri"]), t)
        self.assertEqual(quick_check(ad | dict(text="10% off today", angle="price_offer"), FACTS["tapri"]), [])

    def test_hidden_facts_stay_hidden(self):
        r = run(60, tempfile.mkdtemp(), weeks=6)
        blob = json.dumps(r["history"], default=list)
        for x in ("incr", "fate", "trap", "quality", *FAULTS):
            self.assertNotIn(f'"{x}"', blob)
        self.assertTrue(all(len(h) == 6 for h in r["history"].values()))


if __name__ == "__main__":
    unittest.main()
