"""The version 1 decision maker plus what the new layers tell it, and a studio that makes and checks each ad."""

import copy, json, re
from harness.agent import Brain, stray_numbers, nums
from harness.llm import obj, arr, S

MORE = """

You also get two things from the rest of the harness.
DATA CHECKS lists faults found in last week's figures and how they were repaired. Do not read a repaired week as a real change in performance.
CONTROLLED TESTS hold back a fifth of a campaign's audience and compare orders. `caused` is the share of credited orders the ads really caused; `tested_ppr` is profit per rupee counting only those. For a tested campaign, trust tested_ppr over profit_per_rupee and over any on/off test of your own. Tests are run for you, one at a time; the campaign being tested keeps its settings, so do not plan changes to it.
The client must approve any budget rise above 15% and may refuse or not answer. A refused rise simply does not happen."""


def more(view, ctx):
    t = ctx["tests"]
    rows = [
        f"- {view['sets'][s]['name']}: caused {r['caused']:.0%} of credited orders (likely {r['low']:.0%} to {r['high']:.0%}); tested_ppr {view['sets'][s]['tested_ppr']} over 4 weeks, {view['sets'][s]['last_week']['tested_ppr']} last week"
        for s, r in t["done"].items()
    ]
    return (
        "\n\nDATA CHECKS\n"
        + ("\n".join(f"- {x['what']} {x['did']}" for x in ctx["checks"]) or "all figures passed")
        + "\n\nCONTROLLED TESTS\n"
        + ("\n".join(rows) or "none finished yet")
        + (f"\nRunning now: {view['sets'][t['running']]['name']}" if t["running"] else "")
    )


class Extra:
    """Adds the new sections to the weekly decision without touching the version 1 prompt."""

    def __init__(self, llm, text):
        self.llm, self.text = llm, text

    def call(self, job, system, prompt, schema, label=""):
        return self.llm.call(job, system + MORE, prompt + self.text, schema, label)


def words(ad):
    return " ".join([ad["headline"], ad["text"], *ad["scenes"]])


def quick_check(ad, sheet):
    """Hard rules in code: no banned words, no number that is not on the fact sheet, no blanks left in."""
    t = words(ad)
    ok = nums(" ".join(sheet["facts"] + sheet["products"]))
    bad = [f"uses the banned word '{b}'" for b in sheet["never"] if re.search(rf"\b{re.escape(b)}", t, re.I)]
    bad += [
        f"uses the number {n}, which is not on the fact sheet"
        for n in sorted(nums(t) - ok - ({"10"} if ad.get("angle") == "price_offer" else set()))
    ]
    return bad + (["still has a [placeholder]"] if "[" in t else [])


def check_claims(llm, brand, sheet, ads, label):
    return llm.call(
        "tag",
        "You check ads against a client's approved fact sheet. List only statements of fact about the product, service, offer, customers or results that the sheet does not support. Always fine, never list: the brand's name, product names on the sheet, ordinary invitations, questions, feelings, scene descriptions, and restatements of a listed fact. '10% off' is allowed in a price_offer ad. Quote the exact words you object to and nothing else. Return an empty list if the ad is clean.",
        f"BRAND: {brand}\nFACT SHEET: {json.dumps(sheet)}\nADS: {json.dumps([dict(n=i, angle=a['angle'], words=words(a)) for i, a in ads.items()], ensure_ascii=False)}",
        obj(ads=arr(obj(n=dict(type="integer"), unsupported=arr(S)))),
        label + " claims",
    )


