# Agent guidance

This repo generates synthetic telemetry for conference demos. Read `README.md` for the shape of the data
and `OBJECTIVES.md` for the task list. Do the next open objective unless told otherwise.

- Python 3, scripts at the repo root, no package layout yet. Dependencies are in `requirements.txt`.
- Never print or commit API keys. `.env` is ignored by git. Never put "moov" in telemetry.
- Every generator needs `--dry-run`. Backfills must end at least 1 h before now and must not overlap data already in the target environment.
- Give every span an explicit start and end time. Run the offline span checks (O3) before exporting.
- Evaluation log records must never set `gen_ai.operation.name` to `invoke_agent`, `chat` or `execute_tool`.
- Query Honeycomb with the `honeycomb-mcp` tools. Do not use the Dogfood, Kibble or Prod servers.
- Environments: `ai-in-finance` (card-auth, key `HONEYCOMB_API_KEY`), `trading-system-app` (real app, key `TRADING_HONEYCOMB_API_KEY`),
  and the new simulation environment (key `SIM_HONEYCOMB_API_KEY`). Do not send simulated data to `trading-system-app`.
- Append one line per backfill to `runs.log`. Include the environment name for new runs.
- Run long sends with `amp orb service start`, not `nohup` or `&`.
