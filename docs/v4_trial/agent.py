"""The model-driven media buyer. One Opus call per client per week decides; Sonnet writes; memory is plain text files."""
import json, pathlib, re
from .guardrails import ANGLES, FORMATS, MAX_STEP, MAX_NEW_ADS
from .llm import obj, arr, enum, S, N

SYSTEM = f"""You run paid media for one D2C client of an Indian agency, one decision a week.

Goal: maximise the total profit the ads genuinely add for this client over the remaining weeks, after ad spend, returned orders and creative cost. Not platform ROAS.

How the data is built (code does the arithmetic; trust it over platform numbers):
- profit = expected contribution of matched store orders (after GST, product cost, shipping, fees and returned parcels) minus spend. Parcels still in transit are valued with an estimated return rate, so the newest week is the least certain.
- Orders are matched by last-click UTM. That shows which ad an order is credited to, not whether the ad caused it. Audiences who already know the brand can take credit for orders that would have come anyway. The weekly store table (all orders, untracked orders, spend by campaign) is the only view of that. The way to find out is to change spend and see what total orders do.
- Small order counts are noisy.
Things to weigh: ads tire as they spend; each campaign has diminishing returns; a campaign's spend splits across its live ads and the platform favours ads with more conversions, whatever their profit; new ads only pay back if there are weeks left to run them.

Limits enforced in code: a budget can move at most {MAX_STEP:.0%} a week; total daily budget stays under the client cap; at most {MAX_NEW_ADS} new ads a week, each costing the production fee; the last live ad in an active ad set cannot be paused. The client approves every new ad and may reject it, which wastes the slot. New ads run only on Meta ad sets (metro, tier23, retarget).
Angles: {", ".join(ANGLES)} (price_offer carries a 10% discount). Formats: {", ".join(FORMATS)}.

Return only the changes you want. Leave a list empty if nothing should change. daily_budget is rupees per day. prediction is the profit per rupee you expect the new ad to earn over its first weeks. The diagnosis is 2-4 plain sentences a client could follow: what changed, why you think so, what you are doing about it."""

MEMORY_RULES = """
You also keep a memory for this client. `lessons` replaces the whole lessons file, so carry forward what still holds. Keep it under 30 short lines. Record what you could not work out again from four weeks of data: what was tried and what happened with numbers, which campaigns proved not to cause orders, client preferences, open questions and the test that would settle them. Mark each lesson as firm or tentative with its evidence, and correct lessons the new results contradict. `agency_note` is one line worth telling the team on other clients, or an empty string."""

FACTS_RULES = """
You also keep a memory for this client, in two parts.
AD RECORD is kept by code: every ad seen so far, for this client and the others, with what it earned in its first weeks, and every ad this client rejected. It holds results only. Read it afresh each week; what an ad earned depends on its angle, format, audience and timing together, and other clients' results may not hold here.
`lessons` is yours and replaces the whole file, so carry forward what still holds. Keep it under 20 short lines. It is only for budgets and campaigns: what happened to store orders and profit when spend changed, which campaigns proved not to cause orders, how far each can scale, and the budget test that would settle an open question. Mark each lesson as firm or tentative with its evidence, and correct lessons the new results contradict. Do not write conclusions about angles, formats or how fast ads tire; the record covers ads.
`agency_note` is one line about budgets or campaigns worth telling the team on other clients, or an empty string. Nothing about ads."""

BASE = dict(diagnosis=S, budget_moves=arr(obj(target=S, daily_budget=N, why=S)), set_status=arr(obj(target=S, status=enum(["ACTIVE", "PAUSED"]))), pause_ads=arr(S),
            new_ads=arr(obj(adset=enum(["metro", "tier23", "retarget"]), angle=enum(ANGLES), format=enum(FORMATS), hypothesis=S, prediction=N)))

def table(rows, cols):
    return "\n".join([" | ".join(cols)] + [" | ".join("-" if r.get(c) is None else f"{r[c]:g}" if isinstance(r.get(c), float) else str(r.get(c)) for c in cols) for r in rows])

