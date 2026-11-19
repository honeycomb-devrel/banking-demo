# Agent guidance

This repo generates synthetic telemetry for conference demos. Read `README.md` for the shape of the data
and `OBJECTIVES.md` for the task list. Do the next open objective unless told otherwise.

- Python 3. Packages: `common/` (shared helpers), `card_auth/`, `concierge/`, `tools/`, `legacy/` (do not extend). Run entry points from the
  repo root as modules, for example `python3 -m concierge --dry-run ...`. Dependencies are in `requirements.txt` and `requirements-dev.txt`.
- Run `python3 -m pytest` after every change to a generator, the validator, or a command line. Tests must not use the network, `.env` or the real `runs.log`
  (`tests/conftest.py` enforces this). New validator rules need a passing and a failing case in `tests/test_validate.py`.
- Keep import-time code free of side effects: no reading `.env`, no required keys, no sending. Put that in `main()`.
- Never print or commit API keys. `.env` is ignored by git. Never put "moov" in telemetry.
- Every generator needs `--dry-run`. Backfills must end at least 1 h before now and must not overlap data already in the target environment.
- Give every span an explicit start and end time. Run the offline span checks (O3) before exporting.
- Evaluation log records must never set `gen_ai.operation.name` to `invoke_agent`, `chat` or `execute_tool`.
- Query Honeycomb with the `honeycomb-mcp` tools. Do not use the Kibble or Prod servers.
- The `honeycomb-dogfood-us` tools are allowed too. The owner (kenrimple) uses Dogfood to try new Honeycomb features. The demo app (`demo-system/`) has two targets:
  dev, the Box, sends to Honeycomb production only (its Dogfood copy is off); prod, on EKS (`demo-system/infra`, Pulumi), sends to its own
  Honeycomb production environment and to Dogfood (team `devrel-demo`, environment `banking-demo`). The Box's old Dogfood copy went to team `empire-of-software`. See "Honeycomb keys" in `demo-system/README.md` and `demo-system/infra/README.md`.
- Environments: `ai-in-finance` (card-auth, key `HONEYCOMB_API_KEY`), `trading-system-app` (real app, key `TRADING_HONEYCOMB_API_KEY`),
  and the new simulation environment (key `SIM_HONEYCOMB_API_KEY`). Do not send simulated data to `trading-system-app`.
- Honeycomb sends data to the environment its API key belongs to. Environment names typed or stored next to a key carry no authority: take the name from the key (`common/guards.env_name_of`).
- Append one line per backfill to `runs.log`. Include the environment name for new runs.
- Run long sends with `amp orb service start`, not `nohup` or `&`.
- Track work in GitHub Issues (`gh issue`), not Linear.
