# Objectives

Goal: two weeks of realistic Concierge telemetry in a new Honeycomb environment, ready for a conference
talk and booth this week. Read `README.md` first (the real app's shape and the known pitfalls).

Work in this order. Each task lists how to know it is done.

## O0. Create the target environment (user action)

- Create a new environment in team `rimple-and-pals`, for example `concierge-sim`. Create an ingest key for it.
- Add the key as project secret `SIM_HONEYCOMB_API_KEY` in Amp settings, then `amp orb restart-processes`.
- Done when: `.env` in the orb contains `SIM_HONEYCOMB_API_KEY` and a one-span test reaches the new environment.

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
- Outcomes per turn: `ok`, `tool_timeout_recovered` (the agents answer that the tool did not respond; the old `tool_timeout_failed` is merged into it), `provider_429_retry`, `slow_but_ok`, `abandoned` (the user cancels the hung call at a random time between 60 s and 4 min, before the 5 min app timeout; the server spans end 20-200 ms after the client root).
- Done when: a dry run prints 20 conversations as readable timelines (turn, start time, intent, outcome).

## O3. Span builder and offline validator

- Build every turn as an in-memory tree first (use `InMemorySpanExporter`), check it, and only then export.
- The validator fails the run on any of these:
  - a span without an explicit end time, or an end before its start;
  - a child that starts before or ends after its parent (a database span tagged `app.outlived_cancelled_parent` may end after it; a server span under the client root may end up to about 1 s after it);
  - an `invoke_agent` that ends more than 50 ms after its last child, or that lasts longer than its root span;
  - two `invoke_agent` spans for the same agent in one trace that overlap or that are not a real retry;
  - an `execute_tool` timeout span whose duration differs from the tool limit by more than 5%, or spans after a timeout that start before it ends;
  - a gap above 5 min between consecutive turns of one conversation;
  - a log record that has `gen_ai.operation.name` set to `invoke_agent`, `chat` or `execute_tool`;
  - an `invoke_agent` without `gen_ai.output.messages`, except in a `client_abandoned` turn (R9).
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

- Rework `tools/emit_trading_evals.py` into a generator step. Scores for `completeness`, `relevance`, `hallucination` follow the outcome of the turn (a timeout or an agent bug: low completeness).
- Timestamp each record a few seconds after the span it scores. Point it at that span's trace and span id.
- Never set `gen_ai.operation.name` on these records (see pitfall 1).
- Done when: in the new environment, a conversation's agent run count equals its number of `invoke_agent` spans.

## O7. Two-week backfill driver

- Window: the 14 days ending at least 1 h before the run. Send one day at a time, oldest first.
- Resumable: record each finished day in `runs.log` with the environment name and `run.id`. Re-running skips finished days and refuses to overlap.
- Story beats across the two weeks, each one found by a query in the demo: a slow day on one tool backend (timeouts cluster on `get_portfolio_breakdown`), a provider rate-limit afternoon, a new app version with a bug, a prompt change that raises or lowers eval scores, a quiet weekend.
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

- One turn, inside an ordinary conversation, whose context and cost grow with every tool call until the context window is exceeded and the agent fails with `ContextWindowExceededError` (10 tool calls per model call, 200,000-token window, 0.5-1.2 million tokens per conversation); the Concierge recovers and answers. 5-8 a day with `--story`. Details in `README.md`.
- Done when: `python3 -m pytest` is green, a story dry run lists the runaway conversations with asset count, growing input tokens and the error,
  and (with the user's go-ahead) a real send shows `io.honeycomb.gen_ai.cost.estimated_total_cost` far above a normal `chat` call and
  `gen_ai.usage.input_tokens` above 1,503. Status: done. The current shape (200,000-token window, event loop cycles, truncated recording) was sent as one week, 2026-10-13T04:00Z..10-20T04:00Z, into the re-created environment on 2026-10-21. Four 6 h trial runs (2026-10-08, 10-09, 10-12, 10-14) and one full day (2026-10-15T04:00Z..10-16T04:00Z, `--runaway 5-8`, 7 runaway conversations; 14,717 events in Honeycomb against 14,518 estimated) are in `runs.log`. A month before them, 2026-08-21T04:00Z..09-22T04:00Z (32 days, 6,761 conversations, 199 runaway, story beats for August/September), was sent on 2026-10-21 with seeds 2000+. The 10-15 day has the old shape (one tool call per model call, error at the client); the day 2026-10-17T04:00Z..10-18T04:00Z (`--runaway 5-8`, 8 runaway conversations) was sent with the 10-tool batches and the Concierge recovery (still the 200,000-token budget, clipped history). The day 2026-10-16T04:00Z..10-17T04:00Z (7 runaway conversations) has the current shape: account id in the tool arguments, full history on every chat span, 12,000-token budget.

## Later / open questions

- Clean up the legacy `legacy/card_auth_traffic*.py` scripts once the card-auth demo no longer needs them.
- The six evaluation records already sent to `trading-system-app` still carry the old `invoke_agent` field. Delete that data in Honeycomb or leave it.
- Real conversation `a673c27b-…` has a 1 h 47 min idle gap in one conversation id. Decide whether the real app should start a new id after idle (an app change, not part of this repo).