def render(view, ctx):
    from .truth import angle_table
    f = view["facts"]; W = 4      # world week 4 is live week 0
    sets = [dict(campaign=s, **v, last_wk_ppr=v["last_week"]["profit_per_rupee"], last_wk_orders=v["last_week"]["orders"]) for s, v in view["sets"].items()]
    ads = [dict(ad=i, angle=ctx["tags"].get(i, "?"), **a) for i, a in view["ads"].items()]
    wk = [dict(week=w - W + 1, **{k: v[k] for k in ("orders", "untracked", "meta", "google", "spend", "est_net_profit", "est_cod_return")}, **v["spend_by_set"]) for w, v in view["weekly"].items()]
    fest = [f"week {w}" for w in (6, 7) if w > ctx["week"]]
    return f"""CLIENT: {f['name']} ({f['sells']}). Order value ₹{f['aov']}, product cost ₹{f['cogs']}, shipping ₹{f['ship_forward']} out and ₹{f['ship_return']} back. Daily budget cap ₹{f['daily_budget_cap']}. One new ad costs ₹{f['ad_production_cost']}.
You are planning week {ctx['week'] + 1}. Weeks left including this one: {ctx['weeks_left']}. {"Festive demand (and dearer ads) expected in " + " and ".join(fest) + "." if fest else ""}
Brand-wide COD return rate from settled orders: {view['brand_cod_return']:.0%}. Prepaid: {view['brand_prepaid_return']:.0%}.

CAMPAIGNS, last 4 weeks (profit_per_rupee 0 = break-even on credited orders)
{table(sets, ["campaign", "name", "status", "daily_budget", "spend", "platform_roas", "orders", "cod_share", "est_cod_return", "profit", "profit_per_rupee", "last_wk_ppr", "last_wk_orders"])}

ADS, last 4 weeks
{table(ads, ["ad", "adset", "angle", "format", "status", "age_weeks", "spend", "platform_roas", "orders", "cod_share", "est_cod_return", "profit", "profit_per_rupee"])}

ANGLES, last 4 weeks, prospecting only
{table([dict(angle=k, **v) for k, v in angle_table(view, ctx["tags"]).items()], ["angle", "spend", "orders", "profit_per_rupee"])}

WHOLE STORE BY WEEK (weeks 0 and below are before you started; spend columns per campaign)
{table(wk, list(wk[0]))}

YOUR CHANGES IN RECENT WEEKS
{chr(10).join(f"week {d['week'] + 1}: " + ("; ".join(brief(x) for x in d['done']) or "no changes") for d in ctx['done']) or "none yet"}

CLIENT APPROVALS IN RECENT WEEKS
{chr(10).join(f"week {a['week'] + 1}: {a['ad']}: " + ("approved" if a['ok'] else "REJECTED. " + a['why']) for a in ctx['approvals']) or "none yet"}"""

def brief(x):
    return {"budget": lambda: f"{x['target']} ₹{x['frm']}→₹{x['to']}/day", "status": lambda: f"{x['target']} {x['to']}", "pause_ad": lambda: f"paused {x['target']}",
            "new_ad": lambda: f"launched {x['target']} ({x['angle']}, {x['format']}, {x['adset']})"}[x["kind"]]()

