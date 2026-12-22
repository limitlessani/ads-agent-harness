"""The hidden world. Nothing in harness/ may import this except through world/connectors.py.

One week per step. The world knows which creative angles really work for each brand,
which orders ads really caused, and which COD parcels will come back. Platforms and
the store only reveal what their real APIs would.
"""
import math, random
from dataclasses import dataclass, field

ANGLES = ["price_offer", "urgency", "social_proof", "problem_solution", "founder_story", "ingredient_science"]
FORMATS = ["static", "ugc_video", "carousel", "demo_video"]
WARMUP = 4            # weeks of history that exist before the harness starts
LIVE = 12             # weeks the harness runs
AD_COST = 3000        # rupees to produce one new ad
FESTIVE = {9: 1.3, 10: 1.45}          # public calendar: demand multiplier
FESTIVE_CPM = {9: 1.2, 10: 1.35}

BRANDS = {
    "nirvaah": dict(name="Nirvaah Skin", sells="skincare", aov=899, gst=.18, cogs=200, ship=65, ret=60,
                    cod=.42, rto=.33, organic=300, cap=30000, target=.92,
                    rejects=("angle", "urgency", "Founder: no countdown or last-chance language, it reads as spammy for skincare.")),
    "tapri": dict(name="Tapri & Co", sells="tea and snacks", aov=549, gst=.05, cogs=185, ship=55, ret=50,
                  cod=.46, rto=.32, organic=330, cap=17000, target=.95,
                  rejects=("angle", "founder_story", "Client: the founder does not want to appear in or be the subject of ads.")),
    "loomkin": dict(name="Loomkin", sells="kidswear", aov=1299, gst=.05, cogs=480, ship=70, ret=70,
                    cod=.50, rto=.40, organic=230, cap=34000, target=.95,
                    rejects=("format", "demo_video", "Client: no demo videos, we cannot film children for product demos.")),
}
# audience: cpm mult, cvr mult, COD shift, RTO mult, share of attributed orders that ads really caused, scale
ADSETS = {
    "metro":  dict(label="Prospecting | Metro", cpm=1.15, cvr=1.0, cod=-.10, rto=.85, incr=.90, scale=.30, share=.30),
    "tier23": dict(label="Prospecting | Tier 2-3", cpm=.75, cvr=.88, cod=.15, rto=1.22, incr=.92, scale=.30, share=.22),
    "retarget": dict(label="Retargeting | 30d visitors", cpm=1.5, cvr=1.7, cod=-.02, rto=.95, incr=.35, scale=.10, share=.13),
}
GOOGLE = {
    "brand_search": dict(label="Search | Brand", eff=1.9, cod=-.08, rto=.9, incr=.15, scale=.05, share=.06),
    "nonbrand": dict(label="Search | Generic", eff=.95, cod=-.05, rto=.95, incr=.85, scale=.12, share=.12),
    "pmax": dict(label="PMax | All products", eff=1.25, cod=.02, rto=1.0, incr=.55, scale=.15, share=.17),
}

def rng(*key): return random.Random("|".join(map(str, key)))
def poisson(r, lam):
    if lam <= 0: return 0
    if lam > 60: return max(0, round(r.gauss(lam, math.sqrt(lam))))
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= r.random()
        if p <= L: return k
        k += 1
def clip(x, a, b): return max(a, min(b, x))

@dataclass
class Ad:
    id: str; adset: str; angle: str; fmt: str; name: str; copy: str
    quality: float; born: int; status: str = "ACTIVE"; cum: float = 0.0

@dataclass
class Order:
    id: str; week: int; day: int; pay: str; value: float; utm: dict; caused: bool
    fate: str; resolved: int          # hidden until `resolved` week has passed
    tier: str = "metro"

@dataclass
class Brand:
    key: str; cfg: dict; truth: dict
    ads: dict = field(default_factory=dict)
    budgets: dict = field(default_factory=dict)     # daily rupees, per ad set / campaign
    paused: set = field(default_factory=set)
    orders: list = field(default_factory=list)
    stats: list = field(default_factory=list)       # platform-reported rows
    ledger: list = field(default_factory=list)      # hidden weekly truth
    n: int = 0

LEGACY = {
 "price_offer": ("Sale_static_FINAL", "Flat 10% off sitewide. Same product, smaller bill. Shop the offer."),
 "urgency": ("lastchance v3", "Only a few hours left. Once this batch is gone, it's gone."),
 "social_proof": ("reviews_new", "12,000 repeat customers and a 4.7 rating. See what they say."),
 "problem_solution": ("pain pt - edit2", "Tired of buying things that don't last or don't work? Here is the fix."),
 "founder_story": ("Founder video cut 1", "I started this from my kitchen because nobody made what I wanted for my family."),
 "ingredient_science": ("whats inside_v2", "What goes in, how much of it, and why. Every input listed and tested."),
}

