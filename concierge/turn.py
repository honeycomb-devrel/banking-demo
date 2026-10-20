"""One user message as one trace: the Android client, the API, the Concierge, a specialist, a tool backend."""
from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import Status, StatusCode

from common.timeutil import fmt_utc
from . import beats
from .catalog import AGENTS, APP_TIMEOUT_MS, CONTEXT_LIMIT_TOKENS, MODEL, OVERFLOW_ERROR, PROVIDER, RUNAWAY_BATCH, RUNAWAY_OUTCOME, SYSTEM, TOOL_LIMIT_MS, TOOLS
from .runtime import CLIENT, INTERNAL, SERVER, R, end, jd, leaf, ln, log, ms, msg_id, start, tok, toolu, tracer
from .script import asset_valuation


RECOVERY = ["I'm sorry, {first}. Valuing all {n} of your holdings in one go was more than my portfolio specialist could handle, so it stopped "
            "before it finished. I can show your allocation by asset class instead, or value a smaller group, such as your ten largest positions.",
            "{first}, I couldn't finish that. You hold {n} assets, and the specialist ran out of room while valuing them one by one. "
            "Want your allocation by asset class, or a valuation of just your top positions?",
            "That was too big for me to do in one request: {n} separate valuations were more than my specialist could keep track of. "
            "I can break it up by asset class, or start with your largest holdings. Which would you like?"]


def msg_user(t): return {"role": "user", "parts": [{"type": "text", "content": t}]}
def msg_asst(t): return {"role": "assistant", "parts": [{"type": "text", "content": t}]}
def msg_call(i, n, a): return {"role": "assistant", "parts": [{"type": "tool_call", "id": i, "name": n, "arguments": a}]}
def msg_resp(i, r): return {"role": "user", "parts": [{"type": "tool_call_response", "id": i, "response": r}]}
def msg_calls(cs): return {"role": "assistant", "parts": [{"type": "tool_call", "id": i, "name": n, "arguments": a} for i, n, a in cs]}
def msg_resps(rs): return {"role": "user", "parts": [{"type": "tool_call_response", "id": i, "response": r} for i, r in rs]}
def out_of(m, reason): return [{**m, "finish_reason": reason}]


def clip(msgs, chars, cap=32_000):
    """Messages as recorded on a span. A runaway history is megabytes, so past `cap` characters keep the first message and the newest
    ones, with a note of what was left out. chars[i] is the serialized length of msgs[i]."""
    i, used = len(msgs), chars[0]
    while i > 1 and used + chars[i - 1] <= cap:
        i -= 1; used += chars[i]
    if i <= 1:
        return msgs
    return [msgs[0], msg_user(f"[{i - 1} earlier messages ({sum(chars[1:i])} characters) are not recorded on this span]")] + msgs[i:]