class Brain:
    def __init__(self, llm, folder, memory=True, voice=True, seed_playbook=""):
        self.llm, self.dir, self.memory, self.voice = llm, pathlib.Path(folder), memory, voice
        self.exps, self.notes, self.out = {}, {}, {}; self.ads, self.no, self.shared = {}, {}, {}; self.dir.mkdir(parents=True, exist_ok=True)
        if memory: (self.dir / "agency_playbook.md").write_text(seed_playbook)
    def _read(self, name): p = self.dir / name; return p.read_text() if p.exists() else ""
    def _write(self, name, text): (self.dir / name).write_text(text)

    def _experiments(self, k, view):
        for e in self.exps.get(k, []):
            a = view["ads"].get(e["ad"])
            if a and a["spend"] and a["age_weeks"] <= 4: e.update(actual=a["profit_per_rupee"], orders=a["orders"], spend=a["spend"], weeks_run=a["age_weeks"], status=a["status"])
        lines = [f"- week {e['week'] + 1} {e['ad']} {e['angle']}/{e['format']}/{e['adset']}: predicted {e['prediction']:+.2f}, " +
                 (f"got {e['actual']:+.2f} on {e['orders']} orders (first {e['weeks_run']} weeks)" if "actual" in e else "no result yet") + f". Idea: {e['hypothesis']}" for e in self.exps.get(k, [])]
        self._write(f"{k}_experiments.md", "\n".join(lines)); return "\n".join(lines)

    # --- facts mode: results are remembered by code, and no conclusion about ads is stored anywhere
    def _record(self, k, view, ctx):
        R = self.ads.setdefault(k, {})
        for i, a in view["ads"].items():
            if a["spend"] and (a["age_weeks"] <= 4 or i not in R):
                R[i] = dict(ad=i.split("-")[-1], angle=ctx["tags"].get(i, "?"), format=a["format"], audience=a["adset"], launched=ctx["week"] - a["age_weeks"] + 1,
                            weeks=a["age_weeks"], spend=a["spend"], orders=a["orders"], cod_return=a["est_cod_return"], profit_per_rupee=a["profit_per_rupee"])
        no = self.no.setdefault(k, {})
        for a in ctx["approvals"]:
            if not a["ok"]: no[a["ad"]] = a["why"]
        cols = ["ad", "angle", "format", "audience", "launched", "weeks", "spend", "orders", "cod_return", "profit_per_rupee"]
        text = "THIS CLIENT (launched = week number, 0 and below are before you started; weeks = weeks of results counted)\n" + table(list(R.values()), cols)
        text += "\nRejected by this client: " + ("; ".join(f"{a}: {w}" for a, w in no.items()) or "none")
        for o, t in self.shared.items():
            if o != k: text += f"\n\nOTHER CLIENT: {t}"
        self._write(f"{k}_ad_record.md", text); return text
    def _share(self, k, view):
        """What other clients see: results added up by angle, format and audience."""
        g = {}
        for a in self.ads.get(k, {}).values():
            x = g.setdefault((a["angle"], a["format"], a["audience"]), [0, 0, 0, 0.0]); x[0] += 1; x[1] += a["spend"]; x[2] += a["orders"]; x[3] += a["spend"] * a["profit_per_rupee"]
        return f"{view['facts']['name']} ({view['facts']['sells']})\n" + table([dict(angle=q[0], format=q[1], audience=q[2], ads=x[0], orders=x[2], profit_per_rupee=round(x[3] / x[1], 2)) for q, x in g.items()], ["angle", "format", "audience", "ads", "orders", "profit_per_rupee"])

    def decide(self, k, view, ctx):
        prompt, system, schema = render(view, ctx), SYSTEM, BASE
        if self.memory == "facts":
            system += FACTS_RULES; schema = BASE | dict(lessons=S, agency_note=S); self._experiments(k, view)
            prompt += f"\n\nAD RECORD\n{self._record(k, view, ctx)}\n\nMEMORY: YOUR BUDGET LESSONS FOR THIS CLIENT\n{self._read(k + '_lessons.md') or '(empty: first week)'}\n\nMEMORY: AGENCY PLAYBOOK ON BUDGETS FROM ALL CLIENTS (may not hold for this one)\n{self._read('agency_playbook.md') or '(empty)'}"
            self.pending = getattr(self, "pending", {}) | {k: self._share(k, view)}
        elif self.memory:
            system += MEMORY_RULES; schema = BASE | dict(lessons=S, agency_note=S)
            prompt += f"\n\nMEMORY: YOUR LESSONS FOR THIS CLIENT\n{self._read(k + '_lessons.md') or '(empty: first week)'}\n\nMEMORY: EVERY AD TEST SO FAR\n{self._experiments(k, view) or '(none)'}\n\nMEMORY: AGENCY PLAYBOOK FROM ALL CLIENTS (may not hold for this one)\n{self._read('agency_playbook.md') or '(empty)'}"
        d = self.llm.call("decide", system, prompt, obj(**schema), f"{k} week {ctx['week'] + 1}")
        if self.memory:
            self._write(f"{k}_lessons.md", d["lessons"])
            if d["agency_note"].strip(): self.notes.setdefault(ctx["week"], {})[k] = f"- [{view['facts']['name']}, week {ctx['week'] + 1}] {d['agency_note'].strip()}"
        self.out[k] = dict(lessons=d.get("lessons", ""), playbook=self._read("agency_playbook.md") if self.memory else "")
        return d

    def after_action(self, k, view, ctx, raw, plan):
        for a in plan["new_ads"]:
            self.exps.setdefault(k, []).append(dict(week=ctx["week"], ad=a["id"], angle=a["angle"], format=a["format"], adset=a["adset"], prediction=a.get("prediction", 0), hypothesis=a.get("hypothesis", "")))

    def end_of_week(self, n):
        """Every fourth week a cheaper model tidies the shared playbook, like sleep. In between, notes are appended."""
        if self.memory == "facts": self.shared = {k: self.pending[k] for k in sorted(self.pending)}      # others see it from next week, whatever order calls finish in
        if not self.memory or n not in self.notes: return
        text = (self._read("agency_playbook.md") + "\n" + "\n".join(self.notes[n][k] for k in sorted(self.notes[n]))).strip()
        if n % 4 == 3:
            text = self.llm.call("consolidate", "You maintain a small agency's shared playbook. Merge duplicates, drop what later notes contradict, and separate patterns seen on two or more clients from single-client observations. Keep client names and numbers as evidence. At most 15 short lines.",
                                 text, obj(playbook=S), f"playbook week {n + 1}")["playbook"]
        self._write("agency_playbook.md", text)

    # --- words: ad copy and the client's weekly message
    def write(self, k, view, ctx, raw, plan):
        if not self.voice: return {}
        w = view["weekly"]; last = max(w); v, p = w[last], w.get(last - 1, w[last]); names = {s: x["name"] for s, x in view["sets"].items()}
        facts = {"orders last week": v["orders"], "orders the week before": p["orders"], "ad spend last week": f"₹{v['spend']:,}", "estimated profit after ads last week": f"₹{v['est_net_profit']:,}",
                 "estimated profit after ads the week before": f"₹{p['est_net_profit']:,}", "estimated COD return rate last week": f"{v['est_cod_return']:.0%}",
                 "budget changes": [f"{names[s]}: ₹{view['sets'][s]['daily_budget']:,.0f} to ₹{b:,.0f} a day" for s, b in plan["budgets"].items() if abs(b - view["sets"][s]["daily_budget"]) > 1],
                 "campaigns switched": [f"{names[s]}: {t.lower()}" for s, t in plan["set_status"].items()],
                 "ads paused": len(plan["pause_ads"]), "new ads approved": len(plan["new_ads"])}
        ads = [dict(n=i, angle=a["angle"], format=a["format"], audience=names[a["adset"]], idea=a["hypothesis"]) for i, a in enumerate(plan["new_ads"])]
        system = "You write for a D2C ad agency in India. Warm, plain, specific Indian English. No hype, no emojis. Never invent product claims, ratings, customer counts or offers; where proof is needed, leave a [bracketed placeholder] for the client to fill. The message must use only numbers from FACTS, written exactly as given."
        ask = f"""CLIENT: {view['facts']['name']} ({view['facts']['sells']})\nFACTS: {json.dumps(facts, ensure_ascii=False)}\nWHY WE ARE DOING THIS: {raw['diagnosis']}
NEW ADS TO WRITE: {json.dumps(ads, ensure_ascii=False)}

Write (1) `message`: the weekly WhatsApp update to the client, 60-110 words, lead with profit not ROAS, say what we changed and why. Take numbers only from FACTS, not from the reasoning above. (2) `copies`: for each new ad, `n`, a primary text of at most 35 words, and one line of direction for the designer."""
        sch = obj(message=S, copies=arr(obj(n=dict(type="integer"), text=S, direction=S)))
        d = self.llm.call("write", system, ask, sch, f"{k} week {ctx['week'] + 1}"); bad = stray_numbers(d["message"], facts); tries = 1
        if bad:
            d = self.llm.call("write", system, ask + f"\n\nYour last draft used numbers that are not in FACTS: {', '.join(bad)}. Rewrite without them.", sch, f"{k} week {ctx['week'] + 1} retry")
            bad = stray_numbers(d["message"], facts); tries = 2
        self.out[k].update(message=d["message"], message_check=dict(ok=not bad, stray=bad, tries=tries), copies=d["copies"])
        return {c["n"]: c["text"] for c in d["copies"]}

    def extra(self, k): return json.loads(json.dumps(self.out.get(k, {}) | dict(experiments=self.exps.get(k, []))))

def nums(t): return {x.replace(",", "").rstrip(".") for x in re.findall(r"\d[\d,]*\.?\d*", t)}
def stray_numbers(message, facts): return sorted(nums(message) - nums(json.dumps(facts, ensure_ascii=False)) - {"1", "2", "3"})

def tag_legacy(llm, clients):
    """Haiku reads the old ads' copy, because their names ("Final_v3") say nothing."""
    out = {}
    for k, c in clients.items():
        ads = [dict(id=a["id"], name=a["name"], copy=a["creative"]["body"]) for a in c.meta_ads()["data"]]
        r = llm.call("tag", "You label ad creative by its main selling angle: price_offer (discount), urgency (running out of time or stock), social_proof (reviews, customer numbers), problem_solution (names a pain, offers the fix), founder_story (origin, maker), ingredient_science (what is in it, how it works).",
                     json.dumps(ads, ensure_ascii=False), obj(tags=arr(obj(id=S, angle=enum(ANGLES)))), k)
        out[k] = {t["id"]: t["angle"] for t in r["tags"]}
    return out
