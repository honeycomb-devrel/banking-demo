"""One user message as one trace: the Android client, the API, the Concierge, a specialist, a tool backend."""
from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import Link, Status, StatusCode

from common.timeutil import fmt_utc
from . import beats
from .catalog import QUEUE_TOOLS, ABANDON_MS, AGENT_BUG_ANSWER, AGENT_BUG_OUTCOME, AGENT_BUG_SPEC_ANSWER, AGENT_BUGS, AGENTS, CONTEXT_LIMIT_TOKENS, DB_OUTLIVE_S, MAX_ATTR_CHARS, MAX_RECORDED_CHARS, MODEL, OVERFLOW_ERROR, PROVIDER, RUNAWAY_BATCH, RUNAWAY_OUTCOME, SYSTEM, TOOL_LIMIT_MS, TOOLS
from .runtime import BO, CLIENT, INTERNAL, PRODUCER, SERVER, R, end, jd, leaf, ln, log, ms, msg_id, start, tok, toolu, tracer
from .script import asset_valuation, resolve_status


RECOVERY = ["I'm sorry, {first}. Valuing all {n} of your holdings in one go was more than my portfolio specialist could handle, so it stopped "
            "before it finished. I can show your allocation by asset class instead, or value a smaller group, such as your ten largest positions.",
            "{first}, I couldn't finish that. You hold {n} assets, and the specialist ran out of room while valuing them one by one. "
            "Want your allocation by asset class, or a valuation of just your top positions?",
            "That was too big for me to do in one request: {n} separate valuations were more than my specialist could keep track of. "
            "I can break it up by asset class, or start with your largest holdings. Which would you like?"]


def msg_user(t): return {"role": "user", "parts": [{"type": "text", "content": t}]}
def msg_asst(t): return {"role": "assistant", "parts": [{"type": "text", "content": t}]}
def msg_call(i, n, a): return {"role": "assistant", "parts": [{"type": "tool_call", "id": i, "name": n, "arguments": a}]}
def msg_resp(i, r): return {"role": "tool", "parts": [{"type": "tool_call_response", "id": i, "response": r}]}
def msg_calls(cs): return {"role": "assistant", "parts": [{"type": "tool_call", "id": i, "name": n, "arguments": a} for i, n, a in cs]}
def out_of(m, reason): return [{**m, "finish_reason": reason}]


def recorded(msgs, cap=MAX_RECORDED_CHARS):
    """The messages as they are written on a span. When the history is longer than `cap` characters, the oldest messages are left out and
    replaced by a note that says how many (as the Strands instrumentation does); the newest messages are kept whole."""
    sizes = [len(jd(m)) for m in msgs]
    if sum(sizes) <= cap:
        return msgs
    i, used = len(msgs), 0
    while i > 1 and used + sizes[i - 1] <= cap:
        i -= 1; used += sizes[i]
    return [{"role": "system", "parts": [{"type": "text", "content": f"[instrumentation truncated {i} earlier messages]"}]}] + msgs[i:]


