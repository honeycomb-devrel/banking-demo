# ai-in-finance-demo: telemetry simulator

Python scripts that backfill realistic, synthetic OpenTelemetry data into Honeycomb. The data
supports conference talks and booth demos about observing AI agents in a financial app
("Krimple Securities", a pretend broker).

Every script sends OTLP/HTTP to Honeycomb with backdated timestamps. Nothing here runs a real app.

## What is in this repo

Run every command from the repo root. Each entry point is a module (`python3 -m ...`).

| Path | What it does | Status |
| --- | --- | --- |
| `card_auth/` | Card-authorization traces (POS and web checkout) with latency spikes. Env `ai-in-finance`. `model.py` is the shared model, `baseline.py` and `outliers.py` are the command lines. | In use. Driven by the `generate-baseline` and `generate-outliers` skills in `.claude/skills/`. |
| `concierge/` | Multi-turn Android Concierge conversations across split services (`concierge-android`, `concierge-api`, `concierge-orchestrator`, four `*-specialist`, `portfolio/trades/transfers-service`, `concierge-evals`). Builds in memory, checks rules R1-R15, then sends. Run with `python3 -m concierge --dry-run ...`. See "Concierge package" below. | In use. After the last `env-reset` (2026-10-21T02:38Z) `simulated-ai-in-finance-demo` holds only 2026-10-13T04:00Z..10-21T04:00Z (eight day runs, see `runs.log`: seven sent on 2026-10-21 and 10-20..10-21 sent on 2026-10-27); everything sent before the reset is gone, including the August month and the 09-22..10-06 weeks. Honeycomb drops each event about 60 days after its timestamp, so the oldest day (10-13) expires around 12-12. The rebalance tools and the tool-backend spans are invented; the real app has no data for them. |
| `tools/emit_trading_evals.py` | Sends `gen_ai.evaluation.result` log records for two hand-picked real traces in `trading-system-app`. Run with `python3 -m tools.emit_trading_evals <target>`. | In use. Fixed, see "Known pitfalls". |
| `tools/story_seed_sweep.py` | Manual check, not part of the test suite: runs the Concierge dry run once per story seed (default 0-2039, `--seed 3`, the window of the six-hour runaway test) and lists the seeds that fail validation. Offline, sends nothing. Run with `python3 -m tools.story_seed_sweep`; about 20 min on 4 cores. | In use. Found the rare R2 `order.confirmed` failure (3 seeds in 1,600). |
| `common/` | Shared helpers: `.env` and endpoint (`env.py`), UTC time (`timeutil.py`), `runs.log` (`runlog.py`), the checks before a send (`guards.py`), batched export (`send.py`). | In use. |
| `legacy/` | Earlier versions and one-off stories of the card-auth demo (`card_auth_traffic*.py`, `card_auth_trace.py`, `slow_payment_trace.py`) and the one-message-per-trace Concierge prototype (`concierge_traffic.py`, not the shape of the real app, see below). Run as `python3 -m legacy.<name>`. Most have no `--dry-run` and send as soon as they run. | Legacy. Keep for reference. No tests. |
| `tests/` | The test suite. See "Tests". | In use. |
| `runs.log` | One line per backfill sent. Used to find free time windows. A line ending in `status=pending`, `failed` or `partial` is a send that did not finish (see "Rules for every script"); it blocks its window like a finished one. | Append only, except that a `pending` line is replaced when its send ends. |
| `.agents/setup`, `.agents/resume` | Orb setup (pip install, import check) and `.env` creation from orb secrets. | See "Orb setup". |
| `OBJECTIVES.md` | Planned work, in order, with acceptance checks. | Start here for the next task. |

### Concierge package

| Module | Owns |
| --- | --- |
| `catalog.py` | Constants and static data: model, services, tools, devices, flows, outcome weights. |
| `runtime.py` | State of one run (random source `R`, in-memory exporters, providers) and the span helpers `start`, `end`, `leaf`, `log`. |
| `customers.py` | Customers: unique names, device, portfolio, habits, app version by day; the default number of customers for a volume. |
| `script.py` | What a customer says at each step and what the agents answer (`plan_for`). |
| `turn.py` | One message as one trace across the services (`Turn`). The three confirm tools also put a message on a queue there (see "Back office"). |
| `backoffice.py` | The queues, workers, nightly runs and ticket status requests behind the confirm tools (`run`, `report`). Builds after the conversations; draws only from its own random source `BO`. |
| `processes.py` | One builder per back-office process: order execution, rebalance execution, cash transfer, ACH return, cash sweep, funding, card purchase, nightly pricing / sweep / settlement runs, ticket status request. |
| `evals.py` | Evaluation log records after each Concierge run. |
| `conversation.py` | One conversation: app launch, turns, feedback taps. |
| `traffic.py` | When conversations start, and `generate()`. |
| `validate.py` | The offline checks R1-R15 and `collect()`. |
| `suite.py`, `publish.py` | The Financial Agents suite: the nine shapes with fixed seeds (`python3 -m concierge.suite export`) and the publishable tree plus menu fragment (`python3 -m concierge.publish`), see "Financial Agents suite". `suite_prose.yaml` holds the prose. |
| `export.py` | `--export`: OTLP JSONL (`traces.jsonl`, `logs.jsonl`) and `shapes.yaml` for the takeout-telemetry replayer (see "Export for takeout-telemetry"). |
| `cli.py` | `python3 -m concierge`: report (`--trees` adds one sample span tree for each back-office process), guards, send, `runs.log` (the line holds `seed=`, `customer_seed=`, `customers=`, `max_per_customer=`, `per_day=`, `story=` and `runaway=`, so a run can be rebuilt from it). `--customers` is at most 12,480 (the number of different names) and follows `--per-day` by default; `--max-per-customer` sets the daily ceiling (see "Customers"). `--story` applies the beats; `--customer-seed` keeps the same people across runs. `--seed` is optional: without it every run draws a fresh random seed, prints it (`window ... seed N`) and records it as `seed=N` at the end of its `runs.log` line. Pass `--seed N` (and the same `--customer-seed`, `--per-day`) to rebuild exactly that data. |
| `beats.py` | Stories: named scenarios that change traffic, outcomes, latency or eval scores for a while. A story (`STORIES`) is beats at offsets in hours from its own start; it has no calendar dates. **A run plays every story by default, each at random times:** per story, a slot of 7 or 14 days gets a random number of runs (for example 1-3 a week for `rate-limit-afternoon`, 1 per 14 days for `app-hangs-on-send`), on random days at a random time inside the story's own hours (the sell-off at the 13Z open, the release bug on a weekday afternoon), so the count and the gaps vary. A story never overlaps itself, and two stories never begin within an hour of each other. The times come from the story seed (`--story-seed`, default fresh and random, printed and recorded as `story_seed=` in `runs.log`) and the clock, never from the window asked about, so the day-by-day runs of a backfill agree and a story that runs across midnight is in both days. `--story NAME` plays only that story (random times); `--story NAME@TIME` plays it once at TIME; `--no-stories` plays none; `--list-stories` prints them. **`--showcase`** plays every story (or the `--story NAME` ones) once, one after another, in dense even traffic (`--showcase-rate`, default 240 conversations an hour), to build a short file that shows them all: the window sets the scale, one factor shrinks every story (none below 2 min, none longer than real), so 1 h compresses the stories about 1:465 and 24 h about 1:10, and a longer window shows more of each arc; the order and the gaps are random (`--story-seed`). The last 20 min of any window take no new conversations. The stories: `rate-limit-afternoon`, `trades-service-slow`, `market-sell-off`, `busy-rebalance-morning`, `portfolio-service-timeouts`, `app-hangs-on-send` (the newest release in `catalog.RELEASES` when it begins), `prompt-change-lowers-quality` and `portfolio-specialist-totals-bug`, and five back-office stories (see "Back office"): `payday-sweep-burst`, `venue-slow-afternoon`, `sweep-worker-stuck`, `bank-outage-ach-returns` and `settlement-fails-spike`. The runaway valuation conversations (`RUNAWAY_PER_DAY`) are not a story: every run has them. |
| `backfill.py` | `python3 -m concierge.backfill --start 2026-09-22T04:00Z --days 14` (the environment comes from the key; `--env-name` may repeat it): one run per day, oldest first, skips days already in `runs.log`. Add `--dry-run` first. The story times are drawn once for the whole backfill (one story seed, printed); `--story`, `--no-stories` and `--story-seed` work as in `concierge`. Each day draws its own random seed; `--seed N` makes day i use N + i. Review a dry run and send with the seed it printed, so the data sent is the data reviewed. |

