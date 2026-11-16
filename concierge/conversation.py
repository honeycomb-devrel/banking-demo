"""One conversation: app launch, then turns until the script ends or the user leaves."""
import copy, uuid
from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from common.timeutil import fmt_utc
from . import beats
from .catalog import AGENT_BUG_OUTCOME, AGENT_BUG_TOOL, CHIPS, FLOWS, OUTCOMES, QUEUE_TOOLS, RUNAWAY_FLOW, RUNAWAY_OUTCOME, STEP_INTENT
from .customers import alloc, app_version
from .evals import emit_evals
from .runtime import BO, INTERNAL, SPANS, R, _res, Ids, hexid, leaf, ln, log, logger_for, ms, tracer, with_marker
from .script import plan_for
from .turn import Turn, msg_asst, msg_user


APPLIED_OUTCOMES = ("ok", "slow_but_ok", "provider_429_retry")  # the outcomes in which the tool call of the turn succeeded


def issue_ticket(plan, conv, c, day):
    """The confirm tools (QUEUE_TOOLS) that worked put their work on a queue and answer at once with a ticket (issue #35). Adds the ticket to the plan: what the
    back office will do (`kind` and its data), and the id in the tool result and both answers. Draws only from BO, so the conversations are the same without it."""
    step = plan["step"]
    if step == "trades_confirm":
        trade, qty = conv["change"]
        what = {"kind": "trade", "side": trade["side"], "symbol": trade["symbol"], "qty": qty}
    elif step == "transfer_confirm":
        direction, amount = conv["transfer"]
        what = {"kind": "transfer", "direction": direction, "amount": amount}
    else:
        a, target = alloc(c, day), conv["rb"].get("target", {})
        moves = {k: target[k] - a[k] for k in a if target.get(k, a[k]) != a[k]}
        if not moves:
            return
        what = {"kind": "rebalance", "moves": moves}
    tid = f"TKT-{BO.getrandbits(32):08X}"
    plan["ticket"] = {"id": tid, "queue": QUEUE_TOOLS[plan["tool"]], **what}
    plan["result"] += f" Queued as ticket {tid}."
    plan["spec_answer"] += f" Your ticket is {tid}."
    plan["final_answer"] += f" Your ticket is {tid}."


def choose_outcome(plan, t, ver, conv, runaway):
    """The outcome of a turn: the normal weights, changed by the stories in force at time t."""
    w = beats.outcome_weights(t, ver, OUTCOMES)
    o = R.choices(list(w), list(w.values()))[0]
    p_to = beats.tool_timeout(t, plan["tool"])
    if p_to and o == "ok" and R.random() < p_to:
        o = "tool_timeout_recovered"
    if o == "ok" and plan["tool"] == AGENT_BUG_TOOL and (p_bug := beats.agent_bug(t)) and R.random() < p_bug:
        o = AGENT_BUG_OUTCOME
    if o.startswith("tool_timeout") and not plan["tool"]:
        o = "ok"  # a timeout needs a tool call
    if runaway and "runaway" not in conv and o == "abandoned":
        o = "ok"  # the user stays until the runaway turn
    return o


def run_turn(conv, c, step, plan, o, t, day):
    """Build one turn of the conversation (its trace, evaluation records, feedback tap) and record it in conv. Returns the Turn."""
    tr, lg, cli_attrs, scr = conv["cli"]
    if plan["tool"] in QUEUE_TOOLS and o in APPLIED_OUTCOMES:
        issue_ticket(plan, conv, c, day)
    turn = Turn({}, conv, plan, o, t).run(tr, lg, cli_attrs)
    if turn.ticket:
        conv["tickets"].append({**plan["ticket"], **turn.ticket, "answer_at": turn.client_end})
    if o != "abandoned":
        emit_evals(turn)
    conv["turns"].append((t, turn.client_end, STEP_INTENT[step], "chip" if plan["user"].startswith(CHIPS) else "text", o,
                          plan["user"], plan["final_answer"] if turn.answered else ""))
    if step == "trades_confirm" and o in APPLIED_OUTCOMES:  # the tool ran, so a later "pending trades" shows the new quantity
        trade, quantity = conv["change"]
        trade["quantity"] = quantity
    if turn.answered:
        conv["hist"] += [msg_user(plan["user"]), msg_asst(plan["final_answer"])]
    # feedback tap
    if turn.answered and R.random() < (.05 if o == "ok" else .3):
        down = R.random() < (.2 if o == "ok" else .8)
        ft = turn.client_end + ms(R.uniform(2000, 20000))  # the real tap; the record is stamped at the end of the client span it rates
        log(lg, turn.client_end, "", SeverityNumber.UNSPECIFIED, {"event.name": "gen_ai.evaluation.result", **scr, "gen_ai.conversation.id": conv["id"],
            "gen_ai.evaluation.name": "user_feedback", "gen_ai.evaluation.score.label": "down" if down else "up",
            "gen_ai.evaluation.score.value": 0 if down else 1, "app.feedback.tapped_at_unix_nano": ft}, turn.client)
    if step == RUNAWAY_FLOW:
        conv["runaway"] = {**turn.info, "turn": len(conv["turns"]) - 1, "start": t, "end": turn.client_end}
    return turn


