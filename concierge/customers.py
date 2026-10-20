"""Customers with stable devices, portfolios and habits, and how they change from day to day."""
import datetime as dt, random, uuid

from .catalog import CARRIERS, DEVICES, FIRST, LAST, RELEASES, START_FLOWS, SYMBOLS
from .runtime import R, ln


def make_customers(n):
    out, used = [], set()
    while len(out) < n:
        name = f"{R.choice(FIRST)} {R.choice(LAST)}"
        if name in used:
            continue
        used.add(name)
        stocks = R.randint(25, 75); cash = R.randint(3, 12)
        bonds = R.randint(5, max(5, min(35, 100 - stocks - cash - 3)))
        d = DEVICES[R.choices(range(len(DEVICES)), [3, 2, 5, 3, 4, 2])[0]]
        carrier = CARRIERS[0] if d[6] else R.choice(CARRIERS)
        trades = [{"id": i + 1, "side": R.choice(["buy", "sell"]), "symbol": R.choice(SYMBOLS),
                   "quantity": R.choice([5, 10, 15, 20, 25, 40, 50])} for i in range(R.choice([0, 1, 2, 2, 3]))]
        out.append({"id": f"cus_{R.getrandbits(32):08x}", "name": name, "first": name.split()[0], "device": d,
                    "carrier": carrier, "install": str(uuid.UUID(int=R.getrandbits(128), version=4)),
                    "wifi": R.random() < (0.9 if d[6] else 0.7), "habit": ln(1, 0.9), "chip_bias": R.betavariate(2, 2),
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


def bullets(a): return "\n".join(f"- **{k}: {v}%**" for k, v in a.items())