class Turn:
    def __init__(self, cx, conv, plan, outcome, t0):
        self.cx, self.conv, self.plan, self.outcome, self.t0 = cx, conv, plan, outcome, t0
        # a user cancel: the client root ends at cancel_at; the server notices 20-190 ms later, when the hung model call is aborted
        self.cancel_at = t0 + ms(R.uniform(*ABANDON_MS)) if outcome == "abandoned" else None
        self.abort_at = self.cancel_at + ms(R.uniform(20, 190)) if outcome == "abandoned" else None
        self.base = {"gen_ai.conversation.id": conv["id"], "gen_ai.provider.name": PROVIDER,
                     "app.customer.id": conv["cust"]["id"],
                     "app.scenario": "timeout" if outcome.startswith("tool_timeout") else RUNAWAY_OUTCOME if outcome == RUNAWAY_OUTCOME
                     else AGENT_BUG_OUTCOME if outcome == AGENT_BUG_OUTCOME else "client_abandoned" if outcome == "abandoned" else "normal"}
        self.chats = 0
        self.ticket = None  # the confirm tool put a message on a queue: {"producer": span context, "enq": end of the producer span}
        self.open, self.loops = {}, {}  # id(agent span) -> its open cycle; id(agent span) -> [cycles, tool calls]

    def chat(self, svc, agent, parent, s, msgs_in, out, reason, overhead, rl=False, stall=False, slow=1.0, system=False, fail=None, in_tok=None):
        """One model call. rl: first attempt gets HTTP 429 and is retried. stall: provider hangs until the caller gives up.
        fail: (message, type) of an HTTP 400 answer. in_tok: input tokens when msgs_in is only the recorded part of the history.
        Every model call is the first child of its own execute_event_loop_cycle, which also holds the tool calls it asks for."""
        tr = tracer(svc)
        self.cycle(svc, agent, parent, s)
        parent, s = self.open[id(parent)], s + ms(1)
        slow *= beats.chat_slow(self.t0)
        out_tok = tok(jd(out))
        in_tok = in_tok or overhead + tok(jd(msgs_in))
        a = {**self.base, "gen_ai.operation.name": "chat", "gen_ai.agent.name": agent, "gen_ai.request.model": MODEL,
             "gen_ai.response.model": MODEL, "gen_ai.request.stream": True, "gen_ai.input.messages": jd(msgs_in)}
        sp = start(tr, f"chat {MODEL}", CLIENT, parent, s, a)
        if stall:
            e = end(sp, self.abort_at, "request aborted by caller", "AbortError")
            return e
        t = s
        if fail:  # the provider rejects the request before it generates anything: no output, but the input was counted
            e = s + ms(R.uniform(400, 900))
            leaf(tr, "POST", CLIENT, sp, s + ms(2), e - ms(2), {"http.request.method": "POST", "server.address": "api.anthropic.com",
                                                               "http.response.status_code": 400}, fail[0], "400")
            sp.set_attributes({"gen_ai.usage.input_tokens": in_tok, "gen_ai.usage.output_tokens": 0,
                               "gen_ai.usage.cache_read.input_tokens": 0, "gen_ai.usage.cache_creation.input_tokens": 0})
            return end(sp, e, *fail)
        if rl:
            a1 = ms(R.uniform(60, 150)); backoff = ms(R.uniform(500, 1500))
            leaf(tr, "POST", CLIENT, sp, s + ms(2), s + ms(2) + a1,
                 {"http.request.method": "POST", "server.address": "api.anthropic.com", "http.response.status_code": 429},
                 "provider rate limit (HTTP 429)", "429")
            t = s + ms(2) + a1 + backoff
            at = ms(R.uniform(15, 40))
            dur = ms(ln(600 + 6 * out_tok, .22) * slow)
            leaf(tr, "POST", CLIENT, sp, t, t + dur - at, {"http.request.method": "POST", "server.address": "api.anthropic.com",
                                                          "http.response.status_code": 200})
            e = t + dur
        else:
            e = s + ms(ln(600 + 6 * out_tok, .22) * slow)
        sp.set_attributes({"gen_ai.output.messages": jd(out), "gen_ai.response.finish_reasons": [reason], "gen_ai.response.id": msg_id(),
                           "gen_ai.usage.input_tokens": in_tok, "gen_ai.usage.output_tokens": out_tok,
                           "gen_ai.usage.cache_read.input_tokens": 0, "gen_ai.usage.cache_creation.input_tokens": 0})
        if reason == "end_turn":
            sp.set_attribute("gen_ai.server.time_to_first_token", round(R.uniform(.3, .7), 2))
        self.chats += 1
        return end(sp, e)

    def cycle(self, svc, agent, parent, s):
        """Start the event loop cycle of agent span `parent` at s, after ending the one before it."""
        self.close_cycle(parent, s)
        self.open[id(parent)] = start(tracer(svc), "execute_event_loop_cycle", INTERNAL, parent, s, {
            **self.base, "gen_ai.operation.name": "execute_event_loop_cycle", "gen_ai.agent.name": agent})
        self.loops.setdefault(id(parent), [0, 0])[0] += 1

    def close_cycle(self, parent, t, *err):
        cyc = self.open.pop(id(parent), None)
        if cyc:
            end(cyc, t, *err)
        return cyc

    def finish(self, agent, t, *err):
        """End an agent (or tool) span: its last cycle ends at t, the agent a millisecond later, so that it lives as long as its children."""
        if self.close_cycle(agent, t, *err):
            t += ms(1)
        if id(agent) in self.loops:
            agent.set_attributes({"agent.loop.cycles": self.loops[id(agent)][0], "agent.loop.tool_calls": self.loops[id(agent)][1]})
        return end(agent, t, *err)

    def run(self, tr_cli, lg_cli, cli_attrs):
        cx, conv, p, outcome, t0 = self.cx, self.conv, self.plan, self.outcome, self.t0
        c, conn = conv["cust"], conv["conn"]
        net = lambda: ms(R.uniform(15, 70) if conn == "wifi" else R.uniform(40, 180))
        has_tool = bool(p["tool"])
        abandoned = outcome == "abandoned"
        timeout = outcome.startswith("tool_timeout") and has_tool
        runaway = outcome == RUNAWAY_OUTCOME
        keys = ["conc1"] + (["spec1"] if p["agent"] else []) + (["spec2"] if has_tool else []) + (["conc2"] if p["agent"] else [])
        rl_key = R.choice(keys) if outcome == "provider_429_retry" else None
        slow_chat = 4.0 if outcome == "slow_but_ok" and not has_tool else 1.0
        cli = start(tr_cli, "POST", CLIENT, None, t0, cli_attrs)
        log(lg_cli, t0, "chat message sent", SeverityNumber.INFO, {"app.screen.name": "MainActivity"}, cli)
        api_tr = tracer("concierge-api")
        edge = {k: v for k, v in self.base.items() if k != "gen_ai.conversation.id"}  # only agent and model spans carry the conversation id
        api = start(api_tr, "POST /chat", SERVER, cli, t0 + net(), {**edge, "http.request.method": "POST", "http.route": "/chat", "url.path": "/chat"})
        t = api.start_time
        for nm, lo, hi in (("auth.verify_token", 3, 12), ("session.load", 5, 20), ("request.validate", 1, 3)):
            d = ms(R.uniform(lo, hi))
            leaf(api_tr, nm, INTERNAL, api, t, t + d, {"app.customer.id": c["id"]})
            t += d
        t += ms(R.uniform(1, 3))
        orch = "concierge-orchestrator"
        conc = start(tracer(orch), "invoke_agent Concierge", INTERNAL, api, t, {
            **self.base, "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "Concierge", "gen_ai.request.model": MODEL,
            "gen_ai.input.messages": jd([msg_user(p["user"])]), "gen_ai.system_instructions": jd([{"type": "text", "content": SYSTEM["Concierge"]}])})
        hist = conv["hist"]
        user = msg_user(p["user"])
        conc_over = 960
        spec_err = None  # (message, type) of a specialist failure the Concierge recovers from
        answer = p["final_answer"]

        if not p["agent"]:
            t = self.chat(orch, "Concierge", conc, t, hist + [user], out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over,
                          rl_key == "conc1", abandoned, slow_chat)
        else:
            ask_name = AGENTS[p["agent"]][2]
            call_id = toolu()
            call = msg_call(call_id, ask_name, {"question": p["question"]})
            t = self.chat(orch, "Concierge", conc, t, hist + [user], out_of(call, "tool_use"), "tool_use", conc_over,
                          rl_key == "conc1", abandoned)
            if not abandoned:
                aname, sname, _ = AGENTS[p["agent"]]
                t += ms(1)
                self.loops[id(conc)][1] += 1
                ask = start(tracer(orch), f"execute_tool {ask_name}", INTERNAL, self.open[id(conc)], t, {
                    **self.base, "gen_ai.operation.name": "execute_tool", "gen_ai.agent.name": "Concierge", "gen_ai.tool.name": ask_name,
                    "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": jd({"question": p["question"]})})
                spec = start(tracer(sname), f"invoke_agent {aname}", INTERNAL, ask, t, {
                    **self.base, "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": aname, "gen_ai.request.model": MODEL,
                    "gen_ai.input.messages": jd([msg_user(p["question"])]), "gen_ai.system_instructions": jd([{"type": "text", "content": SYSTEM[aname]}])})
                spec_over = 620
                if not has_tool:
                    t = self.chat(sname, aname, spec, t, [msg_user(p["question"])], out_of(msg_asst(p["spec_answer"]), "end_turn"),
                                  "end_turn", spec_over, rl_key == "spec1", slow=slow_chat)
                elif runaway:
                    t, spec_err = self.runaway(sname, aname, spec, t, spec_over)
                    if spec_err:  # the specialist failed and says so in its answer; its parent, the Concierge, handles the failure and still answers
                        spec.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(
                            f"I couldn't finish valuing your {len(p['holdings'])} holdings: the conversation grew past the model's context window."), "end_turn")))
                        t = self.finish(spec, t + ms(R.uniform(1, 3)), *spec_err)
                        t = end(ask, t + ms(R.uniform(1, 3)), *spec_err)
                        answer = p["final_answer"] = R.choice(RECOVERY).format(first=conv["cust"]["first"], n=len(p["holdings"]))
                        t = self.chat(orch, "Concierge", conc, t + ms(1), hist + [user, call, msg_resp(call_id, f"{spec_err[1]}: {spec_err[0]}")],
                                      out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over, rl_key == "conc2")
                else:
                    tcall_id = toolu()
                    tcall = msg_call(tcall_id, p["tool"], p["args"])
                    t = self.chat(sname, aname, spec, t, [msg_user(p["question"])], out_of(tcall, "tool_use"), "tool_use", spec_over, rl_key == "spec1")
                    t += ms(1)
                    t, terr = self.tool(sname, aname, spec, t, tcall_id, timeout)
                    if outcome == AGENT_BUG_OUTCOME:
                        # the tool returned; the specialist's own code that totals the positions throws. The exception is recorded once, on the cycle it
                        # happened in; no second model call is made, the agent loop answers with the failure, and the agents above it carry no error.
                        etype, emsg, frames = R.choice(AGENT_BUGS)
                        t += ms(R.uniform(2, 8))
                        self.close_cycle(spec, t, f"{etype}: {emsg}", etype, "\n".join([f"{etype}: {emsg}"] + frames))
                        t += ms(R.uniform(1, 3))
                        p["spec_answer"] = AGENT_BUG_SPEC_ANSWER.format(type=etype, message=emsg)
                        p["final_answer"] = answer = AGENT_BUG_ANSWER.format(first=c["first"])
                    else:
                        result = terr[0] if terr else p["result"]  # a timeout is the tool result; the specialist says so in its answer
                        sa = p["spec_answer"] if not terr else f"Sorry, I couldn't {p['what']} just now. The request timed out, so please try again in a moment."
                        answer = p["final_answer"] if not terr else f"Sorry, I couldn't {p['what']} right now. Please try again in a moment."
                        p["spec_answer"], p["final_answer"] = sa, answer
                        t = self.chat(sname, aname, spec, t, [msg_user(p["question"]), tcall, msg_resp(tcall_id, result)],
                                      out_of(msg_asst(sa), "end_turn"), "end_turn", spec_over, rl_key == "spec2")
                if not spec_err:
                    spec.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(p["spec_answer"]), "end_turn")))
                    ask.set_attributes({"gen_ai.tool.call.result": p["spec_answer"]})
                    t = self.finish(spec, t); end(ask, t)
                    t = self.chat(orch, "Concierge", conc, t + ms(1), hist + [user, call, msg_resp(call_id, p["spec_answer"])],
                                  out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over, rl_key == "conc2")
        # close the chain
        if abandoned:
            # the client root ends first; the server spans end after it, innermost first
            t = self.finish(conc, self.abort_at, "request cancelled by client", "CancelledError")
            api.set_attribute("http.response.status_code", 499)
            end(api, t + ms(R.uniform(1, 3)), "client closed request", "ClientClosedRequest")
            cerr = ("Canceled", "java.io.IOException")
            e = self.cancel_at
        else:
            conc.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(answer), "end_turn")))
            t = self.finish(conc, t + ms(R.uniform(1, 3)))
            t += ms(R.uniform(1, 4))
            api.set_attribute("http.response.status_code", 200)
            end(api, t)
            e = t + net() + ms(R.uniform(15, 60))
            cerr = None
        if cerr:
            cli.set_attribute("error.type", cerr[1])
            cli.set_status(Status(StatusCode.ERROR, cerr[0]))
            cli.add_event("exception", {"exception.type": cerr[1], "exception.message": cerr[0]}, timestamp=e)
            log(lg_cli, e, "chat request failed: IOException", SeverityNumber.ERROR, {"app.screen.name": "MainActivity"}, cli)
        else:
            cli.set_attribute("http.response.status_code", 200)
            log(lg_cli, e, "chat reply complete", SeverityNumber.INFO, {"app.screen.name": "MainActivity"}, cli)
        end(cli, e)
        self.client, self.agent_span, self.client_end, self.error = cli, conc, e, bool(cerr)
        self.answered = not cerr
        return self

    def runaway(self, sname, aname, spec, t, over):
        """The specialist lists the customer's assets, then values them in batches: one model call asks for RUNAWAY_BATCH valuations at
        once, the tools run side by side, and the next model call reads all the results and asks for the next batch. Every model call
        counts the whole history so far (prompt, every earlier request and each result as a message of its own), so input tokens climb
        until a call is over CONTEXT_LIMIT_TOKENS and the provider rejects it. The span records the newest messages (see `recorded`).
        Returns (end, (message, type)); the error travels up like a tool timeout does."""
        p = self.plan
        acct, day = p["account_id"], fmt_utc(self.t0)[:10]
        msgs = [msg_user(p["question"])]
        valuations = [("get_asset_valuation", {"account_id": acct, "asset_id": h["asset_id"]}, asset_valuation(acct, h, day, p["closes"]),
                       {"asset.id": h["asset_id"], "asset.symbol": h["symbol"], "account.id": acct}) for h in p["holdings"]]
        batches = [[("list_assets", {"account_id": acct}, p["result"], p["srv"])]] + [valuations[i:i + RUNAWAY_BATCH] for i in range(0, len(valuations), RUNAWAY_BATCH)]
        self.info = {"assets": len(p["holdings"]), "calls": 0, "tool_calls": 0, "input_tokens": []}
        for batch in batches + [None]:  # None: the final answer, if the context ever survived every asset
            in_tok = over + tok(jd(msgs))
            fail = (f"prompt is too long: {in_tok} tokens > {CONTEXT_LIMIT_TOKENS} maximum", OVERFLOW_ERROR) if in_tok > CONTEXT_LIMIT_TOKENS else None
            shown = recorded(msgs)
            if len(jd(shown)) > MAX_ATTR_CHARS:
                raise ValueError(f"recorded history of {len(jd(shown))} characters does not fit in a span attribute (limit {MAX_ATTR_CHARS})")
            if batch:
                ids = [toolu() for _ in batch]
                call = msg_calls([(i, name, args) for i, (name, args, _, _) in zip(ids, batch)])
                reply, reason = out_of(call, "tool_use"), "tool_use"
            else:
                reply, reason = out_of(msg_asst(p["spec_answer"]), "end_turn"), "end_turn"
            # model calls get slower with the size of the prompt: about 1 s per 200k tokens on top of the usual latency
            t = self.chat(sname, aname, spec, t, shown, reply, reason, over, slow=1 + in_tok / 200_000, fail=fail, in_tok=in_tok)
            self.info["calls"] += 1; self.info["input_tokens"].append(in_tok)
            if fail or not batch:
                return t, fail
            # the tools of one batch run side by side; the next model call starts when the slowest one is back
            ends = [self.tool(sname, aname, spec, t + ms(1 + R.uniform(0, 4)), i, False, {"tool": name, "args": args, "result": result, "srv": srv})[0]
                    for i, (name, args, result, srv) in zip(ids, batch)]
            t = max(ends)
            self.info["tool_calls"] += len(batch)
            msgs += [call] + [msg_resp(i, b[2]) for i, b in zip(ids, batch)]

    def read_ticket(self, srv, svc, p, a, b, db_attrs, op, table):
        """The work of the check_ticket backend between a and b: read the ticket, and look at what its state needs: the queue lag and the worker heartbeat of a
        waiting or running ticket, the ledger record of a completed one. The state is what the back office says at the moment the read starts (srv.start_time)."""
        state, info = resolve_status(p, srv.start_time)
        q = info.get("queue", {})
        srv.set_attributes({"ticket.state": state, "queue.attempt": info["attempt"], **q})
        parts = [("db", 3)] + ([("lag", 2), ("heartbeat", 1)] if state in ("queued", "retrying", "processing") else [("ledger", 2)] if state == "completed" else [])
        unit, c = (b - a) / sum(w for _, w in parts), a
        for name, w in parts:
            e = b if name == parts[-1][0] else int(c + unit * w)
            k = (e - c) // 8
            if name == "db":
                leaf(tracer(svc), f"{op} {table}", CLIENT, srv, c, e, {**db_attrs, "ticket.state": state})
            elif name == "lag":
                lag = start(tracer(svc), "GET /v1/consumer-groups/{group}/lag", CLIENT, srv, c, {"http.request.method": "GET", "server.address": "ops-queue"})
                leaf(tracer("ops-queue"), "consumer_group.lag", SERVER, lag, c + k, e - k, {"messaging.destination.name": p["status"]["ticket"]["queue"], **q})
                end(lag, e)
            elif name == "heartbeat":
                leaf(tracer(svc), "SELECT worker_heartbeats", CLIENT, srv, c, e, {"db.system.name": "postgresql", "db.operation.name": "SELECT", "db.collection.name": "worker_heartbeats"})
            else:
                lc = start(tracer(svc), "GET /v1/ledger/records", CLIENT, srv, c, {"http.request.method": "GET", "server.address": "ledger-service"})
                ls = start(tracer("ledger-service"), "ledger.lookup", SERVER, lc, c + k, {"http.request.method": "GET"})
                leaf(tracer("ledger-service"), "SELECT ledger_entries", CLIENT, ls, c + 2 * k, e - 2 * k, {"db.system.name": "postgresql", "db.operation.name": "SELECT", "db.collection.name": "ledger_entries"})
                end(ls, e - k)
                end(lc, e)
            c = e

    def tool(self, sname, aname, spec, s, call_id, timeout, p=None):
        """execute_tool in the specialist -> CLIENT call -> tool backend SERVER span -> DB span. Returns (end, error).
        p: the call to make (tool, args, result, srv); default is the tool of the turn's plan."""
        p, outcome = p or self.plan, self.outcome
        svc, method, route_, op, table, stmt, median = TOOLS[p["tool"]]
        if timeout:
            d = ms(TOOL_LIMIT_MS + R.uniform(5, 25))
        elif outcome == "slow_but_ok":
            d = ms(R.uniform(2000, 6000))
        else:
            d = ms(max(4, ln(median, .5) * beats.tool_slow(self.t0, p["tool"])))
        e = s + d
        o = lambda x: min(ms(x), d // 25)  # small offsets, shrunk for very short calls
        self.loops[id(spec)][1] += 1
        tool_sp = start(tracer(sname), f"execute_tool {p['tool']}", INTERNAL, self.open[id(spec)], s, {
            **self.base, "gen_ai.operation.name": "execute_tool", "gen_ai.agent.name": aname, "gen_ai.tool.name": p["tool"],
            "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": jd(p["args"])})
        http = start(tracer(sname), method, CLIENT, tool_sp, s + o(.5), {"http.request.method": method, "http.route": route_, "server.address": svc})
        status = p.get("status")   # check_ticket (issue #43): it reads a ticket, linked to the queue put that made it, and puts nothing on a queue
        srv = start(tracer(svc), f"{method} {route_}", SERVER, http, s + o(1), {"http.request.method": method, "http.route": route_,
                                                                                "app.customer.id": self.conv["cust"]["id"], **p["srv"]},
                    [Link(status["ticket"]["producer"])] if status else None)
        srv_e = e - (o(1) if timeout else o(1.5))
        queue, ticket = QUEUE_TOOLS.get(p["tool"]), p.get("ticket")   # a confirm tool that worked hands its work to a queue (issue #35); no draw from R
        pd = min(ms(4), d // 10) if ticket else 0   # the time of the queue put, at the end of the handler
        db_e = srv_e - o(1) - pd
        db_attrs = {"db.system.name": "postgresql", "db.operation.name": op, "db.collection.name": table, "db.query.text": stmt}
        if timeout:
            # the handler sees the caller hang up and ends with 499; the query has no statement timeout, so it runs on and ends minutes later, not as an error
            db_s = srv.start_time + o(.5)
            leaf(tracer(svc), f"{op} {table}", CLIENT, srv, db_s, db_s + ms(R.uniform(*DB_OUTLIVE_S) * 1000), {**db_attrs, "app.outlived_cancelled_parent": True})
            srv.set_attribute("http.response.status_code", 499)
            end(srv, srv_e, "client closed request", "ClientClosedRequest")
            end(http, e - o(.2), "no response within tool limit", "ToolTimeoutError")
            msg = f"ToolTimeoutError: tool {p['tool']} did not finish within {TOOL_LIMIT_MS} ms"
            tool_sp.set_attribute("gen_ai.tool.call.arguments", jd(p["args"]))
            end(tool_sp, e, msg, "ToolTimeoutError")
            return e, (msg, "ToolTimeoutError")
        if status:
            self.read_ticket(srv, svc, p, srv.start_time + o(.5), db_e, db_attrs, op, table)
        else:
            leaf(tracer(svc), f"{op} {table}", CLIENT, srv, srv.start_time + o(.5), db_e, db_attrs)
        if ticket:
            pub = start(tracer(svc, bo=True), f"publish {queue}", PRODUCER, srv, db_e, {
                "messaging.system": "kafka", "messaging.destination.name": queue, "messaging.operation.type": "publish",
                "messaging.message.id": f"msg-{BO.getrandbits(48):012x}", "messaging.kafka.message.key": self.conv["cust"]["id"],
                "ticket.id": ticket["id"], "idempotency.key": ticket["id"], "app.customer.id": self.conv["cust"]["id"]})
            self.ticket = {"producer": pub.get_span_context(), "enq": end(pub, db_e + pd)}
            srv.set_attribute("ticket.id", ticket["id"])
        srv.set_attribute("http.response.status_code", 200)
        end(srv, srv_e)
        http.set_attribute("http.response.status_code", 200); end(http, e - o(.2))
        tool_sp.set_attribute("gen_ai.tool.call.result", p["result"])
        end(tool_sp, e)
        return e, None