class FullBrain(Brain):
    def decide(self, k, view, ctx):
        s = copy.copy(self)
        s.llm = Extra(self.llm, more(view, ctx))
        return Brain.decide(s, k, view, ctx)

    def write(self, k, view, ctx, raw, plan):
        w = view["weekly"]
        last = max(w)
        v, p = w[last], w.get(last - 1, w[last])
        names = {s: x["name"] for s, x in view["sets"].items()}
        sheet = ctx["facts"]
        wk = f"{k} week {ctx['week'] + 1}"
        facts = {
            "orders last week": v["orders"],
            "orders the week before": p["orders"],
            "ad spend last week": f"₹{v['spend']:,}",
            "estimated profit after ads last week": f"₹{v['est_net_profit']:,}",
            "estimated profit after ads the week before": f"₹{p['est_net_profit']:,}",
            "budget changes we propose": [
                f"{names[s]}: ₹{view['sets'][s]['daily_budget']:,.0f} to ₹{b:,.0f} a day"
                for s, b in plan["budgets"].items()
                if abs(b - view["sets"][s]["daily_budget"]) > 1
            ],
            "campaigns switched": [f"{names[s]}: {t.lower()}" for s, t in plan["set_status"].items()],
            "tired ads we are pausing": len(plan["pause_ads"]),
            "new ads for your approval": len(plan["new_ads"]),
            "problems found in the data": [f"{x['what']} {x['did']}" for x in ctx["checks"]],
            "controlled tests finished": [
                f"{names[s]}: ads caused about {r['caused']:.0%} of its credited orders"
                for s, r in ctx["tests"]["done"].items()
            ],
        }
        ads = [
            dict(n=i, angle=a["angle"], format=a["format"], audience=names[a["adset"]], idea=a["hypothesis"])
            for i, a in enumerate(plan["new_ads"])
        ]
        system = "You write for a D2C ad agency in India. Warm, plain, specific Indian English. No hype, no emojis, no false urgency. In ads, state only facts on the FACT SHEET, in its own words; never invent results, reviews, ratings, customer counts, doctors or ingredients. In the message, use only numbers from FACTS, written exactly as given."
        ask = f"""CLIENT: {view["facts"]["name"]} ({view["facts"]["sells"]})
FACT SHEET (approved by the client): products {json.dumps(sheet["products"])}; facts {json.dumps(sheet["facts"])}. Never say: {json.dumps(sheet["never"])}. A price_offer ad may say "10% off"; no other ad mentions a discount.
FACTS: {json.dumps(facts, ensure_ascii=False)}
WHY: {raw["diagnosis"]}
NEW ADS: {json.dumps(ads, ensure_ascii=False)}

Write (1) `message`: the Monday WhatsApp to the client, 60-120 words: profit first, what we propose and why, any data problem in one plain line, and what needs their yes. (2) `ads`: for each new ad, `n`, `headline` (at most 7 words), `text` (at most 35 words), and `scenes`: for static 1 line, for carousel 3 lines, for videos 4 lines. Each scene line is the on-screen words only, at most 8 words. For social_proof with no reviews on the fact sheet, invite people to read the reviews; do not quote one."""
        sch = obj(message=S, ads=arr(obj(n=dict(type="integer"), headline=S, text=S, scenes=arr(S))))
        d = self.llm.call("write", system, ask, sch, wk)
        bad = stray_numbers(d["message"], facts)
        tries = 1

        def judged(d):
            got = {
                a["n"]: dict(a, angle=plan["new_ads"][a["n"]]["angle"], format=plan["new_ads"][a["n"]]["format"])
                for a in d["ads"]
                if 0 <= a["n"] < len(ads)
            }
            why = {i: quick_check(a, sheet) for i, a in got.items()}
            if got:
                r = check_claims(self.llm, view["facts"]["name"], sheet, got, wk)
                for x in r["ads"]:
                    if x["n"] in why:
                        why[x["n"]] += [f"claims '{u}', which is not on the fact sheet" for u in x["unsupported"]]
            return got, why

        got, why = judged(d)
        first = {i: x for i, x in why.items() if x}
        if bad or first:
            d = self.llm.call(
                "write",
                system,
                ask
                + "\n\nYour last draft had these problems. Fix them and change nothing else:\n"
                + "\n".join(
                    [f"- message uses numbers not in FACTS: {', '.join(bad)}"] * bool(bad)
                    + [f"- ad {i}: {'; '.join(x)}" for i, x in first.items()]
                )
                + f"\nLAST DRAFT: {json.dumps(d, ensure_ascii=False)}",
                sch,
                wk + " rewrite",
            )
            bad = stray_numbers(d["message"], facts)
            tries = 2
            got, why = judged(d)
        self.out[k].update(
            message=d["message"]
            if not bad
            else f"Orders last week: {facts['orders last week']}. Estimated profit after ads: {facts['estimated profit after ads last week']}. Your account manager will call with details.",
            message_check=dict(ok=not bad, stray=bad, tries=tries),
        )
        out = {
            i: a
            | dict(
                tries=2 if i in first else 1,
                first_problem="; ".join(first.get(i, [])),
                held=("Held back: it still " + "; ".join(why[i]) + ".") if why[i] else "",
            )
            for i, a in got.items()
        }
        for i in range(len(ads)):
            out.setdefault(
                i,
                dict(
                    n=i,
                    headline="",
                    text="",
                    scenes=[],
                    tries=tries,
                    first_problem="",
                    held="Held back: no copy was written.",
                    **{q: plan["new_ads"][i][q] for q in ("angle", "format")},
                ),
            )
        return out