class Turn:
    def __init__(self, cx, conv, plan, outcome, t0):
        self.cx, self.conv, self.plan, self.outcome, self.t0 = cx, conv, plan, outcome, t0
        self.cutoff = t0 + ms(APP_TIMEOUT_MS)
        self.base = {"gen_ai.conversation.id": conv["id"], "gen_ai.provider.name": PROVIDER,
                     "app.customer.id": conv["cust"]["id"],
                     "app.scenario": "timeout" if outcome.startswith("tool_timeout") else RUNAWAY_OUTCOME if outcome == RUNAWAY_OUTCOME else "normal"}
        self.chats = 0

    def chat(self, svc, agent, parent, s, msgs_in, out, reason, overhead, rl=False, stall=False, slow=1.0, system=False, in_tok=None, fail=None):
        """One model call. rl: first attempt gets HTTP 429 and is retried. stall: provider hangs until the caller gives up.
        in_tok: input tokens when msgs_in is only the part of the history that is recorded. fail: (message, type) of an HTTP 400 answer."""
        tr = tracer(svc)
        slow *= beats.chat_slow(self.t0)
        out_tok = tok(jd(out))
        in_tok = in_tok or overhead + tok(jd(msgs_in))
        a = {**self.base, "gen_ai.operation.name": "chat", "gen_ai.agent.name": agent, "gen_ai.request.model": MODEL,
             "gen_ai.response.model": MODEL, "gen_ai.request.stream": True, "gen_ai.input.messages": jd(msgs_in)}
        sp = start(tr, f"chat {MODEL}", CLIENT, parent, s, a)
        if stall:
            e = end(sp, self.cutoff - ms(8), "request aborted by caller", "AbortError")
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

    def run(self, tr_cli, lg_cli, cli_attrs):
        cx, conv, p, outcome, t0 = self.cx, self.conv, self.plan, self.outcome, self.t0
        c, conn = conv["cust"], conv["conn"]
        net = lambda: ms(R.uniform(15, 70) if conn == "wifi" else R.uniform(40, 180))
        has_tool = bool(p["tool"])
        abandoned = outcome == "abandoned"
        failed = outcome == "tool_timeout_failed" and has_tool
        timeout = outcome.startswith("tool_timeout") and has_tool
        runaway = outcome == RUNAWAY_OUTCOME
        keys = ["conc1"] + (["spec1"] if p["agent"] else []) + (["spec2"] if has_tool else []) + (["conc2"] if p["agent"] else [])
        rl_key = R.choice(keys) if outcome == "provider_429_retry" else None
        slow_chat = 4.0 if outcome == "slow_but_ok" and not has_tool else 1.0
        cli = start(tr_cli, "POST", CLIENT, None, t0, cli_attrs)
        log(lg_cli, t0, "chat message sent", SeverityNumber.INFO, {"app.screen.name": "MainActivity"}, cli)
        api_tr = tracer("concierge-api")
        api = start(api_tr, "POST /chat", SERVER, cli, t0 + net(), {**self.base, "http.request.method": "POST", "http.route": "/chat", "url.path": "/chat"})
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
        err = spec_err = None  # (message, type) once an error is travelling up; spec_err: a specialist failure the Concierge recovers from
        answer = p["final_answer"]
        spans_up = [conc]  # error/ends propagate: innermost ... outermost, each ended just after its child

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
                ask = start(tracer(orch), f"execute_tool {ask_name}", INTERNAL, conc, t, {
                    **self.base, "gen_ai.operation.name": "execute_tool", "gen_ai.agent.name": "Concierge", "gen_ai.tool.name": ask_name,
                    "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": jd({"question": p["question"]})})
                spec = start(tracer(sname), f"invoke_agent {aname}", INTERNAL, ask, t, {
                    **self.base, "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": aname, "gen_ai.request.model": MODEL,
                    "gen_ai.input.messages": jd([msg_user(p["question"])])})
                spans_up = [spec, ask, conc]
                spec_over = 620
                if not has_tool:
                    t = self.chat(sname, aname, spec, t, [msg_user(p["question"])], out_of(msg_asst(p["spec_answer"]), "end_turn"),
                                  "end_turn", spec_over, rl_key == "spec1", slow=slow_chat)
                elif runaway:
                    t, spec_err = self.runaway(sname, aname, spec, t, spec_over)
                    if spec_err:  # the specialist failed and says nothing; its parent, the Concierge, handles the failure and still answers
                        for sp in (spec, ask):
                            t += ms(R.uniform(1, 3)); end(sp, t, *spec_err)
                        answer = p["final_answer"] = R.choice(RECOVERY).format(first=conv["cust"]["first"], n=len(p["holdings"]))
                        t = self.chat(orch, "Concierge", conc, t + ms(1), hist + [user, call, msg_resp(call_id, f"{spec_err[1]}: {spec_err[0]}")],
                                      out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over, rl_key == "conc2")
                else:
                    tcall_id = toolu()
                    tcall = msg_call(tcall_id, p["tool"], p["args"])
                    t = self.chat(sname, aname, spec, t, [msg_user(p["question"])], out_of(tcall, "tool_use"), "tool_use", spec_over, rl_key == "spec1")
                    t += ms(1)
                    t, terr = self.tool(sname, aname, spec, t, tcall_id, timeout)
                    if terr and failed:
                        err = terr
                    else:
                        result = terr[0] if terr else p["result"]
                        sa = p["spec_answer"] if not terr else f"Sorry, I couldn't {p['what']} just now. The request timed out, so please try again in a moment."
                        answer = p["final_answer"] if not terr else f"Sorry, I couldn't {p['what']} right now. Please try again in a moment."
                        p["spec_answer"], p["final_answer"] = sa, answer
                        t = self.chat(sname, aname, spec, t, [msg_user(p["question"]), tcall, msg_resp(tcall_id, result)],
                                      out_of(msg_asst(sa), "end_turn"), "end_turn", spec_over, rl_key == "spec2")
                if not err and not spec_err:
                    spec.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(p["spec_answer"]), "end_turn")))
                    ask.set_attributes({"gen_ai.tool.call.result": p["spec_answer"]})
                    end(spec, t); end(ask, t)
                    t = self.chat(orch, "Concierge", conc, t + ms(1), hist + [user, call, msg_resp(call_id, p["spec_answer"])],
                                  out_of(msg_asst(answer), "end_turn"), "end_turn", conc_over, rl_key == "conc2")
        # close the chain
        if abandoned:
            e = self.cutoff - ms(6)
            end(conc, e, "request cancelled by client", "CancelledError")
            e = self.cutoff - ms(4)
            end(api, e, "client closed request", "ClientClosedRequest")
            cerr = ("timeout", "java.net.SocketTimeoutException")
            e = self.cutoff
        else:
            if err:  # error from the tool bubbles up through the specialist, the ask_ tool, the Concierge
                for sp in spans_up:
                    t += ms(R.uniform(1, 3))
                    end(sp, t, err[0], err[1])
            else:
                conc.set_attribute("gen_ai.output.messages", jd(out_of(msg_asst(answer), "end_turn")))
                t += ms(R.uniform(1, 3)); end(conc, t)
            t += ms(R.uniform(1, 4))
            end(api, t, *(("Backend reported an error", err[1]) if err else ()))
            e = t + net() + ms(R.uniform(15, 60))
            cerr = (f'Backend reported an error: {{"message":"Something went wrong…","type":"{err[1]}"}}', "java.io.IOException") if err else None
        if cerr:
            cli.set_attribute("error.type", cerr[1])
            cli.set_status(Status(StatusCode.ERROR, cerr[0]))
            cli.add_event("exception", {"exception.type": "java.io.IOException" if err else cerr[1], "exception.message": cerr[0]}, timestamp=e)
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
        once, the tools run side by side, and the next model call reads all the results and asks for the next batch. Every result stays in
        the context and every model call sends all of it again, so input tokens climb until a call is over CONTEXT_LIMIT_TOKENS and the
        provider rejects it. Returns (end, (message, type)); the error travels up like a tool timeout does."""
        p = self.plan
        first = msg_user(p["question"])
        msgs, chars, ctx = [first], [len(jd(first))], tok(jd(first))  # ctx: tokens of the messages so far, without the fixed overhead
        day = fmt_utc(self.t0)[:10]
        valuations = [("get_asset_valuation", {"symbol": h["symbol"]}, asset_valuation(h, day, p["history_days"]), {"asset.symbol": h["symbol"]})
                      for h in p["holdings"]]
        batches = [[("list_assets", {}, p["result"], p["srv"])]] + [valuations[i:i + RUNAWAY_BATCH] for i in range(0, len(valuations), RUNAWAY_BATCH)]
        self.info = {"assets": len(p["holdings"]), "calls": 0, "tool_calls": 0, "input_tokens": []}
        for batch in batches + [None]:  # None: the final answer, if the context ever survived every asset
            in_tok = over + ctx
            fail = (f"prompt is too long: {in_tok} tokens > {CONTEXT_LIMIT_TOKENS} maximum", OVERFLOW_ERROR) if in_tok > CONTEXT_LIMIT_TOKENS else None
            if batch:
                ids = [toolu() for _ in batch]
                call = msg_calls([(i, name, args) for i, (name, args, _, _) in zip(ids, batch)])
                reply, reason = out_of(call, "tool_use"), "tool_use"
            else:
                reply, reason = out_of(msg_asst(p["spec_answer"]), "end_turn"), "end_turn"
            # model calls get slower with the size of the prompt: about 1 s per 80k tokens on top of the usual latency
            t = self.chat(sname, aname, spec, t, clip(msgs, chars), reply, reason, over, slow=1 + in_tok / 80_000, in_tok=in_tok, fail=fail)
            self.info["calls"] += 1; self.info["input_tokens"].append(in_tok)
            if fail or not batch:
                return t, fail
            # the tools of one batch run side by side; the next model call starts when the slowest one is back
            ends = [self.tool(sname, aname, spec, t + ms(1 + R.uniform(0, 4)), i, False, {"tool": name, "args": args, "result": result, "srv": srv})[0]
                    for i, (name, args, result, srv) in zip(ids, batch)]
            t = max(ends)
            self.info["tool_calls"] += len(batch)
            for m in (call, msg_resps([(i, b[2]) for i, b in zip(ids, batch)])):
                msgs.append(m); chars.append(len(jd(m)))
            ctx += tok(jd(call)) + sum(tok(b[2]) for b in batch)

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
        tool_sp = start(tracer(sname), f"execute_tool {p['tool']}", INTERNAL, spec, s, {
            **self.base, "gen_ai.operation.name": "execute_tool", "gen_ai.agent.name": aname, "gen_ai.tool.name": p["tool"],
            "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": jd(p["args"])})
        http = start(tracer(sname), method, CLIENT, tool_sp, s + o(.5), {"http.request.method": method, "http.route": route_, "server.address": svc})
        srv = start(tracer(svc), f"{method} {route_}", SERVER, http, s + o(1), {"http.request.method": method, "http.route": route_,
                                                                                "app.customer.id": self.conv["cust"]["id"], **p["srv"]})
        srv_e = e - (o(6) if timeout else o(1.5))
        db_e = srv_e - o(1)
        db_attrs = {"db.system.name": "postgresql", "db.operation.name": op, "db.collection.name": table, "db.query.text": stmt}
        if timeout:
            leaf(tracer(svc), f"{op} {table}", CLIENT, srv, srv.start_time + o(.5), db_e, db_attrs, "statement canceled: query exceeded the tool time limit", "QueryCanceled")
            srv.set_attribute("http.response.status_code", 503)
            end(srv, srv_e, "dependency too slow: database statement canceled", "DependencyTimeout")
            end(http, e - o(.2), "no response within tool limit", "ToolTimeoutError")
            msg = f"ToolTimeoutError: tool {p['tool']} did not finish within {TOOL_LIMIT_MS} ms"
            tool_sp.set_attribute("gen_ai.tool.call.arguments", jd(p["args"]))
            end(tool_sp, e, msg, "ToolTimeoutError")
            return e, (msg, "ToolTimeoutError")
        leaf(tracer(svc), f"{op} {table}", CLIENT, srv, srv.start_time + o(.5), db_e, db_attrs)
        srv.set_attribute("http.response.status_code", 200)
        end(srv, srv_e)
        http.set_attribute("http.response.status_code", 200); end(http, e - o(.2))
        tool_sp.set_attribute("gen_ai.tool.call.result", p["result"])
        end(tool_sp, e)
        return e, None