class World:
    def __init__(self, seed, brands=None):
        self.seed, self.week = seed, 0
        g = rng(seed, "global")
        # Half of each angle's effect is shared across brands, half is the brand's own.
        shared = {a: (g.gauss(0, .16), g.gauss(0, .20)) for a in ANGLES}
        discount_trap = {b: rng(seed, b, "trap").random() < .7 for b in BRANDS}
        shock = g.choice([7, 8, 11, 12]); self.shock = {shock: 1.45, shock + 1: 1.3}
        self.brands = {}
        for k in (brands or BRANDS):
            c, r = BRANDS[k], rng(seed, k, "truth")
            angle = {}
            for a in ANGLES:
                ctr = math.exp(shared[a][0] + r.gauss(0, .16)); cvr = math.exp(shared[a][1] + r.gauss(0, .20))
                cod, rto = r.gauss(0, .04), math.exp(r.gauss(0, .10))
                if a in ("price_offer", "urgency"):
                    ctr *= 1.12
                    if discount_trap[k]: cvr *= 1.15; cod += .17; rto *= 1.30
                angle[a] = dict(ctr=ctr, cvr=cvr, cod=cod, rto=rto)
            fmt = {f: math.exp(r.gauss(0, .14)) for f in FORMATS}
            b = Brand(k, c, dict(angle=angle, fmt=fmt)); self.brands[k] = b
            mean = self._contrib(b, c["cod"], c["rto"], 1.0)
            b.truth["epr"] = 1 / (c["target"] * mean)      # caused+claimed orders per rupee at zero saturation
            b.truth["epr"] *= 2.15                          # offsets average saturation and fatigue
            for s, a in ADSETS.items(): b.budgets[s] = round(c["cap"] * .75 * a["share"], -1)
            for s, a in GOOGLE.items(): b.budgets[s] = round(c["cap"] * .75 * a["share"], -1)
            pool = ANGLES[:]; r.shuffle(pool)
            for i, s in enumerate(list(ADSETS) * 2):
                a = pool[i % 6]; nm, cp = LEGACY[a]
                self._add(b, s, a, r.choice(FORMATS), nm, cp)
        for _ in range(WARMUP): self.step()

    # ---- hidden economics
    def _unit(self, c, disc):
        rev = c["aov"] * disc / (1 + c["gst"])
        return rev - c["cogs"] - c["ship"], -(c["ship"] + c["ret"] + 20)   # delivered, returned
    def _contrib(self, b, cod, rto, disc, shock=1.0):
        d, x = self._unit(b.cfg, disc); fee = .02 * b.cfg["aov"] * disc
        r = clip(rto * shock, .02, .85)
        return (1 - cod) * (.95 * d + .05 * x - fee) + cod * ((1 - r) * (d - 35) + r * x)
    def _add(self, b, adset, angle, fmt, name, copy):
        b.n += 1
        q = math.exp(rng(self.seed, b.key, "q", b.n).gauss(0, .13))
        ad = Ad(f"{b.key}-ad{b.n:02d}", adset, angle, fmt, name, copy, q, self.week); b.ads[ad.id] = ad
        return ad

    def _groups(self, b, week, budgets=None, paused=None, ads=None):
        """Expected attributed orders and quality of those orders, per ad and per campaign."""
        budgets, paused = budgets or b.budgets, b.paused if paused is None else paused
        ads = list(b.ads.values()) if ads is None else ads
        c, out = b.cfg, []
        dem, cpmx, sh = FESTIVE.get(week, 1), FESTIVE_CPM.get(week, 1), self.shock.get(week, 1)
        epr, cap7 = b.truth["epr"], c["cap"] * 7
        for s, A in ADSETS.items():
            live = [a for a in ads if a.adset == s and a.status == "ACTIVE"]
            if s in paused or not live or budgets[s] <= 0: continue
            spend = budgets[s] * 7; sat = (1 + spend / (A["scale"] * cap7)) ** -.65
            e = []
            for a in live:
                t = b.truth["angle"][a.angle]; fat = max(.3, math.exp(-a.cum / (c["cap"] * 5.5)))
                e.append((t["ctr"] * t["cvr"] * b.truth["fmt"][a.fmt] * a.quality * fat, t, fat))
            w = [x[0] ** 1.5 for x in e]; W = sum(w)       # the platform favours what converts, not what profits
            for a, (eff, t, fat), wi in zip(live, e, w):
                sp = spend * wi / W
                cod = clip(c["cod"] + A["cod"] + t["cod"], .05, .9)
                rto = clip(c["rto"] * A["rto"] * t["rto"], .03, .8)
                out.append(dict(kind="meta", id=a.id, set=s, spend=sp, conv=sp * epr * eff * sat * A["cvr"] / A["cpm"] * dem / cpmx,
                    incr=A["incr"], cod=cod, rto=rto, disc=.9 if a.angle == "price_offer" else 1, shock=sh if s == "tier23" else 1 + (sh - 1) * .4,
                    cpm=190 * A["cpm"] * cpmx, ctr=.013 * t["ctr"] * b.truth["fmt"][a.fmt] * a.quality * fat, tier=s))
        for s, G in GOOGLE.items():
            if s in paused or budgets[s] <= 0: continue
            spend = budgets[s] * 7; sat = (1 + spend / (G["scale"] * cap7)) ** -.65
            out.append(dict(kind="google", id=s, set=s, spend=spend, conv=spend * epr * G["eff"] * sat * dem / cpmx * .95,
                incr=G["incr"], cod=clip(c["cod"] + G["cod"], .05, .9), rto=c["rto"] * G["rto"], disc=1, shock=1 + (sh - 1) * .4,
                cpm=420 * cpmx, ctr=.04, tier="metro"))
        return out
    def expected_profit(self, b, week, **kw):
        """Noise-free profit the ads add this week: what they cause minus what they cost."""
        return sum(g["conv"] * g["incr"] * self._contrib(b, g["cod"], g["rto"], g["disc"], g["shock"]) - g["spend"]
                   for g in self._groups(b, week, **kw))

    # ---- one week passes
    def step(self):
        w = self.week
        for b in self.brands.values():
            c, r = b.cfg, rng(self.seed, b.key, "week", w)
            exp_ads = self.expected_profit(b, w); groups = self._groups(b, w)
            base = poisson(rng(self.seed, b.key, "org", w), c["organic"] * FESTIVE.get(w, 1))
            org = [self._order(b, w, i, rng(self.seed, b.key, "org", w, i), c["cod"] - .05, c["rto"] * .9,
                               1, 1 + (self.shock.get(w, 1) - 1) * .4, False, "metro" if i % 3 else "tier23") for i in range(base)]
            free = org[:]; r.shuffle(free); new = []
            for g in groups:
                q = rng(self.seed, b.key, "g", w, g["id"])
                caused = poisson(q, g["conv"] * g["incr"]); claimed = min(poisson(q, g["conv"] * (1 - g["incr"])), len(free))
                mine = [self._order(b, w, 0, q, g["cod"], g["rto"], g["disc"], g["shock"], True, g["tier"]) for _ in range(caused)]
                mine += [free.pop() for _ in range(claimed)]
                for o in mine:
                    if o.caused: new.append(o)
                    o.utm = self._utm(q, g)
                val = sum(o.value for o in mine); over = 1.12 if g["kind"] == "meta" else 1.04   # view-through and modelled extras
                imp = g["spend"] / g["cpm"] * 1000
                b.stats.append(dict(week=w, kind=g["kind"], id=g["id"], set=g["set"], spend=g["spend"], impressions=round(imp),
                                    clicks=poisson(q, imp * g["ctr"]), purchases=round(len(mine) * over), value=val * over))
                if g["kind"] == "meta": b.ads[g["id"]].cum += g["spend"]
            allo = org + new; r.shuffle(allo)
            for i, o in enumerate(allo): o.id = f"#{b.key[:2].upper()}{w:02d}{i:04d}"
            b.orders += allo
            spend = sum(g["spend"] for g in groups); made = sum(1 for a in b.ads.values() if a.born == w and w >= WARMUP)
            b.ledger.append(dict(week=w, spend=spend, creative=made * AD_COST, expected_ads=exp_ads - made * AD_COST,
                realised=sum(self._actual(c, o) for o in allo) - spend - made * AD_COST, orders=len(allo), caused=len(new)))
        self.week += 1
    def _actual(self, c, o):
        d, x = self._unit(c, o.value / c["aov"])
        return x if o.fate == "RTO" else d - (35 if o.pay == "COD" else .02 * o.value)
    def _order(self, b, w, i, r, cod, rto, disc, shock, caused, tier):
        pay = "COD" if r.random() < cod else "Prepaid"
        back = r.random() < (clip(rto * shock, .02, .85) if pay == "COD" else .05)
        lag = r.choice([2, 2, 3]) if back else r.choice([1, 1, 1, 2])     # returns surface later than deliveries
        return Order("", w, r.randrange(7), pay, round(b.cfg["aov"] * disc, 2), {}, caused, "RTO" if back else "Delivered", w + lag, tier)
    def _utm(self, r, g):
        if g["kind"] == "google": return dict(source="google", medium="cpc", campaign=g["id"], content=g["id"])
        src = r.choices(["meta", "facebook", "ig", "Facebook"], [80, 9, 8, 3])[0]
        return dict(source=src, medium="paid_social", campaign=g["set"], content=g["id"] if r.random() > .06 else "{{ad.id}}")