def add_status_turn(conv, at, t_max):
    """The customer asks where the ticket they were just given stands (issue #43): one more turn at the end of the conversation, built after the back
    office has run, because the answer is what the back office did with the ticket at the moment the tool reads it. `at(t)` -> (state, info) is that
    knowledge (backoffice.state_at_fn). Only a conversation that ends with the confirm that issued its last ticket gets one. t_max is the latest the turn may
    end (the customer's next conversation, or the end of the window): a normal turn is over within a minute, so it needs that much room, and a turn that the
    customer abandons (60-240 s) needs 4 minutes, otherwise it becomes a normal one. Returns the turn, or None."""
    if len(conv["turns"]) >= 6 or not conv["tickets"] or conv["tickets"][-1]["answer_at"] != conv["turns"][-1][1]:
        return None
    c, day = conv["cust"], fmt_utc(conv["turns"][0][0])[:10]
    t = conv["turns"][-1][1] + ms(min(90, max(5, ln(18, .7))) * 1000)
    if t + ms(60_000) > t_max:
        return None
    conv["status"] = {"ticket": conv["tickets"][-1], "at": at}
    # this turn draws from a random state of its own (seeded from BO), so nothing built before or after it moves
    keep = R.getstate()
    try:
        R.seed(BO.getrandbits(64))
        plan = plan_for("check_ticket", c, conv, day)
        o = choose_outcome(plan, t, app_version(c, day), conv, False)
        if o == "abandoned" and t + ms(250_000) > t_max:
            o = "ok"
        return run_turn(conv, c, "check_ticket", plan, o, t, day)
    finally:
        R.setstate(keep)


def build_conv(c, t_start, runaway=False):
    """runaway: the customer also asks for a valuation of every asset at one point of the conversation, which ends in the context overflow."""
    day = fmt_utc(t_start)[:10]
    dev = c["device"]
    ver = app_version(c, day)
    conn = "wifi" if (c["wifi"] and R.random() < .95) else "cell"
    session = hexid(32)
    conv = {"id": str(uuid.UUID(int=R.getrandbits(128), version=4)), "cust": c, "conn": conn, "hist": [], "trades": copy.deepcopy(c["trades"]), "turns": [], "tickets": []}
    res = {"service.name": "concierge-android", "service.version": ver, "deployment.environment.name": "production",
           "session.id": session, "app.installation.id": c["install"], "device.manufacturer": dev[0], "device.model.name": dev[1],
           "device.model.identifier": dev[2], "os.name": "Android", "os.type": "linux", "os.version": dev[3], "android.os.api_level": dev[4],
           "os.build_id": dev[5], "network.carrier.name": c["carrier"][0], "network.carrier.mcc": c["carrier"][1],
           "network.carrier.mnc": c["carrier"][2], "network.carrier.icc": "us", "network.connection.type": conn}
    prov = with_marker(TracerProvider(resource=_res(res), id_generator=Ids(), shutdown_on_exit=False))
    prov.add_span_processor(SimpleSpanProcessor(SPANS))
    tr, lg = tracer("concierge-android", prov), logger_for(res, "concierge-android")
    conv["res"] = res
    scr = {"app.screen.name": "MainActivity"}
    url = "http://10.0.2.2:8080/chat" if dev[6] else "https://concierge.fakeco.example/chat"
    cli_attrs = {**scr, "http.request.method": "POST", "url.full": url}
    conv["cli"] = (tr, lg, cli_attrs, scr)   # what a turn added later (add_status_turn) needs
    conv["base_url"] = url.rsplit("/chat", 1)[0]   # the status requests of the app go to the same server
    # app launch, then the first tap a few seconds later
    boot = leaf(tr, "AppStart", INTERNAL, None, t_start, t_start + ms(ln(220, .3)), {"start.type": "cold"})
    log(lg, t_start, "", SeverityNumber.INFO, {"event.name": "session.start", **scr})
    t = boot + ms(R.uniform(2500, 9000))
    # script: flows chained until enough steps
    n = R.choices(range(1, 7), [.18, .34, .30, .10, .05, .03])[0]
    weights = beats.flow_weights(t, c["pref"])
    if not c["trades"]:
        weights["trades"] *= .3
    steps, bounds = [], [0]  # bounds: the step indexes where a flow starts
    while len(steps) < n:
        f = R.choices(list(weights), list(weights.values()))[0]
        fl = FLOWS[f] if (f != "trades" or c["trades"]) else FLOWS[f][:1]
        steps += fl
        bounds.append(len(steps))
    steps = steps[:n]
    if runaway:  # between two flows, or at the end; a conversation never has more than 6 turns
        steps.insert(R.choice([b for b in bounds if b <= len(steps)]), RUNAWAY_FLOW)
        steps = steps[:6] if RUNAWAY_FLOW in steps[:6] else steps[:5] + [RUNAWAY_FLOW]
    i = 0
    while i < len(steps):
        step = steps[i]
        plan = plan_for(step, c, conv, day)
        o = RUNAWAY_OUTCOME if step == RUNAWAY_FLOW else choose_outcome(plan, t, ver, conv, runaway)
        turn = run_turn(conv, c, step, plan, o, t, day)
        if o == "abandoned" or (turn.error and R.random() < .5):
            if not (runaway and "runaway" not in conv):  # a conversation with a runaway turn stays until it has happened
                break  # the user leaves
        if len(conv["turns"]) >= 6:
            break  # a conversation has at most 6 turns, also when the user keeps retrying after errors
        if not turn.error:
            i += 1  # after an error the user retries the same step
        t = turn.client_end + ms(min(90, max(5, ln(18, .7))) * 1000)
    return conv

