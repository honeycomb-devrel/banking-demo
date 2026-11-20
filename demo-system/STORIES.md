# FakeCo Securities: the stories of the demo

This page is for the presenter at a booth or a talk. Each paragraph tells one story of the demo: how to start it, where to find it in Honeycomb,
what it shows, and why Honeycomb finds it fast.

How the demo works:

- Start a story as `OPS-kai` or `OPS-mia` on the **Stories** page (default length 15 minutes; a two-part story plays its parts one after the
  other). **Fault flags** turns on one flag of a story, with its own params and time limit. The stories and flags are in
  `services/fakeco/stories.py`. With "auto stories" on, the load generator starts a random story every 10 to 20 minutes for 5 to 10 minutes.
- The load generator must be on (**Load generator** page). Most stories need traffic to show. It also starts a settlement, sweep or pricing
  run about every 10 minutes.
- Each service is a dataset with the name of its `service.name` (`concierge-api`, `trades-service`, `portfolio-specialist`, ...). The browser is
  `concierge-web`, the load generator is `loadgen`. The Kubernetes metrics of the pods are in the dataset `fakeco-metrics`. Query "All
  datasets in this environment" when a story crosses services.
- Story markers are off by default (`FAKECO_STORY_MARKERS`), because a marker title tells the audience what is broken. Use the time range instead.
- Markers that give nothing away, when `concierge-api` has a configuration key (`README.md`, "Honeycomb keys"):
  - `deploy-to-box.sh` makes a `deploy` marker, `deploy <git describe>`, at every deploy.
  - A change on **Fault flags** makes a `config` marker, "configuration change", which does not name the flag. The one exception is the fix flag
    `bulk_asset_positions` (see "The whale's fix" below): turning it on or off makes a `deploy` marker with a random build id, in place of the `config` marker.
  - A story can make a `deploy` marker with a random build id, such as `deploy d39a619`, when it starts, so it looks like a release went out.
    It is off for every story until you name the story. To add one, see "Add a story to the build markers" below.
