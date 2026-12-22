"""Hard limits, enforced in code whatever the model asks for."""

MAX_STEP, MAX_NEW_ADS, MIN_BUDGET = 0.30, 2, 200
ANGLES = ["price_offer", "urgency", "social_proof", "problem_solution", "founder_story", "ingredient_science"]
FORMATS = ["static", "ugc_video", "carousel", "demo_video"]


def check(plan, view):
    """Return (safe plan, notes on what was changed or blocked)."""
    notes, sets, cap = [], view["sets"], view["facts"]["daily_budget_cap"]
    budgets = {}
    for m in plan.get("budget_moves", []):
        s, want = m["target"], float(m["daily_budget"])
        if s not in sets:
            notes.append(f"Unknown budget target {s}: ignored")
            continue
        cur = sets[s]["daily_budget"]
        got = max(MIN_BUDGET, min(max(want, cur * (1 - MAX_STEP)), cur * (1 + MAX_STEP)))
        if abs(got - want) > 1:
            notes.append(f"{s}: asked ₹{want:,.0f}/day, limited to ₹{got:,.0f} (max {MAX_STEP:.0%} a week)")
        budgets[s] = round(got)
    status = {}
    for m in plan.get("set_status", []):
        if m["target"] in sets:
            status[m["target"]] = m["status"]
        else:
            notes.append(f"Unknown target {m['target']}: ignored")
    on = {s: status.get(s, v["status"]) == "ACTIVE" for s, v in sets.items()}
    if not any(on.values()):
        status, on = {}, {s: v["status"] == "ACTIVE" for s, v in sets.items()}
        notes.append("Refused to pause every campaign at once")
    total = sum(budgets.get(s, v["daily_budget"]) for s, v in sets.items() if on[s])
    if total > cap:
        k = cap / total
        notes.append(f"Total ₹{total:,.0f}/day is over the client cap of ₹{cap:,.0f}: scaled down")
        for s, v in sets.items():
            if on[s]:
                budgets[s] = int(budgets.get(s, v["daily_budget"]) * k)
    new = []
    for a in plan.get("new_ads", []):
        if (
            a["adset"] not in sets
            or sets[a["adset"]]["kind"] != "meta"
            or a["angle"] not in ANGLES
            or a["format"] not in FORMATS
        ):
            notes.append("Invalid new ad: ignored")
            continue
        if len(new) == MAX_NEW_ADS:
            notes.append(f"Only {MAX_NEW_ADS} new ads a week: extra ignored")
            break
        new.append(a)
    pause, live = (
        [],
        {s: [i for i, a in view["ads"].items() if a["adset"] == s and a["status"] == "ACTIVE"] for s in sets},
    )
    for i in plan.get("pause_ads", []):
        a = view["ads"].get(i)
        if not a:
            notes.append(f"Unknown ad {i}: ignored")
            continue
        if len(live[a["adset"]]) + sum(n["adset"] == a["adset"] for n in new) <= 1:
            notes.append(f"Kept {i}: it is the last live ad in {a['adset']}")
            continue
        if i in live[a["adset"]]:
            live[a["adset"]].remove(i)
            pause.append(i)
    return dict(budgets=budgets, set_status=status, pause_ads=pause, new_ads=new), notes
