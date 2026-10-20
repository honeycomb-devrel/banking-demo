"""What a customer says at each step of a flow, and what the agents answer (one `plan` per turn)."""
from .customers import alloc, bullets
from .runtime import R, jd
from .catalog import GENERAL_Q


def plan_for(step, c, conv, day):
    chip = R.random() < c["chip_bias"]
    a = alloc(c, day)
    name = f"Sure, {c['first']}. " if R.random() < .2 else ""
    p = {"step": step, "chip": chip, "agent": None, "tool": None, "args": {}, "result": "", "srv": {}}

    def route(agent, user, q, tool=None, args=None, result="", spec="", final="", what="", srv=None):
        p.update(agent=agent, user=user, question=q, tool=tool, args=args or {}, result=result,
                 spec_answer=spec, final_answer=name + final, what=what, srv=srv or {})
        return p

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
        d = conv.get("tdir") or R.choice(["in", "in", "out"]); amt = R.choice([100, 150, 250, 300, 400, 500, 750, 1000])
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