- The span of a fault flag change has no `app.fault.name` or `app.fault.active` unless `FAKECO_FAULT_ATTRIBUTES` in `k8s/config.yaml` is `"on"`.
- Agent spans are `invoke_agent <Agent>`, `execute_event_loop_cycle`, `chat <model>` (the agent's model, also in `gen_ai.request.model`; set per agent with `FAKECO_AGENT_MODELS`, see "Which agent uses which model" in `README.md`) and `execute_tool <tool>`. Queue spans are
  `publish <queue>` and `process <queue>`; a `process` span is the root of its own trace, with a link to the `publish` span. Database spans are
  `<OPERATION> <table>`, such as `SELECT trades`.

### Add a story to the build markers

1. In `k8s/config.yaml`, add the story's name to `FAKECO_STORY_BUILD_MARKERS`, separated by commas. Use the name in parentheses in the story's
   heading below, or the key in `STORIES` in `services/fakeco/stories.py`, not its title:

   ```yaml
   FAKECO_STORY_BUILD_MARKERS: "app-hangs-on-send,portfolio-specialist-totals-bug"
   ```

   A misspelled name is ignored without a warning. Check it against the names on the **Stories** page.
2. Run `scripts/deploy-to-box.sh --no-images`, which applies the ConfigMap and makes a `deploy` marker of its own. The new value takes effect
   only after `concierge-api` restarts, so then run `sudo k3s kubectl -n fakeco rollout restart deploy/concierge-api` on the Box.

   To change the value on the Box without a deploy:

   ```sh
   sudo k3s kubectl -n fakeco patch configmap fakeco --type merge -p '{"data":{"FAKECO_STORY_BUILD_MARKERS":"app-hangs-on-send"}}'
   sudo k3s kubectl -n fakeco rollout restart deploy/concierge-api
   ```

   Put the same value in `k8s/config.yaml` too, or the next deploy puts the file's value back.
3. Start the story on the **Stories** page. A `deploy <id>` marker shows at its start time in every dataset.

A build marker suits stories that a release causes: `app-hangs-on-send`, `prompt-change-lowers-quality` and `portfolio-specialist-totals-bug`.
On any other story it is a red herring, which can be useful to show that a deploy at the same time was not the cause.

## Agent stories

**Provider rate limits (`rate-limit-afternoon`).** The model provider answers HTTP 429 on 45 % of the model calls (`model_rate_limit`), and every
model call is 1.8 times slower (`model_slow`). The agent waits a short back-off and retries, so the customer gets an answer, only later. Find it in
`concierge-orchestrator` and the `*-specialist` datasets: `HEATMAP(duration_ms) WHERE gen_ai.operation.name = chat` shows the band move
up. Then `COUNT WHERE server.address = api.anthropic.com AND http.response.status_code = 429` (the simulated provider calls), or `COUNT GROUP BY gen_ai.request.retries` on the `chat` spans. A trace shows
a failed `POST` (429) under the `chat` span, a gap, then the `POST` that succeeded. Honeycomb helps because the retry is a child span of the call
it belongs to: the latency is not "the agent is slow" but "the provider rejects us and we wait", and you see it in one trace without a separate
dashboard for the provider.

**trades-service slow (`trades-service-slow`).** The first query of each trades-service request is 40 times slower, and 25 % of the requests run
for 9.5 to 14 s (`trades_service_slow`). The tool limit is 8 s, so these `list_pending_trades`, `propose_trade_change` and `apply_trade_change`
calls time out. Ask for "Show my pending trades". Find it with `HEATMAP(duration_ms)` on `trades-service`: a band sits at 8 s, where the callers
give up. In `trades-specialist`, `COUNT WHERE error.type = ToolTimeoutError GROUP BY gen_ai.tool.name`. A trace shows the error chain: the
`execute_tool` span has `ToolTimeoutError`, the trades-service SERVER span has HTTP 499 (`ClientClosedRequest`), and the `SELECT trades` span under it
is cancelled. The specialist and the Concierge still answer, without an error. Honeycomb helps because the trace crosses the agent, the
specialist, the backend and the database: the error is on the span where it happened, and the database span shows where the time went.

**Market sell-off (`market-sell-off`).** The load generator starts 2.4 times the conversations, most of them portfolio (2.5x), rebalance (3x) and
trades (1.5x) (`load_sell_off`), and every 15 s market-data-service lowers all prices by about 0.4 % (`market_sell_off`). Nothing breaks: this is a
surge. Find it in `loadgen` with `COUNT WHERE name = "loadgen chat turn" GROUP BY app.loadgen.flow`, and in `concierge-orchestrator` with
`COUNT WHERE name = "invoke_agent Concierge"`; across all datasets, `SUM(gen_ai.usage.input_tokens) GROUP BY gen_ai.agent.name` on the `chat`
spans: the volume and the token cost go up together. `market.tick` spans in `market-data-service` carry `market.drift_pct = -0.4`. The `orders` queue gets more work: `HEATMAP(queue.wait_ms)
WHERE name = "process orders"`. Honeycomb helps because a surge is a question of "how much of what": group by the flow or the agent, and the
cost per kind of conversation is in the same query as the latency.

**Rebalance rush (`busy-rebalance-morning`).** A rate cut: 1.8 times the conversations, mostly portfolio (1.8x) and rebalance (3x)
(`load_rebalance_rush`). Find it like the sell-off, with `COUNT GROUP BY app.loadgen.flow` in `loadgen` and `COUNT GROUP BY gen_ai.agent.name`
on `invoke_agent` spans. Each confirmed rebalance is one `process orders` trace with `bo.process = rebalance_execution` that puts one order per
leg on the `orders` queue; each leg is an `order_execution` trace with `ticket.parent_id` set to the rebalance ticket. Honeycomb helps because one
`ticket.id` (or `ticket.parent_id`) query finds the chat that confirmed the plan, the rebalance trace and every leg, across many traces.

**portfolio-service timeouts (`portfolio-service-timeouts`).** portfolio-service is 12 times slower on the portfolio breakdown, and 55 % of the
breakdowns run for 15 to 40 s (`portfolio_breakdown_timeout`). Ask "Show my portfolio". Find it with `HEATMAP(duration_ms) WHERE name = "GET
/v1/portfolio/breakdown"` on `portfolio-service`, and `COUNT WHERE error.type = ToolTimeoutError` on `execute_tool get_portfolio_breakdown` in
`portfolio-specialist`. The best part is in the trace: the tool gives up at 8 s and the agent answers, but the `SELECT holdings` span runs on for
up to 40 s after its caller has gone. It is tagged `app.outlived_cancelled_parent = true`. Honeycomb helps because the trace view shows a database
query that ends long after the trace that started it, so you see that the database still does work for nobody (no statement timeout).

**App hangs on send (`app-hangs-on-send`).** The newest app release, `0.2.0-demo`, hangs on 30 % of its sends (`app_hang_on_send`): the first model
call of the Concierge never answers, and the person gives up after 20 to 60 s. 75 % of the customers have that release. Find it in
`concierge-api` with `HEATMAP(duration_ms) WHERE name = "POST /api/chat"`, then BubbleUp on the slow band: `app.version = 0.2.0-demo` stands out.
`COUNT WHERE http.response.status_code = 499 GROUP BY app.version` shows the same. In the trace, the Concierge's `chat <model>` has
`error.type = AbortError` and `invoke_agent Concierge` has `CancelledError`; in `loadgen`, the `loadgen chat turn` span has `error.type = Abandoned`.
Honeycomb helps because the version is a field on every request: BubbleUp compares the slow requests with the others and names the release
without anybody guessing.

**Prompt change lowers quality (`prompt-change-lowers-quality`).** A prompt change (`app.prompt.version` `v42` instead of `v41`) tells the
Concierge to answer portfolio questions itself. For 40 % of the conversations (`prompt_regression`; the same conversations every time) it then
answers with figures that no tool returned. Nothing is slow and nothing fails. Find it in the evaluation records in `concierge-orchestrator`
(log records named `gen_ai.evaluation.result`): `COUNT WHERE gen_ai.evaluation.name = hallucination AND gen_ai.evaluation.score.label = fail
GROUP BY app.prompt.version`, or `AVG(gen_ai.evaluation.score.value) GROUP BY gen_ai.evaluation.name, app.prompt.version`. Relevance falls to 0.3
too, because the Concierge did not ask the portfolio specialist. On the `invoke_agent Concierge` span, `agent.loop.tool_calls` is 0. Honeycomb
helps because the evaluation scores are events on the same span as the agent run: a quality problem is a query, grouped by the prompt version,
and the trace shows what the agent did instead.

**PortfolioSpecialist totals bug (`portfolio-specialist-totals-bug`).** portfolio-service sends one position without a value in 10 % of the
breakdowns (`totals_bug`), and the specialist's own totals code throws a `TypeError`. A partial fix halves that to 5 % in the second two thirds of
the story. Find it in `portfolio-specialist` with `COUNT WHERE name = execute_event_loop_cycle AND error.type exists GROUP BY error.type`, or
`app.outcome = agent_bug` on `invoke_agent PortfolioSpecialist`. The error and its `exception` event (with the stack trace) are on the cycle, not on
the tool: the tool call succeeded. The `GET /v1/portfolio/breakdown` span in `portfolio-service` has `portfolio.unpriced_positions = 1` and
`portfolio.unpriced_symbol`. Honeycomb helps because the trace separates "the dependency failed" from "our agent code failed": the tool span is
green and the cycle after it is red, and the backend span names the data that caused it.

## Back-office stories

**Payday sweep burst (`payday-sweep-burst`).** Payday: the load generator posts 60 times the usual payroll deposits and card purchases
(`payday_burst`), each one a message on the `sweeps` queue, and the card network's program-limit check is 10 times slower (`card_network_slow`).
The one sweep worker cannot keep up. Find it in `sweep-service` with `HEATMAP(queue.wait_ms) WHERE name = "process sweeps"`: the wait climbs to
minutes, then drains when the story ends. `MAX(queue.depth_at_enqueue)` on the same spans shows the backlog, and `HEATMAP(duration_ms) WHERE
name = program_limits.check` shows why the worker is slow. Honeycomb helps because `queue.wait_ms` is on every consumer span: the queue's
backlog and the slow call inside the worker are in one dataset, and a trace links the message back to the deposit that sent it.

**Venue slow (`venue-slow-afternoon`).** The trading venue answers 15 times slower (`venue_slow`), and for 25 % of the orders it sends no execution
report (`venue_timeout`): venue-gateway holds the request for 7 s, and order-router gives up at 6 s. Place a trade. Find it in `order-router` with
`COUNT WHERE name = "process orders" GROUP BY error.type, queue.attempt`: `VenueTimeoutError` on attempt 1 and 2, `publish orders.retry` spans, and
some `publish orders.dlq` after the third failure. In `venue-gateway`, `HEATMAP(duration_ms) WHERE name = "POST /v1/venue/orders"` (the span
has `venue.slow_factor`), and the `FIX NewOrderSingle` span of a lost order has `fix.execution_report = none`. Search one `ticket.id` to see the
customer's chat, every attempt, and the status requests that show `retrying`. Honeycomb helps because each retry is a trace of its own, linked to
the one before: you follow one order through its retries and the dead-letter queue.

**Sweep worker stuck (`sweep-worker-stuck`).** The sweep worker takes no messages (`sweep_worker_stuck`), and the `sweeps` queue backs up; when the
story ends, it drains. Find it in `sweep-service` with `COUNT WHERE name = "process sweeps"`: the count falls to zero, then a burst with high
`queue.wait_ms` (`HEATMAP(queue.wait_ms)`). `COUNT WHERE name = "publish sweeps"` across all datasets shows that the messages still come in. The
pod is healthy: `fakeco-metrics` shows normal CPU and memory and no restarts for `sweep-service`. Honeycomb helps because
the absence of work is visible: the producers and the consumer are in the same query, and the Kubernetes metrics prove that the problem is not
the pod.

**Bank outage, then ACH returns (`bank-outage-ach-returns`).** First half: the partner bank answers HTTP 503 on 80 % of the ACH submissions
(`bank_down`). The transfer is retried and some go to the dead-letter queue. Second half: the bank returns 15 % of the ACH entries (R01, R02, R03)
20 to 90 s later (`ach_returns`). Make a bank deposit or withdrawal. Find the outage in `transfers-service` with `COUNT WHERE name = "process
transfers.outbound" GROUP BY error.type, queue.attempt` (`BankUnavailableError`), and in `ach-gateway` with `COUNT WHERE name = bank.submit AND
http.response.status_code = 503`. Find the returns in `ach-gateway` with `COUNT WHERE name = "process ach.returns" GROUP BY ach.return_code`; each
has `ticket.parent_id`, the ticket of the transfer. Replay the dead letters on **Health & queues**: the replayed traces have `queue.replay = true`.
Honeycomb helps because a transfer is several traces over minutes (submit, retries, return), and `transfer.id` or `ticket.id` puts them in one
list, with the error on the call to the bank.

**Settlement fails (`settlement-fails-spike`).** 25 % of the chunks of a settlement run have a failed delivery and a buy-in (`settle_fail`). Start
a settlement run on **Nightly runs** (or wait: the load generator starts runs). Find it in `settlement-service`: the run is one trace whose root
is `process settlement.instructions` (with `run.id`, `messaging.batch.message_count` and `settlement.failed_deliveries`). `COUNT WHERE name =
settle.chunk GROUP BY settlement.failed`, or `COUNT WHERE name = delivery.failed` (`error.type = SettlementFail`, `settlement.fail_reason =
counterparty_short`), each followed by a `buy_in` span. Honeycomb helps because a batch job is a trace too: the chunks that failed are spans
in it, with the reason on them, so the run's summary line ("38 instructions, 2 fails") becomes something you can open.

## Fault flag without a story

**Settlement lot cache leak (`settlement_lot_cache_leak`).** Every two hours settlement-service opens a settlement cycle, and all day it reconciles
accounts against the custodian about every 2 s (root span `reconcile account`). A bad release changed how Bronze-plan accounts, which have no
consolidated lot records, merge their raw tax lots. Each page read from lot-store (1,000 lots) is appended to one cycle-wide `cycle_results`
collection that is never released, and every merge checks for duplicates by walking everything in it. Silver and Gold accounts never touch it, and
most Bronze accounts have a single page, so nobody notices until CUS-0036 comes around. CUS-0036 is a dividend reinvestor with about 9,600 tax lots:
ten pages and ten merges per reconciliation, and the account is reconciled more often than anyone else. Minutes after the cycle opens, a band of
spans peels off the healthy 0-1 s band and curves up toward 6 s; near the end the other Bronze customers form a fainter band at 1-2.5 s. The pod's
memory climbs in step, and Kubernetes OOM-kills it at its 300 MiB limit. Latency drops back, and at the next cycle it happens again. Find it with
`HEATMAP(duration_ms)` on `settlement-service`. BubbleUp on the spans of 1.5 s or more points at `app.customer.plan = bronze` (100 % of the
selection, 33 % of the baseline in a test run) and `app.customer.id = CUS-0036` (89 %, against 19 %). A slow trace shows ten `lot_store.read` and
ten `merge lots` spans. The merges in one trace are about the same length; what grows is each merge from one trace to the next, as
`settlement.cycle_results.records_scanned` climbs past a million by the crash. The `fakeco-metrics` dataset shows the container's memory rising to
its limit (`k8s.container.memory_limit_utilization` reaches 1) and the restart count going up when the curve ends. Honeycomb helps because
BubbleUp finds one customer among thousands of reconciliations, the traces show the cost of a merge growing from one reconciliation to the next,
and the Kubernetes metrics of the same pod explain why the curve ends. Turn it on in **Fault flags**; params `every_minutes` (120), `minutes` to the
crash (20), `scan_s` (6).

## Stories without a fault

**The whale's runaway valuation.** `CUS-0058`, `CUS-0059` and `CUS-0060` are whales with more than 100 holdings. Sign in as one and tap "Value every
holding". The PortfolioSpecialist lists the assets, then values them 10 at a time; each valuation carries 200 to 420 daily closes, so the history
grows by tens of thousands of tokens per model call until a call goes over the 200,000-token context window. About 3 % of the load generator's
conversations start with this question, most of them as a whale. Find it in `portfolio-specialist` with `MAX(gen_ai.usage.input_tokens) GROUP BY
app.customer.id` on the `chat` spans, or `COUNT WHERE error.type = ContextWindowExceededError`. The trace has ten `execute_tool get_asset_valuation`
spans (100 to 500 ms each) side by side in each cycle, then a `chat` call of 10 to 25 s that reads the results; the turn takes about 3 min,
and the last `chat` fails with HTTP 400. The Concierge still answers, without saying how it failed ("Sorry, Dana, I ran into a problem while valuing your holdings ... Please try again
later."); every failed turn ends that way, with what the agent was doing and no retry of its own. When a load-generator customer tries again
after an error or after giving up, they say so ("OK, that gave me an error last time. Can we try again? ..."); the app's "Try again" button sends
the same words again (`app.chat.retry = true` on `POST /api/chat`). Each load generator starts at most one valuation conversation every 4 minutes, so the runaways do not pile up on a small cluster. They wait for the whole job on 30 % of the valuation asks; on the
other 70 % the customer gives up after 20 to 90 s, as on any turn. If the customer gives up first, or the Concierge stops
waiting, the PortfolioSpecialist does not stop: as in a real agent server, its run goes on valuing assets and paying for model calls nobody reads, until
the context overflows. Its `invoke_agent PortfolioSpecialist` span ends minutes after the `POST /v1/ask` that answered 499 and is tagged
`app.outlived_cancelled_parent = true` (`COUNT WHERE app.outlived_cancelled_parent = true GROUP BY name`). At most 3 runs per pod go on like this; only
valuation runs do, every other run stops with its caller. Honeycomb helps
because the token counts are on every model call: `SUM(gen_ai.usage.input_tokens) GROUP BY gen_ai.agent.name` shows that a few conversations of
three customers cost more than the rest, and a high-cardinality `app.customer.id` names them.

**The whale's fix (`bulk_asset_positions`).** The cause of the runaway valuation was that PortfolioSpecialist had one tool for the position of an
asset, `get_asset_valuation`, and it took one asset at a time with 200 to 420 daily closes in every answer. The fix is a bulk tool,
`get_asset_positions`: the request has an array of asset names (the symbols from `list_assets`) and the answer has, for each, the asset name and its
position (the value held), nothing else. It is a flag on **Fault flags** (it is not in any story); params are none, and it is off by default. Turn it on
as `OPS-kai` or `OPS-mia`, wait a few seconds (the services read flags with a 3 s cache), then sign in as a whale and tap "Value every holding".
With the flag on, every per-asset check is the bulk tool; the PortfolioSpecialist makes `list_assets` and then one `get_asset_positions` call, the
`chat` input tokens stay under 5,000 (`MAX(gen_ai.usage.input_tokens)` on the `chat` spans of `portfolio-specialist`; the run without the flag reached
220,000 and spent about 785,000 in all), the turn takes about 10 s (not about 2 min), and there is no `ContextWindowExceededError`. With it off, the `execute_tool get_asset_valuation` spans and the overflow are back. Turn it
on during the talk after the runaway is found, then compare `MAX(gen_ai.usage.input_tokens) GROUP BY app.customer.id` before and after, or
`COUNT WHERE name = "execute_tool get_asset_valuation"` on a time chart. Each change, on and off, puts a `deploy <random build id>` marker in every dataset,
like a release and then another to roll it back; it does not say what changed. It also makes a marker when its time limit (if you set one) is up.
`FAKECO_FAULT_ATTRIBUTES` stays `"off"`, so the span of the change does not carry the flag's name either. A database seeded before this flag
needs the reset in "Start again with fresh data" (`README.md`).

**One ticket, end to end.** Every trade, transfer and rebalance gets a ticket (`TKT-...`). Confirm one in the chat, then ask "Where is my
transfer?". Query all datasets with `WHERE ticket.id = TKT-...`: the `publish` span in the Concierge's trace, the `process` traces of the worker (with
their retries), the `ticket.set_state` spans, and the `check_ticket` call of the TicketSpecialist, which reports `ticket.state`, `queue.position` and
`queue.eta_s`. With the browser load generator on, `concierge-web` adds the browser spans of the click, so one trace goes from the browser to the
database. Honeycomb helps because a high-cardinality id joins traces that no single trace holds: the agent hands the work to a queue and does not
wait, and the ticket id ties the parts back together.

**Held transfers.** A transfer of $10,000 or more, or one with a fraud score of 0.8 or more, is held for compliance. The load generator makes about 3 %
of its transfers large. Find them in `transfers-service` with `COUNT WHERE name = "process transfers.outbound" GROUP BY transfer.status`
(`held`, with `transfer.hold_reason`), and `HEATMAP(risk.score)` on `fraud-service`. Approve or reject one as `CMP-lee` on **Held transfers**; the
approved message runs again with `transfer.approved = true`. Honeycomb helps because the business fields (`transfer.amount_usd`, `risk.score`,
`transfer.hold_reason`) are on the spans, so a compliance question is a query, not a report.

## The same stories in the generated data

The telemetry generator (`python3 -m concierge`, in the repository root) plays the same 13 stories, with the same names, as backfilled data in the
environment `simulated-ai-in-finance-demo`; `concierge/beats.py` has their lengths, effects and times of day. Use it when the live system is not
running, or to show a story over days, for example the 72 h app hang or the 48 h prompt change. Its spans have the same names; with
`--story-marker`, `app.story` names the story in force. The runaway valuation is in every generated day (5 to 8 conversations), not only for whales.

A separate story is in the environment `ai-in-finance` (`card_auth/`): card authorizations from `pos-terminal` and `checkout-web` with short latency
spikes. `HEATMAP(terminal.wait_ms)` shows the spikes; BubbleUp on them names Summit Community Bank fleet cards (`card.issuer_bank`,
`customer.segment = fleet`) at QuickFuel Truck Plaza stores, all with one acquirer (`acquirer.name` Frontier Fleet Acquiring), spread over several
fleet customers (`customer.name`). It shows BubbleUp finding a small population in high-cardinality business fields.
