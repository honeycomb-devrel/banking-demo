"""What a customer says at each step of a flow, and what the agents answer (one `plan` per turn)."""
import datetime as dt, random

from .customers import account_id, alloc, bullets, holdings
from .runtime import R, jd
from .catalog import GENERAL_Q

VALUATION_ASKS = ["What is each of my investments worth right now?", "Give me a valuation of every holding I have",
                  "value all my assets one by one please", "I need current values for each position in my account",
                  "Can you price everything I own, asset by asset?", "show me what every single holding is worth today"]
VALUATION_QS = ["Value every asset in account {acct}, one asset at a time, and report each valuation.",
                "List the assets of account {acct}, then get a valuation for each one.",
                "The customer wants a current valuation of each holding in account {acct}. Go through all of their assets."]
ANALYST = ["Consensus is hold; estimates were revised up slightly last quarter.", "Valuation is near its five-year average.",
           "Trades at a small premium to peers on forward earnings.", "Liquidity is high; the bid-ask spread is tight.",
           "Income is stable; the distribution has not changed in four quarters.", "Volatility is below the sector median."]


def asset_valuation(account, h, day, depth):
    """The JSON a single-asset valuation tool returns: the position, its tax lots and the last `depth` daily closes and volumes (200-420 closes are 2,200-4,600 tokens).
    Prices, lots and notes come from the traffic random source, so no two results are the same."""
    r = random.Random(R.getrandbits(64))
    d, closes, p = dt.date.fromisoformat(day), [], h["price"]
    while len(closes) < depth:  # newest first, a random walk back from today's price
        if d.weekday() < 5:
            closes.append({"d": d.isoformat(), "c": round(p, 2), "v": r.randint(20_000, 9_000_000)})
            p *= r.gauss(1, .004 if h["asset_class"] in ("Bonds", "Cash") else .013)
        d -= dt.timedelta(days=1)
    lots = [{"acquired": (dt.date.fromisoformat(day) - dt.timedelta(days=r.randint(20, 1500))).isoformat(),
             "quantity": r.randint(1, max(1, h["quantity"] // 2)), "cost_per_unit": round(h["price"] * r.uniform(.6, 1.3), 2)}
            for i in range(r.randint(1, 3))]
    return jd({"account_id": account, "asset_id": h["asset_id"], "symbol": h["symbol"], "name": h["name"], "asset_class": h["asset_class"],
               "as_of": day, "currency": "USD", "quantity": h["quantity"], "price": h["price"], "market_value": round(h["quantity"] * h["price"], 2),
               "cost_basis": round(sum(l["quantity"] * l["cost_per_unit"] for l in lots), 2),
               "valuation": {"method": r.choice(["last_close", "mid_quote", "nav"]), "pe_ratio": round(r.uniform(6, 45), 1),
                             "dividend_yield_pct": round(r.uniform(0, 5.5), 2), "beta": round(r.uniform(.3, 1.8), 2),
                             "week52_low": round(h["price"] * r.uniform(.6, .95), 2), "week52_high": round(h["price"] * r.uniform(1.05, 1.5), 2)},
               "lots": lots, "analyst_note": r.choice(ANALYST), "recent_closes": closes})


STATUS_WORDS = {"trade": "trade change", "transfer": "transfer", "rebalance": "rebalance"}
STATUS_ASKS = {"trade": ["Did my trade go through?", "Where is my trade order?", "What's the status of my trade change?"],
               "transfer": ["Where is my transfer?", "Has my transfer gone through yet?", "Any news on the money I sent?"],
               "rebalance": ["Did my rebalance finish?", "What's happening with my rebalance?", "Where is my rebalance?"]}


def in_about(s):
    return "a few seconds" if s < 5 else f"about {round(s)} seconds" if s < 90 else f"about {round(s / 60)} minutes"


def resolve_status(p, t_read):
    """The answer of check_ticket (issue #43): what the back office says about the ticket at the moment the tool reads the ticket store (`t_read`). The tool
    calls this when it runs; it fills the tool result and both answers of the plan. Returns (state, info) as backoffice.state_at_fn does. Draws nothing."""
    st = p["status"]
    tk = st["ticket"]
    state, info = st["at"](t_read)
    q, n, what = info.get("queue", {}), info["attempt"], STATUS_WORDS[tk["kind"]]
    res = {"ticket_id": tk["id"], "state": state, "attempt": n}
    if "queue.position" in q:
        res["queue_position"] = q["queue.position"]
    if "queue.eta_s" in q:
        res["eta_seconds"] = q["queue.eta_s"]
    eta = in_about(q.get("queue.eta_s", 0))
    ahead = q.get("queue.position")
    spec, final = {
        "queued": (f"Ticket {tk['id']} ({what}) is queued" + (f", with {ahead} request{'s' if ahead != 1 else ''} ahead of it" if ahead else ", next in line") + f", {eta}.",
                   f"Your {what} ({tk['id']}) is waiting in the queue" + (f", with {ahead} ahead of it" if ahead else ", and is next in line") + f". I'd expect it in {eta}."),
        "processing": (f"Ticket {tk['id']} ({what}) is being processed now (attempt {n}).", f"Your {what} ({tk['id']}) is being processed right now. It should be done in a moment."),
        "retrying": (f"Ticket {tk['id']} ({what}) hit a problem and will be retried (attempt {n}) in {eta}.",
                     f"Your {what} ({tk['id']}) ran into a problem on the first try and is being retried (attempt {n}), {eta} from now. Nothing was lost."),
        "completed": (f"Ticket {tk['id']} ({what}) is completed.", f"Good news: your {what} ({tk['id']}) is done."),
        "failed": (f"Ticket {tk['id']} ({what}) was rejected; nothing changed on the account.", f"Your {what} ({tk['id']}) was rejected, so nothing changed on your account. I can help you try again."),
        "dead_lettered": (f"Ticket {tk['id']} ({what}) failed after several attempts and waits for an operator.",
                          f"Your {what} ({tk['id']}) failed after several attempts and is waiting for our operations team to retry it. Nothing was lost."),
    }[state]
    p["result"], p["spec_answer"], p["final_answer"] = jd(res), spec, p["name"] + final
    return state, info


def plan_for(step, c, conv, day):
    chip = R.random() < c["chip_bias"]
    a = alloc(c, day)
    name = f"Sure, {c['first']}. " if R.random() < .2 else ""
    p = {"step": step, "chip": chip, "agent": None, "tool": None, "args": {}, "result": "", "srv": {}}

    def route(agent, user, q, tool=None, args=None, result="", spec="", final="", what="", srv=None):
        p.update(agent=agent, user=user, question=q, tool=tool, args=args or {}, result=result,
                 spec_answer=spec, final_answer=name + final, what=what, srv=srv or {})
        return p

    if step == "check_ticket":   # the answer is filled in by resolve_status when the tool reads the ticket
        tk = conv["status"]["ticket"]
        p.update(name=name, status=conv["status"])
        user = R.choice(STATUS_ASKS[tk["kind"]]) if R.random() < .7 else f"Check ticket {tk['id']}"
        return route("ticket", user, R.choice([f"Check the status of ticket {tk['id']}.", f"What is the state of ticket {tk['id']}?", f"The customer asks about ticket {tk['id']}. Where does it stand?"]),
                     "check_ticket", {"ticket_id": tk["id"]}, what="check your ticket", srv={"ticket.id": tk["id"]})
    if step == "portfolio":
        top = max(a, key=a.get)
        return route("portfolio", "Show my portfolio" if chip else R.choice(
            ["How is my money split up right now?", "What do I own?", "Can you show my holdings by asset class?", "show portfolio please"]),
            R.choice(["Can you show me my current portfolio holdings and asset-class breakdown?",
                      "Please give me the customer's current asset allocation.", "Show the customer's holdings by asset class."]),
            "get_portfolio_breakdown", {}, jd([{"asset_class": k, "percent": v} for k, v in a.items()]),
            R.choice([f"Here's your current portfolio breakdown by asset class:\n\n{bullets(a)}\n\nYour largest holding is {top} at {a[top]}%.",
                      f"Great! Your allocation today:\n\n{bullets(a)}\n\nThe donut chart above shows the split."]),
            R.choice([f"Here's your portfolio at a glance:\n\n{bullets(a)}\n\nWould you like to rebalance, make any trades, or transfer funds?",
                      f"{top} is your biggest slice at {a[top]}%. Here is the full picture:\n\n{bullets(a)}"]),
            "load your portfolio")
    if step == "trades_list":
        t = conv["trades"]
        txt = "You have no pending trades." if not t else f"You have {len(t)} pending trade{'s' if len(t) > 1 else ''}: " + \
            ", ".join(f"{x['side']} {x['quantity']} {x['symbol']}" for x in t) + "."
        return route("trades", "Show my pending trades" if chip else R.choice(
            ["any trades waiting?", "What trades are pending?", "Which orders haven't gone through yet?"]),
            "What are my pending trades?", "list_pending_trades", {}, jd(t),
            txt, R.choice([txt + " Tap one to change it.", "Here's what is waiting: " + txt]), "load your pending trades")
    if step == "trades_change":
        t = R.choice(conv["trades"]); newq = max(1, t["quantity"] + R.choice([-10, -5, 5, 10, 15]))
        conv["change"] = (t, newq)
        res = f"Proposed changing {t['side']} {t['symbol']} from {t['quantity']} to {newq} shares. Waiting for the customer to confirm on the card."
        return route("trades", R.choice([f"Change trade {t['id']} to {newq} shares", f"Make my {t['symbol']} order {newq} shares instead",
                                         f"can you set trade {t['id']} to {newq}?"]),
                     f"Change trade {t['id']} to {newq} shares.", "propose_trade_change", {"trade_id": t["id"], "quantity": newq}, res,
                     f"I've proposed changing the {t['symbol']} {t['side']} from {t['quantity']} to {newq} shares. Please tap Confirm on the card.",
                     "I've set that up. Tap Confirm on the card to finish the change.", "change that trade",
                     {"trade.id": t["id"], "trade.change.to_quantity": newq, "trade.change.step": "proposed"})
    if step == "trades_confirm":
        t, newq = conv["change"]
        return route("trades", R.choice(["I confirmed it", "Confirmed", "Yes, confirm the change"]),
                     f"The customer confirmed the change to trade {t['id']}.", "apply_trade_change", {"trade_id": t["id"]},
                     f"Trade {t['id']} now has quantity {newq}.", f"Done. Trade {t['id']} now has quantity {newq}.",
                     R.choice([f"All set. Your {t['symbol']} order is now {newq} shares.", f"Trade {t['id']} is updated to {newq} shares."]),
                     "apply that change", {"trade.id": t["id"], "trade.change.to_quantity": newq, "trade.change.step": "confirmed"})
    if step == "transfer_form":
        return route("transfers", "Transfer money" if chip else R.choice(["I want to move some money", "transfer funds"]),
                     "Show the customer the transfer form.", "propose_transfer", {},
                     "Showed the customer a transfer form. Waiting for them to fill it in.",
                     "The transfer form is open. Choose a direction and an amount.", "Here's the transfer form. Fill in the amount and direction.",
                     "open the transfer form", {"transfer.step": "form"})
    if step == "transfer_amount":
        d = R.choice(["in", "in", "out"]); amt = R.choice([100, 150, 250, 300, 400, 500, 750, 1000])
        conv["transfer"] = (d, amt)
        word = "Add" if d == "in" else "Withdraw"
        return route("transfers", f"{word} ${amt:,.2f} {'to' if d == 'in' else 'from'} my account.",
                     f"The customer wants to {'add' if d == 'in' else 'withdraw'} ${amt}.", "propose_transfer", {"direction": d, "amount": amt},
                     f"Proposed a {'deposit' if d == 'in' else 'withdrawal'} of ${amt:,.2f}. Waiting for the customer to confirm.",
                     f"I've proposed a {'deposit' if d == 'in' else 'withdrawal'} of ${amt:,.2f}. Please confirm it.",
                     f"Ready when you are: {'deposit' if d == 'in' else 'withdraw'} ${amt:,.2f}. Tap Confirm to send it.",
                     "prepare that transfer", {"transfer.step": "proposed"})
    if step == "transfer_confirm":
        d, amt = conv["transfer"]
        return route("transfers", R.choice(["Confirm", "Yes, go ahead", "Confirmed"]), "The customer confirmed the transfer.",
                     "apply_transfer", {"direction": d, "amount": amt}, f"{'Deposit' if d == 'in' else 'Withdrawal'} of ${amt:,.2f} submitted.",
                     f"Your {'deposit' if d == 'in' else 'withdrawal'} of ${amt:,.2f} was submitted.",
                     R.choice([f"Done. ${amt:,.2f} is on its way.", f"Your transfer of ${amt:,.2f} has been submitted."]),
                     "submit that transfer", {"transfer.step": "confirmed"})
    if step == "valuation":
        h, acct = holdings(c, day), account_id(c)
        p["holdings"], p["account_id"] = h, acct
        p["closes"] = 200 + random.Random(f"{c['id']}:closes").randrange(220)  # how many daily closes this customer's price service returns
        listing = {"account_id": acct, "assets": [{k: x[k] for k in ("asset_id", "symbol", "name")} for x in h]}
        total = sum(x["quantity"] * x["price"] for x in h)
        return route("portfolio", R.choice(VALUATION_ASKS), R.choice(VALUATION_QS).format(acct=acct),
                     "list_assets", {"account_id": acct}, jd(listing),
                     f"All {len(h)} assets are valued. Together they are worth ${total:,.2f}.",
                     f"Your {len(h)} holdings are worth ${total:,.2f} in total.", "value your assets", {"portfolio.asset_count": len(h), "account.id": acct})
    if step.startswith("rb_"):
        rb = conv.setdefault("rb", {})
        if step == "rb_start":
            return route("rebalance", "Rebalance my portfolio" if chip else R.choice(["I'd like to rebalance", "help me rebalance my portfolio"]),
                         "The customer wants to rebalance.", spec="Happy to help. First, what risk level suits you: conservative, moderate or aggressive?",
                         final="Happy to help you rebalance. What risk level suits you: conservative, moderate or aggressive?", what="start the rebalance")
        if step == "rb_risk":
            rb["risk"] = R.choice(["conservative", "moderate", "moderate", "aggressive"])
            return route("rebalance", f"Risk level: {rb['risk']}", f"Risk level: {rb['risk']}",
                         spec="Thanks. What is your time horizon: under 3 years, 3-5 years, 5-10 years, or 10+ years?",
                         final="Got it. What is your time horizon: under 3 years, 3-5 years, 5-10 years, or 10+ years?", what="continue the rebalance")
        if step == "rb_horizon":
            rb["horizon"] = R.choice(["Under 3 years", "3-5 years", "5-10 years", "10+ years"])
            return route("rebalance", f"Time horizon: {rb['horizon']}", f"Time horizon: {rb['horizon']}",
                         spec="Understood. Is there an asset class you want to leave alone?",
                         final="Understood. Is there an asset class you'd like me to leave alone?", what="continue the rebalance")
        target = {"conservative": (35, 40, 15, 10), "moderate": (55, 25, 10, 10), "aggressive": (75, 10, 5, 10)}[rb.get("risk", "moderate")]
        tgt = dict(zip(a, target))
        if step == "rb_leave":
            rb["leave"] = R.choice(["Stocks", "Bonds", "Cash", "Real Estate", None])
            if rb["leave"]:
                rest = [k for k in a if k != rb["leave"]]
                scale = (100 - a[rb["leave"]]) / sum(tgt[k] for k in rest)
                tgt = {k: round(tgt[k] * scale) if k != rb["leave"] else a[k] for k in a}
                tgt[rest[0]] += 100 - sum(tgt.values())
            rb["target"] = tgt
            moves = ", ".join(f"{k} {a[k]}% -> {tgt[k]}%" for k in a)
            res = f"Proposed rebalance ({rb.get('risk', 'moderate')}, {rb.get('horizon', '5-10 years')}): {moves}."
            return route("rebalance", f"Leave alone: {rb['leave']}" if rb["leave"] else "Leave nothing out",
                         f"Leave alone: {rb['leave'] or 'nothing'}", "propose_rebalance",
                         {"risk": rb.get("risk"), "horizon": rb.get("horizon"), "leave_alone": rb["leave"]}, res,
                         f"Here's the plan: {moves}. Please confirm to apply it.", f"Here's the proposed plan: {moves}. Shall I apply it?", "build a rebalance plan")
        n = sum(1 for k in a if rb.get("target", {}).get(k, a[k]) != a[k])
        return route("rebalance", R.choice(["Yes, rebalance", "Confirm rebalance", "Apply it"]), "The customer confirmed the rebalance.",
                     "apply_rebalance", {"proposal": "latest"}, f"Rebalance applied: {n} trades queued.",
                     f"Rebalance applied. {n} trades are queued.", R.choice([f"Done. {n} trades are queued to rebalance your portfolio.",
                                                                            "Your rebalance is on its way."]), "apply the rebalance")
    q, ans = R.choice(GENERAL_Q)  # general question: the Concierge answers itself
    p.update(user=q, question=None, spec_answer="", final_answer=ans, what="answer that")
    return p

