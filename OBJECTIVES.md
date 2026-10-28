# Objectives

Goal: two weeks of realistic Concierge telemetry in a new Honeycomb environment, ready for a conference
talk and booth this week. Read `README.md` first (the real app's shape and the known pitfalls).

Work in this order. Each task lists how to know it is done.

## O0. Create the target environment (user action)

- Create a new environment in team `rimple-and-pals`, for example `concierge-sim`. Create an ingest key for it.
- Add the key as project secret `SIM_HONEYCOMB_API_KEY` in Amp settings, then `amp orb restart-processes`.
- Done when: `.env` in the orb contains `SIM_HONEYCOMB_API_KEY` and a one-span test reaches the new environment. Status: done, the environment is `simulated-ai-in-finance-demo`.

## O1. Decide the service split

Replace the one `concierge-backend` service with services that each have one job. Proposal (change names freely):

| Service | Owns |
| --- | --- |
| `concierge-android` | Client root span `POST`, feedback and screen events. Same as the real app. |
| `concierge-api` | HTTP edge: auth, session, request validation. SERVER span. |
| `concierge-orchestrator` | `invoke_agent Concierge`, its `chat` spans, and the `execute_tool ask_*_specialist` spans. |
| `portfolio-specialist`, `trades-specialist`, `transfers-specialist`, `rebalance-specialist` | Each: `invoke_agent <X>Specialist`, its `chat` spans, and its `execute_tool` spans. |
| `portfolio-service`, `trades-service`, `transfers-service` | The tool backends: SERVER spans with their own latency, errors and timeouts. |
| `concierge-evals` | Evaluation log records (LLM judge). |

All services share one trace: pass the parent span between them, so the waterfall crosses service boundaries.
Done when: the user agrees to the table, and it is copied into `README.md`.

## O2. Conversation engine

- A conversation is a sequence of turns with one `gen_ai.conversation.id` and one `session.id`.
- Turn count: 1–6, weighted to 2–3. Think time between turns: 5–90 s (log-normal). Idle gap above a few minutes starts a new conversation.
- Intents follow the real app: portfolio, pending trades, transfer (form, then amount), rebalance (multi-step chips), free-text questions.
- The history grows: each turn's `gen_ai.input.messages` includes the earlier turns, and token counts grow with it.
- Outcomes per turn: `ok`, `tool_timeout_recovered` (the one timeout outcome: the agent answers that the tool did not respond; `tool_timeout_failed` no longer exists), `provider_429_retry`, `slow_but_ok`, `abandoned` (`app.scenario` `client_abandoned`: the user cancels the hung call at a random time between 60 s and 4 min, before the 5 min `APP_TIMEOUT_MS`; the server spans end 20-200 ms after the client root), and, only with a beat, `context_overflow` (O10) and `agent_bug` (O11).
- Done when: a dry run prints 20 conversations as readable timelines (turn, start time, intent, outcome).

## O3. Span builder and offline validator

- Build every turn as an in-memory tree first (use `InMemorySpanExporter`), check it, and only then export.
- The validator fails the run on any of these:
  - a span without an explicit end time, or an end before its start;
  - a child that starts before or ends after its parent (R2). Two exceptions: a DB span tagged `app.outlived_cancelled_parent` (the query of a tool call cancelled at the 8 s limit keeps running 2-5 min), and a SERVER span under a client root that the user cancelled (up to 1 s after the root);
  - an `invoke_agent` that ends more than 50 ms after its last child, or that lasts longer than its root span;
  - two `invoke_agent` spans for the same agent in one trace that overlap or that are not a real retry;
  - an `execute_tool` timeout span whose duration differs from the tool limit by more than 5%, or spans after a timeout that start before it ends;
  - a gap above 5 min between consecutive turns of one conversation;
  - a log record that has `gen_ai.operation.name` set to `invoke_agent`, `chat` or `execute_tool`;
  - an `invoke_agent` without `gen_ai.output.messages` (R9), except the run of a turn with `app.scenario` `client_abandoned`.
- Done when: the validator passes on 1,000 generated turns, and each rule has a deliberately broken span that makes it fail (done: `tests/test_validate.py`, `tests/test_concierge_generation.py`).

## O4. Variation (no repeated data)

- Customers: a few hundred people with stable names, portfolios, devices, app versions and habits. A person returns on several days.
- Portfolio numbers, trade lists, transfer amounts and dates differ per customer and drift day to day (the real app always returns 58/24/10/8).
- Wording: pools of paraphrased prompts and answer templates filled with the customer's own numbers. Chips and free text are mixed.
- Volume: weekday and weekend shapes, a US daytime peak, a lunch dip, small day-to-day noise. No two days have the same count.
- Add a repeat check: the share of distinct user messages, distinct answer texts, and distinct per-day counts. Fail below a threshold you set and record.
- Done when: a one-week dry run passes the repeat check, and a per-day count chart does not show a repeating pattern.

## O5. Android client side

- Root `POST` client span per turn, ending when the answer shows. Error and exception event on failure.
- Resource attributes from a small pool of devices (emulator and real phones), Android versions, carriers, and 2–3 app versions with a rollout across the two weeks.
- Feedback events (thumbs up or down) as the real app sends them, with `app.feedback.tapped_at_unix_nano`.
- Done when: a trace in the new environment crosses the client and at least four backend services.

## O6. Evaluation records

- Rework `tools/emit_trading_evals.py` into a generator step. Scores for `completeness`, `relevance`, `hallucination` follow the outcome of the turn (recovered timeout: completeness 0.3-0.5; context overflow 0.1-0.3; agent bug 0-0.2; no records for a hang-up).
- Stamp each record at the end of the `invoke_agent Concierge` span it scores, with the real judge time (2-8 s later) in `evaluation.judged_at_unix_nano`. Point it at that span's trace and span id. `user_feedback` events are stamped the same way, at the end of the client root, with the tap time in `app.feedback.tapped_at_unix_nano`.
- Never set `gen_ai.operation.name` on these records (see pitfall 1).
- Done when: in the new environment, a conversation's agent run count equals its number of `invoke_agent` spans.

## O7. Two-week backfill driver

- Window: the 14 days ending at least 1 h before the run. Send one day at a time, oldest first.
- Resumable: record each finished day in `runs.log` with the environment name and `build.id`. Re-running skips finished days and refuses to overlap.
- Stories (`concierge/beats.py`): every run plays all of them by default, each at random times, a varied number of times with random gaps; none has a calendar date (`--story NAME[@TIME]`, `--no-stories`, `--story-seed`). Each one is found by a query in the demo: a slow day on one tool backend (timeouts cluster on `get_portfolio_breakdown`), a provider rate-limit afternoon, a new app version with a bug, a prompt change that raises or lowers eval scores, a quiet weekend, and an agent that blows up (O11).
- Size: estimate events per day in the dry run (conversations × turns × about 10 spans) and check the Honeycomb plan limit before sending.
- Done when: the dry run prints per-day counts and the estimated total, and a one-day real run matches the estimate within 10%.

## O8. Verify in Honeycomb

Use the `honeycomb-mcp` tools on the new environment.
- Query the conversation view (`get_aiconversation`) for 5 random conversations. Check: no agent bar longer than its work, no duplicate `invoke_agent`, duration is near the sum of turns plus think time.
- `COUNT` by `service.name` shows the split services.
- Per-day `COUNT` and error rate match the story beats.
- Done when: results are saved in the final report with query links.

## O9. Booth kit

- Build a board and a few saved queries on the new environment: error rate by tool, p95 by specialist, tokens and cost by model, eval scores over time.
- Write `BOOTH.md`: 3–4 demo stories, each with the exact query or trace link and what to say.
- Add a small live mode that sends a trickle of fresh conversations during the event, so the data reaches "now". This is optional; do it last.
- Done when: every story in `BOOTH.md` works in the new environment from a cold browser.

## O10. Runaway tool-call scenario (issue #2)

- One turn, inside an ordinary conversation, whose context and cost grow with every tool call until the context window is exceeded and the agent fails with `ContextWindowExceededError` (10 tool calls per model call, 200,000-token window, 0.5-1.2 million tokens per conversation); the Concierge recovers and answers. 5-8 a day in every run, with or without `--story` and on any date (not a dated story beat). Details in `README.md`.
- Done when: `python3 -m pytest` is green, a story dry run lists the runaway conversations with asset count, growing input tokens and the error,
  and (with the user's go-ahead) a real send shows `io.honeycomb.gen_ai.cost.estimated_total_cost` far above a normal `chat` call and
  `gen_ai.usage.input_tokens` above 1,503. Status: done. After the last `env-reset` (2026-10-21T02:38Z) `simulated-ai-in-finance-demo` holds the days 2026-10-13T04:00Z..10-21T04:00Z, one run per day (`runs.log`: run ids `run-20261021T023846Z-fbf4d2` through `run-20261021T023934Z-00019a` for 10-13..10-20, and `run-20261027T130622Z-e78ee4` for 10-20..10-21, sent 2026-10-27). Everything sent before the reset is gone: the month 2026-08-21..09-22, the weeks 09-22..10-06, the trial runs and the earlier versions of the days 10-13..10-20 (the lines stay in `runs.log` and the overlap guard ignores them). Open decision (owner): send the month again? On 2026-10-27 the days 08-21..08-28 are already older than the 60 days Honeycomb keeps, 08-28..09-27 are 30-60 days old (the age guard refuses them unless `--max-age-days` is raised, and events that old were never tested), and 09-27..10-13 are inside the 30-day limit and can be sent as usual. Recommendation: send 09-27..10-13 if more history is wanted, and nothing older.

## O11. Timelines audit follow-up (issues #15-#23)

An audit of the week 10-13..10-20 (3,854 turns) found no child after its parent and no exception after its span, but confusing timelines. The new rules, all in the code and `README.md` ("Outcomes and the one-error rule"):

- every agent run ends with an answer; a failure is the content of the answer (R9). A tool timeout is `tool_timeout_recovered` only;
- one failure, one error chain: the timeout is the tool span, its HTTP span and the backend SERVER span (HTTP 499), so 3 error spans and 3 `exception` events per timeout trace;
- the DB query of a cancelled tool call keeps running and ends 2-5 min later, tagged `app.outlived_cancelled_parent` (R2 exception);
- a hang-up is a user cancel 60-240 s after sending (`client_abandoned`, 5 min `APP_TIMEOUT_MS`); the server spans end 20-200 ms after the client root;
- evaluation records and feedback events are stamped at the end of their span;
- only agent and model spans carry `gen_ai.conversation.id`;
- the `agent_bug` story: an unhandled exception in `PortfolioSpecialist`'s own code, 1 error, both agents answer, low scores. The story is `portfolio-specialist-totals-bug`: 11 h at p = 0.1, then 24 h at p = 0.05 from whenever it begins (the week 10-13..10-21 played it at 2026-10-19T17:00Z, before stories had random times).

Send and audit (#23): the day 2026-10-20T04:00Z..10-21T04:00Z (`--story portfolio-specialist-totals-bug@2026-10-19T17:00Z --customer-seed 1 --per-day 250`, the same options as `concierge.backfill`; the seed is random, printed by the dry run, and the send reuses that seed) goes into the environment only with the owner's go-ahead. Then the audit queries run on that day: children after parent, exceptions after their span, evaluation records against the `invoke_agent` end, `invoke_agent` without output, error spans per timeout trace, `gen_ai.conversation.id` on non-agentic spans, abandoned durations, `agent_bug` conversations, and events per day against the estimate. Done when the docs match the code and the audit shows 0 violations apart from the two allowed cases.

## O12. Back-office traces behind a queue and a ticket (issue #35)

Non-agentic traces with 20-220 spans for the data in `simulated-ai-in-finance-demo` (the best of the card-authorization traces has 18). Described in `README.md` ("Back office"):

- the three confirm tools put a message on a queue and answer with a ticket; the agent code and the other tools are unchanged;
- workers, retries, dead letters, nightly pricing, sweep and settlement runs, the card account (funding, sweeps, declines `51`), and the app's status requests are traces of their own;
- five stories (`payday-sweep-burst`, `venue-slow-afternoon`, `sweep-worker-stuck`, `bank-outage-ach-returns`, `settlement-fails-spike`) and validator rules R10-R14;
- (issue #43) a customer can ask the Concierge where a ticket stands: `TicketSpecialist` and its `check_ticket` tool read the state the back office had at that moment (rule R15).

Done when: `python3 -m pytest` is green, a dry run prints the back-office report and `--trees` samples, and (with the owner's go-ahead) a real send shows, on the
environment, top traces far above 18 spans from at least four root span names with `none.gen_ai.operation.name exists`, the new services in `COUNT` by `service.name`,
`queue.wait_ms` over time with the payday burst, one `ticket.id` found in the Concierge trace, its worker trace(s) and its status requests, and a decline `51` explained
by a slow `funding.request`. Status: code done; not sent. Open decision (owner): the days 10-13..10-21 are already in the environment and in `runs.log`, so the overlap guard
refuses to add back-office traces to them. Either send new days only, or `env-reset` and resend the week as on 10-21.

## O13. Export for takeout-telemetry (issue #36)

`python3 -m concierge --showcase --hours 24 --export DIR` writes `traces.jsonl`, `logs.jsonl` and `shapes.yaml` that takeout-telemetry's replayer can send again and again (README, "Export for takeout-telemetry"):

- one OTLP/HTTP JSON request body per line, hex ids, quoted nanosecond timestamps, `service.name` on every resource, `build.id` named `build.id`; R1-R15 pass before anything is written; `runs.log` gets an `export` line without `env=`;
- `shapes.yaml` computed fields match the files and the prose is generated; takeout's `packer check` says `ready to upload`;
- `beats.showcase(real_up_to_h=7)` keeps the short stories at real length; `--daytime` keeps the traffic shape; `--story-marker` adds `app.story`.

Done when: `python3 -m pytest` is green and a 24 h export passes `packer check`. Status: done; blocked-by #41 only for the customer spread (the 24 h defaults use 480 customers as a stop-gap).

## O14. Financial Agents suite (issues #37, #38, #39)

`python3 -m concierge.suite export DIR` writes the nine exports (one exclusive 1 h shape with all eight stories, eight 24 h single-story shapes), `python3 -m concierge.publish DIR OUT --takeout CHECKOUT` turns them into the bucket tree and `menu-items.fragment.yaml` (README, "Financial Agents suite").
Done when: `python3 -m pytest` is green; every export passes R1-R15 with `app.story` on; takeout's `packer check` says `ready to upload` for all nine and `scripts/check-menu --files` accepts a menu with the fragment; exactly one shape is `exclusive`. Status: done. Open for the owner: the volumes picked
(240 an hour, 1,000 a day), long stories as slices from their start, the bucket prefix, and the upload.

## Later / open questions

- Clean up the legacy `legacy/card_auth_traffic*.py` scripts once the card-auth demo no longer needs them.
- The six evaluation records already sent to `trading-system-app` still carry the old `invoke_agent` field. Delete that data in Honeycomb or leave it.
- Real conversation `a673c27b-…` has a 1 h 47 min idle gap in one conversation id. Decide whether the real app should start a new id after idle (an app change, not part of this repo).
