---
name: generate-outliers
description: Backfill 2-3 short latency spikes into an existing baseline window in Honeycomb env ai-in-finance. Helps pick spike times inside the baseline, runs `card_auth.outliers` with the baseline run.id, and verifies with BubbleUp.
---

# Generate outliers

Sends spike traffic with `card_auth.outliers`. The slow traces are Summit Community Bank fleet
cards at QuickFuel Truck Plaza stores. They all use one acquirer (Frontier Fleet Acquiring) and
belong to four fleet customers.

## Rules
- Use the baseline's `run.id`. A new run.id would top BubbleUp and hide the business fields.
- Spikes must be inside the baseline window. Outside it, there is no normal traffic to compare.
- Never print `HONEYCOMB_API_KEY`. A real run needs `HONEYCOMB_ENV_NAME=ai-in-finance` in `.env`. A spike may not overlap an earlier `outliers` line (`window=` lists one window per spike); a baseline line is fine. Never put "moov" in telemetry.

## Steps

1. **Find the baseline.** Read `runs.log`. Take the newest `baseline` line, or ask the user which one
   (AskUserQuestion, one question). Note its run.id and window.
   Warn if that baseline already has an `outliers` line: a second set adds to the first.
2. **Suggest spike times.** Pick 2–3 start times inside the window:
   - 1 `major` (6 min, ~30 s waits, causes acquirer timeouts) and 1–2 `moderate` (10 min, ~4–5 s waits).
   - Keep each spike at least 30 min from the window edges and at least 45 min from other spikes.
   - Round to 5 minutes.
3. **Ask the user** with AskUserQuestion: offer the suggested set as the first option (Recommended)
   and one other set. One question at a time. Accept their own times, but check the rules above.
4. **Dry run:** `python3 -m card_auth.outliers --run-id <id> --moderate <ISO> --major <ISO> [--moderate <ISO>] --dry-run`.
5. **Run** 🚀 the same command without `--dry-run`. It appends to `runs.log`.
6. **Verify:**
   - `run_query` with filter `run.id = <id>`, `HEATMAP(terminal.wait_ms)` over the baseline window. Spikes must show.
   - `run_bubbleup` on the slow area (`terminal.wait_ms > 4000`). Expect at the top:
     `card.issuer_bank`, `acquirer.name`, `merchant.name`, `customer.segment`, `merchant.state`,
     with `customer.name` split over several fleet customers.
7. **Report:** spike times, trace counts, late and timeout counts, query links, top BubbleUp fields.
