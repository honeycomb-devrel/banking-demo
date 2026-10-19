# ai-in-finance-demo: telemetry simulator

Python scripts that backfill realistic, synthetic OpenTelemetry data into Honeycomb. The data
supports conference talks and booth demos about observing AI agents in a financial app
("Krimple Securities", a pretend broker).

Every script sends OTLP/HTTP to Honeycomb with backdated timestamps. Nothing here runs a real app.

## What is in this repo

| Path | What it does | Status |
| --- | --- | --- |
| `card_auth_model.py`, `generate_baseline.py`, `generate_outliers.py` | Card-authorization traces (POS and web checkout) with latency spikes. Env `ai-in-finance`. | In use. Driven by the `generate-baseline` and `generate-outliers` skills in `.claude/skills/`. |
| `card_auth_traffic*.py`, `card_auth_trace.py`, `slow_payment_trace.py` | Earlier versions and one-off stories of the card-auth demo. | Legacy. Keep for reference. |
| `concierge_sim.py` | Multi-turn Android Concierge conversations across split services (`concierge-android`, `concierge-api`, `concierge-orchestrator`, four `*-specialist`, `portfolio/trades/transfers-service`, `concierge-evals`). Builds in memory, checks rules R1-R8, then sends. `--dry-run`, `--self-test`. | New. Not yet sent anywhere. The rebalance tools and the tool-backend spans are invented; the real app has no data for them. |
| `concierge_traffic.py` | Android Concierge chat, **one message per trace**. Provider 429 spike after a push campaign. | Prototype. Not the shape of the real app (see below). |
| `emit_trading_evals.py` | Sends `gen_ai.evaluation.result` log records for two hand-picked real traces in `trading-system-app`. | In use. Fixed, see "Known pitfalls". |
| `runs.log` | One line per backfill sent to `ai-in-finance`. Used to find free time windows. | Append only. |
| `.agents/setup`, `.agents/resume` | Orb setup (pip install, import check) and `.env` creation from orb secrets. | See "Orb setup". |
| `OBJECTIVES.md` | Planned work, in order, with acceptance checks. | Start here for the next task. |

## The current goal

The talk and booth need **two weeks** of telemetry that looks like real agentic conversations
from the Android app, in a **new Honeycomb environment** (to be created; it is separate from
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

One user message is one trace. The conversation ties traces together with `gen_ai.conversation.id`.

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
- `app.scenario` is `normal` or `timeout`. A timeout marks the tool span `ERROR` with `ToolTimeoutError`.
  It happens in two ways: the agent recovers and still answers, or the error bubbles up to the root and the user sees "Something went wrong…".
- Evaluation scores (`completeness`, `relevance`, `hallucination`) are `gen_ai.evaluation.result` log records tied to an `invoke_agent` span.

The older `concierge_traffic.py` already uses several service names (`concierge-api`, `portfolio-service`,
`trading-service`, `transfers-service`) but runs one agent and one message per trace. Reuse its helpers
(per-service `TracerProvider`, `BatchSpanProcessor`, explicit `start_time` and `end_time`, `.env` loading), not its trace shape.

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
- A child span never ends after its parent. A parent ends when its last child ends, plus a small amount of work.
- One `invoke_agent` per agent per turn. A second one is allowed only for a real retry, and it must start after the first one ends.
- A timeout is the tool's time limit (8000 ms), not the length of the turn. Spans after it start after it.

## Setup

```bash
python3 -m pip install -r requirements.txt     # the orb does this in .agents/setup
cp .env-example .env                           # then fill in the keys; never commit .env
```

| Variable | Purpose |
| --- | --- |
| `HONEYCOMB_API_KEY` | Ingest key, env `ai-in-finance`. Used by the card-auth and `concierge_traffic.py` scripts. |
| `TRADING_HONEYCOMB_API_KEY` | Ingest key, env `trading-system-app`. Used by `emit_trading_evals.py`. |
| `SIM_HONEYCOMB_API_KEY` | Ingest key for the **new** simulation environment. Not set yet (O0 in `OBJECTIVES.md`). |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Default `https://api.honeycomb.io`. EU: `https://api.eu1.honeycomb.io`. |

## Orb setup

- `.agents/setup` unshallows the git clone, installs `requirements.txt`, and checks that the OTel imports work (including the in-memory span exporter that offline checks use).
- `.agents/resume` writes `.env` from orb secrets when `.env` is missing. It never overwrites an existing file.
- Add `SIM_HONEYCOMB_API_KEY` as a project secret in Amp settings, then run `amp orb restart-processes`.
- To query Honeycomb from an orb, use the `honeycomb-mcp` tools (team `rimple-and-pals`). The Dogfood servers are not used by this project.
- The repo has no web servers, so there is no `.amp/services.yaml`.
- Long backfills (many minutes) should run as `amp orb service start <name> --command '...'`, not in the foreground or with `nohup`.

## Rules for every script

- Never print or commit an API key.
- Never put "moov" in telemetry.
- Backfill windows end at least 1 h before now. Never send into a window that already has data in the same environment.
- Keep `service.version` and `deployment.environment.name` fixed within a dataset, except where a deploy is part of the story.
- Always run `--dry-run` first and read the plan.
