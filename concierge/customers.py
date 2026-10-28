"""Customers with stable devices, portfolios and habits, and how they change from day to day."""
import datetime as dt, hashlib, math, random, uuid

from .catalog import CARRIERS, DEVICES, FIRST, LAST, RELEASES, START_FLOWS, SYMBOLS
from .runtime import R, ln


INITIALS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_CUSTOMERS = len(FIRST) * len(LAST) * len(INITIALS)  # every customer has a different name: first name, middle initial, last name
HABIT_SIGMA = 0.3  # spread of the habit weights: most customers start about the same number of conversations a day, a few start several times as many


def default_customers(per_day):
    """How many customers a day of `per_day` conversations needs: one for every 1.5 conversations, 300 at least. That keeps nearly every customer at 5 or fewer a day
    (measured at 5,760 a day: 99 % of the customers who appear)."""
    return min(MAX_CUSTOMERS, max(300, round(per_day / 1.5)))


def make_customers(n):
    if n > MAX_CUSTOMERS:
        raise ValueError(f"{n} customers asked for, but there are only {MAX_CUSTOMERS} different names")
    out = []
    for k in R.sample(range(MAX_CUSTOMERS), n):  # n different names, a pure function of the seed and n
        k, last = divmod(k, len(LAST))
        initial, first = divmod(k, len(FIRST))
        name = f"{FIRST[first]} {INITIALS[initial]}. {LAST[last]}"
        stocks = R.randint(25, 75); cash = R.randint(3, 12)
        bonds = R.randint(5, max(5, min(35, 100 - stocks - cash - 3)))
        d = DEVICES[R.choices(range(len(DEVICES)), [3, 2, 5, 3, 4, 2])[0]]
        carrier = CARRIERS[0] if d[6] else R.choice(CARRIERS)
        trades = [{"id": i + 1, "side": R.choice(["buy", "sell"]), "symbol": R.choice(SYMBOLS),
                   "quantity": R.choice([5, 10, 15, 20, 25, 40, 50])} for i in range(R.choice([0, 1, 2, 2, 3]))]
        out.append({"id": f"cus_{R.getrandbits(32):08x}", "name": name, "first": name.split()[0], "device": d,
                    "carrier": carrier, "install": str(uuid.UUID(int=R.getrandbits(128), version=4)),
                    "wifi": R.random() < (0.9 if d[6] else 0.7), "habit": ln(1, HABIT_SIGMA), "chip_bias": R.betavariate(2, 2),
                    "adopt_delay": R.expovariate(1 / 3), "trades": trades,
                    "alloc": {"Stocks": stocks, "Bonds": bonds, "Cash": cash, "Real Estate": 100 - stocks - bonds - cash},
                    "pref": {k: v * R.uniform(0.5, 1.5) for k, v in START_FLOWS.items()}})
    return out


def app_version(c, day):
    d = dt.date.fromisoformat(day)
    v = RELEASES[0][0]
    for ver, rel in RELEASES:
        if dt.date.fromisoformat(rel) + dt.timedelta(days=int(c["adopt_delay"])) <= d:
            v = ver
    return v


def alloc(c, day):
    r = random.Random(f"{c['id']}:{day}")  # portfolios drift a little from day to day
    a = {k: max(1, v + r.randint(-2, 2)) for k, v in c["alloc"].items()}
    a[max(a, key=a.get)] += 100 - sum(a.values())
    return a


ASSET_WORDS = ["Northwind", "Harbor", "Summit", "Cedar", "Atlas", "Meridian", "Ironbridge", "Bluefin", "Oakridge", "Lumen", "Granite",
               "Pioneer", "Sterling", "Evergreen", "Crescent", "Vanguard Row", "Redwood", "Tidewater", "Kestrel", "Foxglove"]
ASSET_KINDS = {"Stocks": ("EQ", ["Holdings", "Systems", "Industries", "Labs", "Energy", "Foods"], (15, 420), (1, 400)),
               "Bonds": ("BD", ["Treasury 5Y", "Corporate Bond", "Municipal Bond", "Bond Fund"], (82, 108), (10, 300)),
               "Real Estate": ("RE", ["REIT", "Property Trust", "Realty Income"], (25, 160), (5, 250)),
               "Cash": ("MM", ["Money Market", "Cash Reserve"], (1, 1), (200, 5000))}


def account_id(c): return f"ACC-{random.Random(c['id'] + ':account').randrange(10**8):08d}"  # stable per customer, does not touch R


def holdings(c, day):
    """The customer's 100-200 positions on `day`: the same symbols and order every day, prices and quantities drift, a few
    positions open or close (the count moves by up to 4 and stays in 100-200)."""
    base = random.Random(f"{c['id']}:holdings")  # does not touch R, so the customer pool is the same with or without this
    size = base.randint(100, 200)
    classes, weights = list(c["alloc"]), list(c["alloc"].values())
    out, used = [], set()
    while len(out) < 200:
        cls = base.choices(classes, weights)[0]
        suffix, kinds, (plo, phi), (qlo, qhi) = ASSET_KINDS[cls]
        sym = "".join(base.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(base.choice([3, 4]))) + "-" + suffix
        if sym in used or "MOOV" in sym:
            continue
        used.add(sym)
        out.append({"asset_id": "ast_" + hashlib.md5(f"{c['id']}:{sym}".encode()).hexdigest()[:8], "symbol": sym, "name": f"{base.choice(ASSET_WORDS)} {base.choice(kinds)}", "asset_class": cls,
                    "quantity": base.randint(qlo, qhi), "price": base.uniform(plo, phi)})
    drift = random.Random(f"{c['id']}:{day}:holdings")
    n = min(200, max(100, size + drift.randint(-4, 4)))
    return [{**h, "quantity": max(1, h["quantity"] + drift.randint(-2, 2)) if h["asset_class"] != "Cash" else h["quantity"],
             "price": round(h["price"] * drift.gauss(1, .02 if h["asset_class"] in ("Stocks", "Real Estate") else .002), 2)} for h in out[:n]]


def card_account(c, day):
    """The customer's card account: a wallet with a card (ids and traits stable per customer; `funded` customers let the broker fund trades from the
    wallet and sweep cash to it) and the cash balances of `day`. Own random sources: the traffic source R is not touched."""
    r, b = random.Random(f"{c['id']}:card"), random.Random(f"{c['id']}:{day}:balances")
    ids = (f"card_{r.getrandbits(32):08x}", f"wal_{r.getrandbits(24):06x}")
    funded, floor, target = r.random() < .35, r.choice([50, 100, 200]), r.choice([500, 1000, 2000])
    invested = r.random() < .2     # fully invested: almost no brokerage cash, so a purchase or an order has to be paid for by selling something
    return {"card_id": ids[0], "wallet_id": ids[1], "funded": funded, "floor": floor, "target": target,
            "cash": round(b.lognormvariate(math.log(120 if invested else 14000), 1.0), 2), "wallet": round(b.lognormvariate(math.log(300), .9), 2),
            "mmf": round(b.lognormvariate(math.log(400), 1.3), 2)}


def price_of(symbol):
    """A stable price for a symbol the back office trades."""
    return 12 + int(hashlib.md5(symbol.encode()).hexdigest()[:6], 16) % 250


def bullets(a): return "\n".join(f"- **{k}: {v}%**" for k, v in a.items())
