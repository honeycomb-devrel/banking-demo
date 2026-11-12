"""The model the agents call. It is scripted: no provider is called and no key is needed.

create() takes and returns the shape of the Anthropic Messages API, so a real provider can be put behind the same call later. What the scripted model
"decides" comes from agents/policies.py; this module simulates the rest of a model call: token counts, latency, the context window, HTTP 429 with a
retry, and a call that hangs. Every span it makes carries app.model.simulated=true.
"""
import asyncio, json, math, os, random, secrets

from opentelemetry.trace import SpanKind

from . import config, faults, telemetry

OVERHEAD_TOKENS = {"Concierge": 960}   # the tool definitions and framing of a request; the specialists have fewer tools
MAX_RECORDED_CHARS = 30_000            # the history is written on a span only this far back (the token counts are of the whole history)
SIMULATED = {"app.model.simulated": True}
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz0123456789"


class ModelError(Exception):
    """The provider rejected the request."""
    def __init__(self, error_type, message, status):
        super().__init__(message)
        self.error_type, self.status = error_type, status


def jd(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str)


def new_id(prefix):
    return prefix + "".join(secrets.choice(_ALPHABET) for _ in range(24))


def speed():
    """A factor on every simulated wait; the tests set it to 0."""
    return float(os.environ.get("FAKECO_MODEL_SPEED", "1"))


def parts(messages):
    """Messages API messages as the parts format of the GenAI semantic conventions (what the spans record). Each tool result is a message of its own."""
    out = []
    for m in messages:
        blocks = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        ps = []
        for b in blocks:
            if b["type"] == "text":
                ps.append({"type": "text", "content": b["text"]})
            elif b["type"] == "tool_use":
                ps.append({"type": "tool_call", "id": b["id"], "name": b["name"], "arguments": b["input"]})
            elif b["type"] == "tool_result":
                out.append({"role": "tool", "parts": [{"type": "tool_call_response", "id": b["tool_use_id"], "response": b["content"]}]})
        if ps:
            out.append({"role": m["role"], "parts": ps})
    return out


def recorded(msgs, cap=MAX_RECORDED_CHARS):
    """The messages as written on a span: when the history is longer than `cap` characters, the oldest messages are left out and replaced by a note."""
    sizes = [len(jd(m)) for m in msgs]
    if sum(sizes) <= cap:
        return msgs
    i, used = len(msgs), 0
    while i > 1 and used + sizes[i - 1] <= cap:
        i -= 1
        used += sizes[i]
    return [{"role": "system", "parts": [{"type": "text", "content": f"[instrumentation truncated {i} earlier messages]"}]}] + msgs[i:]


async def _post(status, seconds, error=None):
    """One HTTP request to the provider, as a span. Nothing is sent."""
    with telemetry.tracer().start_as_current_span("POST", kind=SpanKind.CLIENT, attributes={
            "http.request.method": "POST", "server.address": "api.anthropic.com", "url.path": "/v1/messages", "http.response.status_code": status, **SIMULATED}) as sp:
        await asyncio.sleep(seconds * speed())
        if error:
            telemetry.fail(sp, str(status), error)


async def create(agent, system, messages, tools, decide, *, attrs=None, stall=False):
    """One model call, in a `chat <model>` span. `decide(system, messages, tools)` returns the content blocks of the answer.
    stall: the provider never answers (the caller gives up and cancels). Raises ModelError when the request is rejected."""
    shown = parts(messages)
    in_tok = OVERHEAD_TOKENS.get(agent, 620) + max(1, len(jd(shown)) // 4)
    with telemetry.tracer().start_as_current_span(f"chat {config.MODEL}", kind=SpanKind.CLIENT, attributes={
            **(attrs or {}), "gen_ai.operation.name": "chat", "gen_ai.agent.name": agent, "gen_ai.request.model": config.MODEL, "gen_ai.response.model": config.MODEL,
            "gen_ai.request.stream": True, "gen_ai.input.messages": jd(recorded(shown)), **SIMULATED}, record_exception=False, set_status_on_exception=False) as sp:
        try:
            if stall:
                await asyncio.Event().wait()
            usage = {"gen_ai.usage.input_tokens": in_tok, "gen_ai.usage.output_tokens": 0, "gen_ai.usage.cache_read.input_tokens": 0, "gen_ai.usage.cache_creation.input_tokens": 0}
            if in_tok > config.CONTEXT_LIMIT_TOKENS:   # rejected before anything is generated; the input was counted
                message = f"prompt is too long: {in_tok} tokens > {config.CONTEXT_LIMIT_TOKENS} maximum"
                await _post(400, random.uniform(.4, .9), message)
                sp.set_attributes(usage)
                telemetry.fail(sp, "ContextWindowExceededError", message)
                raise ModelError("ContextWindowExceededError", message, 400)
            content = decide(system, messages, tools)
            out_tok = max(1, len(jd(content)) // 4)
            reason = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
            if await faults.hit("model_rate_limit"):
                await _post(429, random.uniform(.06, .15), "provider rate limit (HTTP 429)")
                sp.set_attribute("gen_ai.request.retries", 1)
                await asyncio.sleep(random.uniform(.5, 1.5) * speed())
            # latency grows with the answer and with the prompt: about 1 s per 200k input tokens on top
            seconds = (600 + 6 * out_tok) / 1000 * math.exp(random.gauss(0, .22)) * await faults.factor("model_slow") * (1 + in_tok / 200_000)
            await _post(200, seconds)
            sp.set_attributes({**usage, "gen_ai.usage.output_tokens": out_tok, "gen_ai.output.messages": jd([{**parts([{"role": "assistant", "content": content}])[0], "finish_reason": reason}]),
                               "gen_ai.response.finish_reasons": [reason], "gen_ai.response.id": (rid := new_id("msg_"))})
            if reason == "end_turn":
                sp.set_attribute("gen_ai.server.time_to_first_token", round(min(seconds, random.uniform(.3, .7)), 2))
            return {"id": rid, "role": "assistant", "model": config.MODEL, "content": content, "stop_reason": reason,
                    "usage": {"input_tokens": in_tok, "output_tokens": out_tok}}
        except asyncio.CancelledError:
            telemetry.fail(sp, "AbortError", "request aborted by caller")
            raise