## Tests

```bash
python3 -m pip install -r requirements-dev.txt     # the orb does this in .agents/setup
python3 -m pytest                                  # about 2 min on 4 CPUs (parallel, pytest-xdist; -n0 runs serially), needs no .env and no network
```

The suite never reaches Honeycomb: `tests/conftest.py` blocks sockets, removes the API keys from the environment,
and points `.env` and `runs.log` at empty temporary files. What it covers:

| File | Checks |
| --- | --- |
| `test_validate.py` | Each rule R1-R15 of the offline validator (R10-R15: the back office, see "Back office"): a valid trace, a deliberate break, and both sides of each limit (50 ms, 5 %, 5 min, 1 s). Includes the two R2 exceptions (a tagged DB span, a SERVER span after a client hang-up) and R9 (every `invoke_agent` has an answer, except the hung-up one). |
| `test_concierge_generation.py` | The runaway valuation scenario (see below); a 1,000-turn run passes the validator and is repeatable per seed; traces cross the split services; turn counts, think time, growing history; every outcome (timeout, 429, abandoned, runaway, agent bug); one error chain per timeout and the tagged DB span that outlives it; hang-up lengths and the server spans that end after the client; the conversation id only on agent and model spans; evaluation records and feedback events are stamped at the end of the span they belong to and follow the outcome; customers, app versions and the volume shape. |
| `test_concierge_export.py` | `--export`: hex ids, quoted nanosecond timestamps, one request per line, `service.name` and `build.id` (no `build.id`) on every resource; `shapes.yaml` computed fields equal a recount of the files; same seed, same bytes; line order and size limit; nothing written after a failed validation or in a dry run; the `runs.log` line; `app.story`; the 24 h defaults. |
| `test_suite.py` | The suite (#37-#39): the one exclusive shape, the 1 h export holds every story and outcome, each 24 h shape carries its own story's signature and not the others' (takes about 2 min), story placement, the published tree (layout, computed fields, `exclusive`, the fragment), the prose file refuses `TODO`. |
| `test_concierge_cli.py` | The guards before a send (1 h rule, age limit, key, never `trading-system-app` in any capitalisation, no overlap with `runs.log`, also as a dry-run warning), what is written to `runs.log`, and that a rejected or half-sent batch leaves a `failed` or `partial` line that still blocks the window. |
| `test_card_auth.py` | Trace structure, stand-in versus acquirer timeout under a spike, that a spike only hits the degraded gateway node, the offline checks, the platform weights of `pick`, and both command lines with the same guards as the Concierge. |
| `test_trading_evals.py` | The evaluation records never set `gen_ai.operation.name` (pitfall 1) and point at the scored span; an unknown flag sends nothing; a send is logged and not repeated by accident. |
| `test_common.py` | UTC parsing, `.env` loading (an empty variable does not hide the file), endpoint, and `runs.log` overlap rules. |

GitHub Actions (`.github/workflows/tests.yml`) runs the same `pytest` on every pull request and on pushes to `main`.

When you change a generator, run the tests, then `--dry-run` and read the plan. A new validator rule needs a
passing case and a failing case in `test_validate.py`.

### Runaway valuation scenario (issue #2)

Every run, with or without stories, on any date, picks 5-8 of the ordinary conversations of each 24 h at random (`beats.RUNAWAY_PER_DAY`; a window shorter than 24 h gets its share, so 6 h get 1-2). It is a failure mode of the app that never goes away, not a dated story. In each
one the customer asks, at a flow boundary (first, later, or last), "what is each of my investments worth?"; before and after it the conversation
is as usual (up to 6 turns). The valuation turn is the runaway turn. The Concierge asks `PortfolioSpecialist` about the customer's account
(`ACC-nnnnnnnn`, stable per customer). The specialist only has `list_assets(account_id)` and `get_asset_valuation(account_id, asset_id)`.
It lists the customer's 100-200 assets (`customers.holdings`), then values them in batches: one model call asks for 10 valuations at once
(`RUNAWAY_BATCH`), the 10 `execute_tool` spans run side by side, and the next model call reads all 10 results and asks for the next 10.

Shape of every agent run (all flows, as in the Strands-based `bank-demo` app): `invoke_agent` has `gen_ai.system_instructions`,
`gen_ai.input.messages` and `gen_ai.output.messages` (always an answer; only the run the client hung up on has none) and the counts `agent.loop.cycles` and `agent.loop.tool_calls`.
Its children are `execute_event_loop_cycle` spans. A cycle holds one `chat` call and the `execute_tool` calls that call asked for; the
last cycle has only the final `chat`. A sub-agent's `invoke_agent` sits under the Concierge's `execute_tool ask_*`. An `invoke_agent` ends
at most a few ms after its last cycle, so it lives as long as its children (rule R3).

| Setting | Value | Where |
| --- | --- | --- |
| Context window | 200,000 tokens (`CONTEXT_LIMIT_TOKENS`) | `catalog.py` |
| One valuation result | 2,200-4,600 tokens (200-420 daily closes with volumes, set per customer) | `script.asset_valuation` |
| Smallest portfolio | 100 assets = at least 220,000 tokens of results | so every runaway turn overflows, after 44-90 assets (6-11 model calls) |
| Tokens | input tokens climb from about 650 by 35-45k per batch to 200-250k on the rejected call; summed over the conversation 0.5-1.2 million. Cost about $0.5-1.2 per runaway turn on this model. | |
| Recorded messages | `gen_ai.input.messages` holds the newest messages up to 30,000 characters; older ones are replaced by a first message `{"role": "system", ... "[instrumentation truncated N earlier messages]"}`, as the Strands instrumentation does. The token counts are those of the whole history. Honeycomb rejects a string field over 64 KB, `MAX_ATTR_CHARS` stops a dry run that gets near it. Each tool result is a message of its own with role `tool`. | `turn.recorded` |
| Overflow | the model call with input over the window gets HTTP 400, `error.type` `ContextWindowExceededError`. Its `chat`, its cycle, `invoke_agent PortfolioSpecialist` and `execute_tool ask_portfolio_specialist` end in error (so does the 400 `POST` span under the failed `chat`), and the specialist's `gen_ai.output.messages` is a short answer that says it could not finish. | `turn.Turn.runaway` |
| Recovery | The Concierge gets the failure as the result of the `ask_` tool, makes one more `chat` call and answers ("I couldn't finish that ... want your allocation by asset class?"). `invoke_agent Concierge` has that answer in `gen_ai.output.messages` and no error; the API and the client root succeed. | `turn.Turn.run` |
| Duration | 30-60 s; the app waits (streamed request). R1 caps any span at 10 min. | |

- Outcome `context_overflow` and `app.scenario` `context_overflow` are not in `catalog.OUTCOMES`: the random outcome draw never picks them. Only the runaway pick above starts them.
  Evaluation scores for it: completeness 0.1-0.3 (the Concierge answered, but not with the valuations).
- Cost: only `chat` spans carry model, provider and both token counts (the failed call too: input tokens, 0 output). `invoke_agent`,
  `execute_event_loop_cycle` and `execute_tool` spans carry no cost, so Honeycomb does not count it twice. The runaway turn is the cost outlier by `gen_ai.agent.name` (`PortfolioSpecialist`). No prompt caching is simulated (`cache_read` is 0).
- `--runaway 12-16` replaces the normal 5-8 per 24 h in this run (for a trial); `--runaway 0-0` switches the runaway conversations off. The `runs.log` line records `runaway=default` or the value given.
- The dry run prints each conversation with a runaway turn (which turn of how many): asset count, model calls, tool calls, input tokens at the start, middle and end, and the duration.

### Outcomes and the one-error rule (issue #15)

Every agent run ends with an answer, and a failure is recorded once, on the span where it happened. The spans above it carry no error, so Honeycomb counts
one failure as one failure. Each turn has one outcome; `app.scenario` says which.

| Outcome | `app.scenario` | Weight | What the trace shows |
| --- | --- | --- | --- |
| `ok`, `slow_but_ok`, `provider_429_retry` | `normal` | .86, .06, .03 | Plain turns. A 429 is a failed `POST` under the `chat` span, then a retry. |
| `tool_timeout_recovered` | `timeout` | .04 (more in a story) | The tool is cancelled at 8,000 ms (`TOOL_LIMIT_MS`, rule R5). **Three** error spans and three `exception` events: `execute_tool <tool>` (`ToolTimeoutError`), its HTTP client span (`ToolTimeoutError`) and the tool backend's SERVER span (HTTP 499, `ClientClosedRequest`). The specialist and the Concierge carry no error. The specialist answers that the tool did not respond, the Concierge passes that on, and the client shows an answer. There is no outcome in which the error reaches the client (`tool_timeout_failed` is gone). |
| `abandoned` | `client_abandoned` | .01 (more in a story) | The user cancels the hung call (`java.io.IOException: Canceled`) 60-240 s after sending. The client sets a 5 min stream read timeout (`APP_TIMEOUT_MS`), so the cancel always comes first. The hung call is the first Concierge `chat` (`AbortError`). The client root ends first; `invoke_agent Concierge` (`CancelledError`) and `POST /chat` (`ClientClosedRequest`) end 20-200 ms later. This is the only `invoke_agent` without `gen_ai.output.messages`. No evaluation records, and the user leaves the conversation. |
| `context_overflow` | `context_overflow` | the runaway pick, not a random draw | See "Runaway valuation scenario". The failing `chat`, its 400 `POST`, the cycle, `invoke_agent PortfolioSpecialist` and `execute_tool ask_portfolio_specialist` are in error; the specialist still has answer text; the Concierge answers. |
| `agent_bug` | `agent_bug` | story only | A bug in `PortfolioSpecialist`'s own code, not in a dependency. See below. |

**The database query outlives the cancelled tool call.** At 8 s the call is cancelled and the agent carries on. The query has no statement timeout, so its
DB span (`SELECT holdings`, tagged `app.outlived_cancelled_parent = true`) ends 120-300 s later, not as an error. It is the only span that ever ends after its
parent, and the validator allows exactly that case (R2). It has no `gen_ai.conversation.id`. The schedule starts no conversation in the last 15 min plus 300 s
(`DB_OUTLIVE_S`) of the window, so the span does not pass the window end (R1). Honeycomb shows a DB query running on after the trace has finished.

**Evaluation records and feedback events** are stamped at the end of the span they score: `gen_ai.evaluation.result` at the end of `invoke_agent Concierge`
(severity INFO, verdict in `gen_ai.evaluation.score.label`, real judge time in `evaluation.judged_at_unix_nano`, 2-8 s later), `user_feedback` at the end of the
client root (real tap in `app.feedback.tapped_at_unix_nano`, 2-20 s later). They sit on the span, so they show on its timeline and not seconds after it. The
alternatives are linking by trace id only, or a last span that holds the evaluations.

**Conversation id.** Only `invoke_agent`, `chat`, `execute_event_loop_cycle` and `execute_tool` spans and the evaluation and feedback records carry
`gen_ai.conversation.id`. `POST /chat`, the client root, `auth.verify_token`, `session.load`, `request.validate`, the tool backends' HTTP, SERVER and DB spans do not.

**The agent-bug story (issue #22).** The story `portfolio-specialist-totals-bug` (`agent_bug=p` beats in `beats.STORIES`; not in a run with `--no-stories`) makes a fraction `p` of the otherwise normal
`get_portfolio_breakdown` turns fail like this: the tool returns, then the specialist's own code that totals the positions throws an unhandled
`TypeError` or `RangeError` (`concierge/catalog.py: AGENT_BUGS`, Node.js stack in `exception.stacktrace`). The one error and its `exception` event sit on
the specialist's `execute_event_loop_cycle`; the tool span, `invoke_agent PortfolioSpecialist`, `ask_*` and `invoke_agent Concierge` are not in error. The
specialist answers with the error text, the Concierge tells the customer it hit an internal error, and the client shows that answer. Scores: completeness 0-0.2,
relevance 0.8-0.95, hallucination 1 (1 = no unsupported claims). The story: a PortfolioSpecialist release at its start (p = 0.1 for 11 h), a partial fix 11 h later (p = 0.05 for 24 h), then it is over. Played at
2026-10-19T17:00Z on a 250-conversation day it gave about 2 on the first evening and 2-3 the next day. Find it with `app.scenario = agent_bug`, or `COUNT` of
`exception.type` on `execute_event_loop_cycle` in `portfolio-specialist`. The dry run lists the affected conversations.

## Back office (issue #35)

The Concierge traces show the agents. Behind the three **confirm tools** the broker has a back office, and the data has it too: queues and workers, a card
account next to each brokerage account, nightly runs, and an app that polls for status. All of it is non-agentic: no `gen_ai.*` attribute, no
`gen_ai.conversation.id`, and every process is a trace of its own (`none.gen_ai.operation.name exists` is true for the whole trace).

```diagram
Concierge trace                   queue                    trace of its own (worker)               status requests (the app)
execute_tool apply_transfer       transfers.outbound       process transfers.outbound              GET /v1/tickets/{id}   queued, place 4
 └ trades|transfers|portfolio     ┌────────────┐           ├ limits, AML, fraud score, vendor      GET /v1/tickets/{id}   processing
    SERVER ─ DB                   │ messages   │─consume─▶ ├ NACHA entry, bank submit, polls       GET /v1/tickets/{id}   completed
    └ publish ... (PRODUCER) ─────▶│ per account│           ├ ledger entry, notification
      "Your ticket is TKT-4F9A21"  └────────────┘           └ ticket update          link to the publish span in all of them
```

**The agent side.** Nothing changes except the final confirm step: `apply_trade_change`, `apply_transfer` and `apply_rebalance` (`catalog.QUEUE_TOOLS`)
get one extra PRODUCER span inside the tool backend's SERVER span (the put), the tool result says `Queued as ticket TKT-…`, and the specialist's and the
Concierge's answers end with `Your ticket is TKT-…`. The agent does not wait. A confirm tool that failed or timed out enqueues nothing. List, propose,
valuation and form tools, the agent spans, outcomes, scores and the random draw sequence are as before. Queue plus ticket is a demo simplification (a real
broker would hand out an order id from a synchronous API): it makes the architecture easy to show: enqueue, wait, status, result.

**Queues** (`backoffice.QUEUES`): `orders` (4 workers), `transfers.outbound` (2), `sweeps` (1), `ach.returns` (1), with `*.retry` and `*.dlq` puts. Messages are
partitioned by `account.id`; one worker owns a partition and takes one message at a time, so one account is worked in order. The wait is the backlog:
arrivals are the real put times, the service time is the length of the trace just built (`queue.wait_ms` = start of the consumer minus end of the producer
span; an idle worker needs 0.3-12 s to notice a message). A burst builds a backlog and drains. A failed attempt (venue timeout, bank 503, ledger lock) is
put back with a back-off and becomes a new trace with a link to the retry put (`queue.attempt` 2, 3); the third failure goes to `*.dlq`, and an operator
replays 85 % of those 20-120 min later (`queue.replay`). 0.5 % of messages arrive twice: the second delivery ends early (`queue.duplicate`).

| Process (`bo.process`) | Trigger | Shape |
| --- | --- | --- |
| `order_execution` | `orders` consumer (a confirmed trade, or one leg of a rebalance) | validate, buying power (a funded customer's shortfall is funded from the card account, **synchronously**), compliance, routing, FIX session with partial fills, allocation, `settlement.instructions` put. 18-43 spans, 6-7 services. |
| `rebalance_execution` | `orders` consumer (an applied rebalance) | load the proposal, plan, one `orders` put per leg (each leg is an `order_execution` trace linked to it). |
| `cash_transfer` | `transfers.outbound` consumer | limits, AML screen with a vendor call, fraud score (`model-serving`), then an instant move to or from the card account, or an ACH entry (NACHA, bank submit, status polls). About 30 spans, 8 services. 1.5 % of bank transfers come back hours later as an `ach_return` trace (R01-R03). |
| `cash_sweep` | `sweeps` consumer; also a nightly run (130-210 spans, 4 lanes of chunks) | balances, program-limit check with the card network, move cash above the target to the card wallet or top the wallet up to its floor. |
| `balance_event`, `card_purchase` | ambient, through the window | A ledger entry (payroll, dividend) puts a sweep event; a card purchase by a funded customer whose wallet is short asks funding to move money **synchronously** within a 3 s budget (cash, then the money-market fund, then selling securities). Too slow means a decline `51` and `authorization.lost_sale`, and the `funding.request` span says why. |
| `pricing_valuation`, `settlement` | nightly (pricing 02:00, sweep 03:00, settlement 20:00 US Eastern) | pricing: 24-40 chunks over 4 lanes; settlement: a batch consumer of the day's instructions (a link to each of the first 20), netting, clearing file, 22-48 chunks, provisional credits settled, fails and buy-ins. 100-220 spans, 2-4 minutes. |
| `ticket_status` | the app, after a confirm answer | see below |
| `check_ticket` (agentic) | the customer, in the conversation | see "Asking the Concierge about a ticket" |

**Card account.** Each customer has a stable card, wallet, floor and target (`customers.card_account`; 35 % are `funded`, 20 % are fully invested). The ids and traits
come from separate random sources, so the customer pool is the same as before. Where a transfer goes (bank or the card account) is a per-customer trait: the
transfer chat flow is unchanged.

**Ticket status.** The app's first `GET /v1/tickets/{id}` comes 1-3 s after the answer, then every 2, 4, 8, 15, then 30 s until a final state; 4 % of customers give
up on any request (15 % while more than 10 messages are ahead of them). A request is a trace of 7-10 spans (client, `concierge-api` auth and session,
`ticket-status-service`, ticket store, `ops-queue` consumer lag, worker heartbeat, the ledger for a completed ticket) with a link to the publish span. The
state it reports (`queued` with `queue.position` and `queue.eta_s`, `processing`, `retrying`, `completed`, `failed`, `dead_lettered`) is what the processing
traces say at the moment the status service reads the store, not a draw (validator R14). Searching one `ticket.id` returns the publish span in the Concierge
trace, the worker trace(s) with their retries, and the status requests.

**Asking the Concierge about a ticket (issue #43).** After a confirm answer, 50 % of customers ask the Concierge where the ticket stands (85 % if it is not done yet at that
moment): one more, last turn of that conversation ("Where is my transfer?", "Did my rebalance finish?", "Check ticket TKT-…"). The Concierge asks the new
`TicketSpecialist` (`ask_ticket_specialist`, service `ticket-specialist`), which calls its one tool, `check_ticket(ticket_id)`, a plain GET on
`ticket-status-service` (the service the app's status requests read): the SERVER span has a span link to the queue put of the ticket, reads the ticket store, and
for a waiting or running ticket also the `ops-queue` consumer lag and a worker heartbeat, for a completed one the ledger record. It puts nothing on a queue. The
state in the tool result, in the span (`ticket.state`, `queue.attempt`, `queue.position`, `queue.eta_s`) and in the words of both answers is what the back office
did with the ticket at the moment the backend reads the store (`backoffice.state_at_fn`, the function the app's status requests use), never a draw: "waiting in the
queue, 4 ahead of you, about a minute", "ran into a problem and is being retried (attempt 2), about 21 seconds from now", "is done". The turn has the usual outcomes
(a timeout is recovered like any tool timeout; the ticket state is not read then). The conversations are built first, then the queues are worked, then these turns are
added to the conversations, so everything else in a conversation, and the random draws of the traffic, are as before (the turn draws from a random state of its own,
seeded from the back-office source, and restores the traffic source afterwards). A conversation only gets one when its last turn is the confirm that issued its last
ticket, it has fewer than 6 turns, and the turn fits (a minute, or 4 minutes if the customer abandons it) before the customer's next conversation.

**Stories** (`beats.STORIES`, all replayable like the others): `payday-sweep-burst` (60 times the balance changes for 30 min and a slow program-limit check: the
sweeps queue backs up to minutes and drains), `venue-slow-afternoon` (venue 15 times slower, 25 % timeouts, and card purchases that need selling securities
decline `51`), `sweep-worker-stuck` (nothing is swept for 90 min, the queue backs up, more purchases need funding), `bank-outage-ach-returns` (80 % of ACH submits
fail for 2 h, retries and dead letters, then 15 % returns), `settlement-fails-spike` (25 % of chunks of the 20:00 run fail a delivery). The stories show in the
status requests too (growing `queue.position`, a ticket that sits on `queued`, `dead_lettered`, then `completed` after the replay).

**Validator rules R10-R15** (`validate.back_office`): R10 a process trace is never agentic and has no `gen_ai.*` attribute; R11 a consumer starts after the producer span
it links to ends, and `queue.wait_ms` is that gap; R12 attempt n+1 starts after attempt n; R13 a ticket has one first-attempt processing trace; R14 a status request
starts after the put, says what the processing says at that time, and the place in the queue never rises; R15 the same for the agent's `check_ticket`: linked to the
queue put, starts after it, says what the processing says when the backend reads the store, and puts nothing on a queue.

**Window rules.** A back-office trace is kept only when all of its spans fit the window; work that would end after it is not built (nothing is sent twice). Backfill
days are 24 h from 04:00Z, so the 02:00, 03:00 and 20:00 runs each fall inside one day. Orders after the 20:00 settlement run of their day are not in any run. The
back-office random source is seeded from the run seed, so `--seed N` rebuilds the same data. A day of 250 conversations is about 14k Concierge spans and 9k back-office
spans (`--trees` prints a sample trace of each process).

## Export for takeout-telemetry (issue #36)

```bash
python3 -m concierge --showcase --hours 24 --export DIR            # about 4 min, 3 GB of memory; add --dry-run to build and check without writing
```

writes one replayable shape of 24 h with every story in it, for [takeout-telemetry](https://github.com/honeycombio/takeout-telemetry)'s `scripts/live-replay` or replay job on a host
you run. **Nothing is sent**, and the exporter never touches S3 or AWS: copy `DIR` to a bucket yourself. The export has no menu item and no menu fragment (menu shapes: #37, #38, #39).

| File | What |
| --- | --- |
| `traces.jsonl`, `logs.jsonl` | One OTLP/HTTP JSON request body per line (`resourceSpans`, `resourceLogs`); no metrics file, the simulator emits none. |
| `shapes.yaml` | The descriptor: computed fields (`start-time`, `end-time`, `duration`, `total-events`, `event-breakdown`, `signals`, `services`, `files`), prose made from the options and the story list (no `TODO`, so no review step), and a `provenance` block (tool, `seed`, `customer-seed`, `story-seed`, `build-id`, every option). |

The files sit side by side in `DIR`, not in a `jsonl/` subfolder: that is what `python -m packer check` accepts (its gate wants plain file names), and the replayer resolves `<dir>/<name>` either way.
To check a directory: copy it to `<scratch>/out/` and run `python -m packer check --workdir <scratch>` from takeout's `src/packer`; it must say `ready to upload`.

**Format.** Hex ids in lower case (`traceId`, `spanId`, `parentSpanId`, also in links; the SDK's JSON gives base64). Timestamps are quoted nanosecond strings; log records set `timeUnixNano`.
Every resource has `service.name`. The replayer rewrites `traceId`, `session.id` and `gen_ai.conversation.id` on every repeat. `build.id` is named **`build.id`** in the files (one fixed value
per export, derived from the options and seeds, so the same seeds give the same bytes); everything else (live sends, `runs.log`, the validator) keeps `build.id`.
**Lines.** Grouped by trace, in time order of the earliest event (the replayer sends a line at that moment and merges the files by it). Neighbouring traces share a line while it holds at most
200 spans (log records) and their first events are within 10 s; a line is never longer than 1 MiB (`export.MAX_LINE_BYTES`): a bigger trace (a runaway valuation, about 1.25 MB) is cut in halves into
neighbouring lines. The export prints the longest line of each file (`wc -L`, the lines are ASCII).

**Rules of an export.** It runs the checks R1-R15 on the whole set first and writes nothing if one fails. `--env-name` is refused, and so is a `DIR` that already holds an export. The 1 h and age rules and
the `runs.log` window do not apply (nothing is sent), so `--start` defaults to a fixed anchor, `2026-10-13T04:00Z` (a Tuesday, midnight US Eastern in daylight time); the replayer re-dates it anyway. Each
export adds one `export` line to `runs.log` with the seeds and options and no `env=`, so it never blocks a send window. `--story-marker` (off by default) puts `app.story`, the story in force when
a span starts or a log record is stamped, on every span and log record.

**Customers (issue #41).** A name is a first name, a middle initial and a last name (24 x 26 x 20 = 12,480, the `--customers` limit; `--customers 12481` is refused before anything is built). The pool is a
pure function of `--customer-seed` and the count. Habit weights are log-normal with sigma 0.3 (`customers.HABIT_SIGMA`), so most customers start about the same number of conversations a day and a few start
several times as many. Nobody starts more than `--max-per-customer` conversations (default 25) in a US Eastern day: a customer at the ceiling is left out of the draw for the rest of that day, like one who is busy.
If the customers cannot take a day's conversations under the ceiling (`--customers` times `--max-per-customer` is too small), the run is refused with the number of customers it needs.
Without `--customers` there is one customer for every 1.5 conversations of `--per-day`, at least 300 (5,760 a day: 3,840). **Sizing:** measured on days of 5,760 conversations (seeds 1-3), 99 % of the customers
who appear start 5 or fewer, the median is 2, and the busiest starts 9-10; one customer for every 3-4 conversations (the first guess in #41) does not do it: with 1,646 customers 32 % start more than 5.

**A showcase of 24 h or more is a day to replay.** Unless a flag says otherwise it keeps the Eastern daytime shape (`--daytime`; the showcase rate, default 240, is then the average hour, so 5,760 a day, and
`--per-day` sets the day instead), plays stories of 7 h or less at real length and scales only the longer ones (`--real-up-to-h 7`), and gets the default number of customers for its volume (see "Customers"). `beats.showcase` with `real_up_to_h`: the long stories share the room the short ones leave (at least a sixth of the window) with one common factor, so their ratios stay; the stories fill the window
with no gaps. **With all 13 stories the short ones alone are 33.5 h, so they do not fit 24 h:** they share one factor too (about 1:1.7), the three long ones get a sixth of the day (1:39). With the eight stories before the back office (`--story NAME` for each; the five short ones are 19.5 h) the short ones play at real length.

**Measured** (seed 5, story seed 11, `--story-marker`, 13 stories): 7,662 conversations (the stories add volume on top of 5,760: the sell-off and the rate-cut morning are 2.4x and 1.8x), 575,912 spans + 108,432 log records
= 684,344 events (back-office traces included), 688 MB of traces + 139 MB of logs, longest line 738,149 bytes. That is about twice the 308,000-355,000 events estimated in #36 before the back office (#35) and the story
volume. Lower `--showcase-rate` for a smaller file (events scale with it).
**The join between passes.** `live-replay` tiles passes one capture span apart, and the span is the first to the last event, 23 h 40 min (the last 20 min take no new conversations), not 24 h. So there is no
dead gap at the join (turn starts per 10 min: 32, 17, 19, 8, 18, 17 in the first hour of the file and 52, 45, 34, 26, 56, 26 in the last), but a pass is 20 min short of a day: repeated passes drift against the
Eastern clock by 20 min each, and the daytime peak moves earlier every day.

## Financial Agents suite (issues #37, #38, #39)

Nine shapes for the takeout menu group "Financial Agents suite": **one exclusive 1 h shape** with all eight single-agent stories (`all-stories`, #37) and **eight 24 h shapes**, one story each (#38). Fixed seeds and
options are in `concierge/suite.py` (anchor `2026-10-13T04:00Z`, story seed 37, run seeds 1 to 9, `app.story` on); the prose is in `concierge/suite_prose.yaml`. Nothing is sent or uploaded.

```bash
python3 -m concierge.suite export exports                    # about 6 min: nine directories exports/concierge-<...>/ with traces.jsonl, logs.jsonl, shapes.yaml, rewrite-manifest.yaml (and nine lines in runs.log)
python3 -m concierge.publish exports out --takeout ~/scratch/takeout-telemetry   # the tree out/shapes/fintech/financial-agents/<shape>/ and out/menu-items.fragment.yaml, checked with takeout's gates
```

| Shape (directory) | Window | What it holds |
| --- | --- | --- |
| `all-stories` (`exclusive: true`) | 1 h, flat traffic, 240 conversations an hour (about 281 with the stories, 20,665 events) | The eight stories once, one after another, in random order and gaps (story seed 37). One factor shrinks them to fit, none below 2 min: the 72 h hang plays in 8 min (1:520), the short ones in 2-7 min. Conversations start throughout the hour, so the shape has no dead tail. |
| the eight stories (`rate-limit-afternoon`, `trades-service-slow`, `market-sell-off`, `busy-rebalance-morning`, `portfolio-service-timeouts`, `app-hangs-on-send`, `prompt-change-lowers-quality`, `portfolio-specialist-totals-bug`) | 24 h from Eastern midnight, the daytime traffic shape, 1,000 conversations on an average weekday (480 customers: about 2 each), runaway valuations and the usual noise | The one story. A story of 7 h or less plays **once at real length** at a time inside its own hours (the offset into the file is fixed by `suite.story_time`); a longer one (72 h hang, 48 h prompt change, 35 h agent bug) is its **first 24 h at the real intensity**, so the hang is in force the whole file and three passes make the 72 h. |

Decisions taken here where the issues leave a pick to the owner (change them in `suite.py`, then export again): **1 h volume** 240 conversations an hour (about 20,700 events, not the 10,500 estimated before the back office #35 and `check_ticket` #43); **24 h volume** option B, 1,000 a day
(`--per-day`; about 80,000-125,000 events a shape, 815,000 for the nine; 1.0 GB); **long stories** are slices from their start (the owner's open question: a slice that starts part-way in would be a different `story_time`).
`app.story` is on in all nine. The 24 h shapes' signatures (429s, hang-ups on the newest release, unsupported-answer scores, portfolio timeouts, `agent_bug`) are checked in `tests/test_suite.py`.

**Publishing.** `concierge.publish EXPORT_DIR OUT_DIR [--prefix fintech/financial-agents] [--takeout CHECKOUT]` writes, for each shape, `shapes/<prefix>/<shape>/{shapes.yaml, rewrite-manifest.yaml, jsonl/traces.jsonl, jsonl/logs.jsonl}` and `menu-items.fragment.yaml`
(one group `financial-agents-suite`, the exclusive item first). The computed fields of `shapes.yaml` are those of the export (takeout recounts them); the prose, `exclusive` and the `jsonl/` file names come from the suite; `provenance` is kept. It refuses a prose file with `TODO` or a missing shape,
checks that only `all-stories` is exclusive, and prints a manifest: directory, events (the order cost), largest line, size. With `--takeout` (a scratch checkout of `honeycombio/takeout-telemetry`; it is not vendored here; run `npm ci && npm run build` in `src/shared/menu-descriptor` and
`pip install boto3` once) it also runs `python -m packer check` on every shape and `scripts/check-menu --files` on a menu holding the fragment. The packer's gate wants plain file names, so it sees a copy of each shape with `jsonl/` taken off the names (the data files are linked).

**To put it in the bucket** (the owner does this; nothing here touches S3 or the live menu): copy `OUT_DIR/shapes/fintech` to `s3://<bucket>/shapes/fintech/` (`aws s3 sync OUT_DIR/shapes/fintech s3://<bucket>/shapes/fintech`; the prefix must not exist yet), then paste `menu-items.fragment.yaml` as one more group
under `groups:` of `shapes/menu-items.yaml` (as text, not through a YAML library; after the upload, because one unreadable descriptor breaks the whole menu), and check the result with `scripts/check-menu <menu URL> --files` in takeout. The live menu has a "Fintech agentic suite" group: this one has the id
`financial-agents-suite`. Check that `financial-agents-*` names are not taken: `scripts/check-menu <live menu> --name financial-agents-all-stories`.

## The current goal

The talk and booth need **two weeks** of telemetry that looks like real agentic conversations
from the Android app, in a **new Honeycomb environment** (`simulated-ai-in-finance-demo`; it is separate from
`trading-system-app` and `ai-in-finance`).

Requirements:

1. Multi-turn conversations like the real app makes, not isolated messages.
2. The monolithic `concierge-backend` service is split into separate services, each with one job.
3. The data does not look like one run repeated. People, prompts, answers, volumes, and incidents vary.
4. Span timing is correct. Durations match the work done (see "Known pitfalls").

`OBJECTIVES.md` turns this into tasks.

## The real app (reference shape)

The real app is an Android client plus a Node.js backend, both sending to Honeycomb env
`trading-system-app`. The simulator must produce data of this shape, with the backend split up.
Facts below come from live queries on conversations `a673c27b-…` and `0ced630a-…`.

| Dataset | `service.name` | Notes |
| --- | --- | --- |
| `concierge-android` | `concierge-android` | Android OTel SDK. `service.version` `0.1.0-demo`. Resource: `session.id`, `app.installation.id`, `device.*`, `os.*`, `android.os.api_level`, `network.carrier.name`, `network.connection.type`. Screen: `app.screen.name`. |
| `concierge-backend` | `concierge-backend` | **The monolith to split.** Node.js, OTel SDK 2.12.0, model `claude-haiku-4-5-20251001`, provider `anthropic`. |

One user message is one trace. The conversation ties traces together with `gen_ai.conversation.id`. Only agent and model spans carry it
(`invoke_agent`, `chat`, `execute_event_loop_cycle`, `execute_tool`) and the evaluation and feedback records; `POST /chat`, the client root, `auth`/`session`/`request.validate`, tool backends and DB spans do not.

```diagram
concierge-android   POST                                     CLIENT root, ends when the app shows the answer
└ concierge-backend invoke_agent Concierge                   one per user message
  ├ chat claude-haiku-4-5                                    model turn that picks a tool
  ├ execute_tool ask_portfolio_specialist                    (or trades / transfers / rebalance)
  │ └ invoke_agent PortfolioSpecialist                       same start and end as the tool span
  │   ├ chat claude-haiku-4-5
  │   ├ execute_tool get_portfolio_breakdown                 the real tool; 8000 ms timeout -> ToolTimeoutError
  │   └ chat claude-haiku-4-5                                writes the specialist answer
  └ chat claude-haiku-4-5                                    final answer
```

- Specialists and tools: Portfolio (`get_portfolio_breakdown`), Trades (list, propose and apply a change),
  Transfers (`propose_transfer`, `apply_transfer`), Rebalance (multi-step chips: risk level, horizon, leave-alone).
- Inputs: chips ("Show my portfolio", "Show my pending trades", "Transfer money", "Rebalance my portfolio")
  and free text ("Add $400.00 to my account.").
- `gen_ai.input.messages` carries the full history on every call. Later turns are bigger.
- `app.scenario` is `normal`, `timeout`, `context_overflow`, `agent_bug` or `client_abandoned`. A timeout marks the tool span `ERROR` with `ToolTimeoutError`.
  Rule: every agent run ends with an answer, and a failure is the content of the answer (validator R9; only the client hang-up has none). The specialist
  says the tool did not respond, the Concierge passes that on, and the user sees an answer. The error is recorded once, where it was raised, and not on
  the spans above it: for a timeout the tool span, its HTTP client span and the backend SERVER span (499 `ClientClosedRequest`). The tool is cancelled
  at 8,000 ms, but its database query has no statement timeout and ends 2-5 minutes later, not as an error, tagged `app.outlived_cancelled_parent`.
  It is the only span that ends after its parent (R2) and it has no `gen_ai.conversation.id`; `schedule()` leaves room for it before the window end.
  `agent_bug` (story `portfolio-specialist-totals-bug`, 35 h from its start): the tool returns, then the PortfolioSpecialist's own code throws. One error and one `exception`
  event with `exception.stacktrace` on the specialist's `execute_event_loop_cycle`; both agents answer with the failure; scores are low.
- Evaluation scores (`completeness`, `relevance`, `hallucination`) are `gen_ai.evaluation.result` log records tied to an `invoke_agent` span.
  They are stamped at the end of that span (severity INFO, verdict in `gen_ai.evaluation.score.label`), so they show on its timeline and not seconds
  after it; the judge's real finish time is `evaluation.judged_at_unix_nano`. `user_feedback` events are stamped the same way, at the end of the
  client root, with the real tap time in `app.feedback.tapped_at_unix_nano`. The alternatives are linking by trace id only, or a last span that holds the evaluations.

The older `legacy/concierge_traffic.py` already uses several service names (`concierge-api`, `portfolio-service`,
`trading-service`, `transfers-service`) but runs one agent and one message per trace. Its helpers
(per-service `TracerProvider`, `BatchSpanProcessor`, explicit `start_time` and `end_time`, `.env` loading) now live in `concierge/runtime.py` and `common/`; do not reuse its trace shape.

## Known pitfalls (from the real data)

Both problems were seen in `trading-system-app`. The new generator must not repeat them.

**1. Three extra `invoke_agent Concierge` events in one turn (conversation `0ced630a-…`).**
Cause: a bug in `emit_trading_evals.py`. Its three evaluation log records carried
`gen_ai.operation.name = invoke_agent` and `gen_ai.agent.name = Concierge`, at the same instant.
Honeycomb counted them as three more agent runs on top of the real one. Fixed: the records no longer set the operation name.
The six records already sent stay in that environment. Evaluation records must never carry `invoke_agent`, `chat` or `execute_tool` as the operation.

**2. Portfolio Specialist looks like it runs until the next turn (conversation `a673c27b-…`).**
Evidence: the turn at 13:47Z ends at 13:47:28Z, and the next event is at 15:34:27Z, 1 h 47 min later, in the same
`gen_ai.conversation.id`. Honeycomb reports "Duration: 6526.6 s" for about two minutes of actual work. The spans themselves have
correct durations (the specialist ran 10.7 s). The cause is the very long idle gap inside one conversation, so a timeline that
stretches an agent's last event to the next event shows a bar of nearly two hours.
This is a hypothesis from the data. The screenshots were not available when it was written.
Rules for the generator:

- A person waits 5–90 s between messages. A conversation has at most a few minutes of idle time; after that, start a new `gen_ai.conversation.id`.
- Every span gets an explicit end time. An unended span in a backfill ends at "now" and lasts days.
- A child span never ends after its parent. A parent ends when its last child ends, plus a small amount of work. Two exceptions, both checked by rule R2: the DB span of a timed-out tool call (tagged `app.outlived_cancelled_parent`), and a SERVER span under a client root the user cancelled (up to 1 s after it).
- One `invoke_agent` per agent per turn. A second one is allowed only for a real retry, and it must start after the first one ends.
- A timeout is the tool's time limit (8000 ms), not the length of the turn. Spans after it start after it.
- A timeout is one error chain (tool, its HTTP call, the backend), not an error on every span above it. Every `invoke_agent` has `gen_ai.output.messages` (R9), except the one the client hung up on.
- A hang-up is a user cancel at 60-240 s, before the client's 5 min stream read timeout, never a fixed duration. Evaluation records and feedback events are stamped at the end of their span.
- Non-agentic spans carry no `gen_ai.conversation.id`.

**3. A runaway history must fit in one span attribute.** Honeycomb rejects an event with a string field over 64 KB. A runaway turn counts
200,000 tokens, so the generator records only the newest messages (30,000 characters) and a note of how many it left out (see "Runaway valuation scenario").

## Future-dated events (finding from issue #1)

Question: can we send events with future timestamps, so a demo is prepared ahead of time and the events appear when their time arrives?

**Honeycomb cannot hold them.** Tested on 2026-10-20 in the simulation environment with single spans, OTLP log records and Events API items:

| Timestamp ahead of arrival | Result |
| --- | --- |
| Up to 60 min | Accepted (200, or 202 per item) and kept at its own time. |
| 61 min or more (tested up to 10 years) | Accepted with the same response, but the timestamp is **silently replaced with the arrival time**. |

- No error or warning is returned. Traces, logs and the Events API behave the same.
- An event kept at a future time is hidden from "last N" views (they end at now). It shows in any query whose end time is later than now.
- Past data is kept: events 7 and 30 days old kept their own time.
- Not tested: the trace view, the conversation view, what the clamp does to a multi-span trace, and events older than 30 days.

**Rule:** never send a span or log record with a timestamp later than now + 50 min. Send demo data before its time and Honeycomb stores it at the wrong time, with no way to see or undo that.

**Recommended design (not built yet):**

1. Build and validate a batch as today (R1-R9), but store it instead of sending it: one SQLite row per trace (one turn, all services) with its 3 evaluation records, and a `release_at` time.
2. `release_at` is the latest end time in that unit, including the evaluation records. A trace that crosses the release time is released whole, never span by span.
3. A release command sends every unit that is due, then marks it released after a 200. An optional `--lead-min` (at most 50) sends units that many minutes early.
4. If the release command is down, the next run sends all due units with their original timestamps. They arrive late but look the same in Honeycomb.

**Rule changes it needs:**

- The "end at least 1 h before now" rule stays for send-now backfills. A stored batch must instead start at or after now.
- `runs.log` gets a `pending` line (with `env=`, `build.id`, `window=`) so the window is not generated twice, plus `released` and `cancelled` lines. A cancelled run must not block its window.
- R1 must also check log records. Evaluation records are stamped at the end of the span they score (their `evaluation.judged_at_unix_nano` attribute is 2-8 s later), so they stay inside the window with it. The validator checks log records for R7 and R8 only.
- R6 (idle gap) is checked on the full batch before it is split into units.

**Code that would change:** `concierge/cli.py`, `common/runlog.py`, `concierge/validate.py`, and a new store module. Full write-up: [issue #1](https://github.com/krimple/ai-in-finance-demo/issues/1#issuecomment-6292933415).

Test leftover: the dataset `zz-future-ts-test` is still in the simulation environment. It is delete protected; delete it in the Honeycomb UI.

## Setup

```bash
python3 -m pip install -r requirements.txt     # the orb does this in .agents/setup
cp .env-example .env                           # then fill in the keys; never commit .env
```

| Variable | Purpose |
| --- | --- |
| `HONEYCOMB_API_KEY` | Ingest key, env `ai-in-finance`. Used by the card-auth and `legacy/` scripts. |
| `TRADING_HONEYCOMB_API_KEY` | Ingest key, env `trading-system-app`. Used by `tools/emit_trading_evals.py`. |
| `SIM_HONEYCOMB_API_KEY` | Ingest key for the simulation environment `simulated-ai-in-finance-demo` (O0, done). Project secret; `.agents/resume` writes it to `.env`. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Default `https://api.honeycomb.io`. EU: `https://api.eu1.honeycomb.io`. |

Honeycomb sends data to the environment its key belongs to, so the scripts ask Honeycomb (read-only `GET /1/auth`) which environment a key belongs to and use that name, in lower case, for `runs.log` (`env=`), the overlap guard and the `trading-system-app` check. `--env-name` is optional and may only repeat it; a typo is an error. A dry run works without a key (it then uses `--env-name` for the overlap check). A variable that is set but empty counts as not set.

## Orb setup

- `.agents/setup` unshallows the git clone, installs `requirements.txt` and `requirements-dev.txt`, and checks that the OTel imports work (including the in-memory span exporter that offline checks use).
- `.agents/resume` writes `.env` from orb secrets when `.env` is missing. It never overwrites an existing file.
- Add `SIM_HONEYCOMB_API_KEY` as a project secret in Amp settings, then run `amp orb restart-processes`.
- To query Honeycomb from an orb, use the `honeycomb-mcp` tools (team `rimple-and-pals`). The Dogfood servers are not used by this project.
- The repo has no web servers, so there is no `.amp/services.yaml`.
- Long backfills (many minutes) should run as `amp orb service start <name> --command '...'`, not in the foreground or with `nohup`.

## Rules for every script

- Never print or commit an API key.
- Never put "moov" in telemetry.
- Backfill windows end at least 1 h before now and start at most 30 days ago (`--max-age-days N` raises the limit). Honeycomb keeps about 60 days; events up to 30 days old were tested, older ones never (see "Future-dated events"), and Honeycomb gives no error when it drops one. Never send into a window that already has data in the same environment.
- `concierge`, `concierge.backfill`, `card_auth.baseline`, `card_auth.outliers` and `tools.emit_trading_evals` write a `status=pending` line to `runs.log` before the first batch goes out. When every batch is accepted the line is replaced by the plain line; when one is rejected it is replaced by `status=failed batches=N/M` (nothing was accepted before it) or `status=partial batches=N/M`. A failed batch may still have reached Honeycomb (a timeout after it accepted the data looks the same), and a killed process leaves its `pending` line, so all three block their window. Look in Honeycomb, then fix `runs.log` by hand (delete the line, or `env-reset` the environment) before you send that window again.
- The card-auth scripts build every trace in memory, run the offline checks (end time present, end not before start, at most 10 min, child not before its parent, root inside the window), and send the root spans through the same batched export as the Concierge; a rejected batch is an error, not a log line. `card_auth.outliers` lines carry `window=` (one window per spike, joined by commas) and may sit on a baseline window, but not on an earlier outliers run.
- If a Honeycomb environment is deleted and created again, record it before the next send: `python3 -c "from common import runlog; runlog.reset_env('NAME')"`. Runs for that `env=` before the `env-reset` line stop counting as data (the overlap guard ignores them). Honeycomb keeps about 60 days, so a rebuild starts at most 60 days back.
- Keep `service.version` and `deployment.environment.name` fixed within a dataset, except where a deploy is part of the story.
- Always run `--dry-run` first and read the plan.
