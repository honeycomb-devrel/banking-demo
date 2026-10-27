---
name: generate-baseline
description: Backfill normal card-authorization traffic into Honeycomb env ai-in-finance. Finds a free time window, asks the user to pick one, runs `card_auth.baseline`, and verifies the result.
---

# Generate baseline traffic

Sends normal traffic (no spikes) with `card_auth.baseline`. Only root spans are exported.

## Rules
- Never overlap a window that already has data. Overlap mixes runs and breaks BubbleUp.
- Never add per-run varying tags. `run.id` is the only one. Keep `service.version` as is.
- Never print `HONEYCOMB_API_KEY`. A real run also needs `HONEYCOMB_ENV_NAME=ai-in-finance` in `.env`; the run refuses a window that overlaps another baseline in `runs.log`, ends less than 1 h ago, or starts over 30 days ago.
- Never put "moov" in telemetry.

## Steps

1. **Find used windows.**
   - Read `runs.log` in the project root. Each line names a window already sent.
   - Query Honeycomb to catch anything not in the log: `run_query`, environment `ai-in-finance`,
     `environment_wide_query: true`, `COUNT`, no filter, `time_range: 604800` (7 days),
     `granularity: 3600`. Hours with count 0 are free.
2. **Suggest open windows.** Find 2–3 gaps of at least the asked length (default 8 h).
   - The window must end at least 1 h before now.
   - Leave at least 30 min between the window and other data.
3. **Ask the user** with AskUserQuestion: offer the gaps as options, with the length. One question at a time.
   If the user names their own window, check it against step 1 and warn if it overlaps.
4. **Dry run:** `python3 -m card_auth.baseline --start <ISO UTC> --hours <h> --dry-run`. Show the plan.
5. **Run** 🚀 `python3 -m card_auth.baseline --start <ISO UTC> --hours <h>`. It prints `run_id=...` and appends to `runs.log`. If it ends with "did not accept every batch", `runs.log` has a `status=failed` or `partial` line that blocks the window; check Honeycomb before you retry.
6. **Verify** with `run_query`: filter `run.id = <run_id>`, `COUNT` by `name`, time range covering the window.
   Expect only `card_present purchase` and `ecommerce checkout`.
7. **Report:** run.id, window, trace count, query link. Tell the user to run `/generate-outliers` next, with this run.id.
