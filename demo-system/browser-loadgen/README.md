# Browser load generator

Headless Chromium, Firefox and WebKit, driven by Playwright, that use the web app like account holders do. The Python load generator
(`services/fakeco/loadgen/`) calls the API directly and makes no browser telemetry; these browsers go through the real frontend, so the app's own OpenTelemetry instrumentation sends real fetch spans, navigation timing, clicks, web vitals and resource
timing to `/otlp`, which nginx forwards to the collector. It does not know how the app's telemetry is built; it only clicks.

One visit: open `/signin`, type the customer's ID in the search box and pick them, sometimes look at Trades, Transfers or Tickets, open
the Concierge, click a starter chip or type a question (the flow weights of the Python load generator), then follow the cards of each
answer for up to four more turns: Confirm or Cancel, fill the transfer form (sometimes over $10,000, which compliance holds), "Where is
it?", or a chip. Now and then it rates an answer or clicks "Try again" after an error. It reads the last page for 6 to 12 s, so the
SDK's batch export runs, leaves the page and waits for the exports in flight before it closes the browser. Every visit is a new browser
with a random device (desktop, phone or tablet), locale and time zone; phones and tablets use taps, desktops use the mouse.

It obeys the same switch as the Python load generator: every 5 s it reads `GET /api/ops/loadgen` as `SYS-loadgen` and starts visits only
while `enabled` is true (visits already running finish). Every 15 s it adds its conversations, turns and errors to
`POST /api/ops/loadgen/stats`. The rates and surge in those settings are for the Python load generator; this one runs a fixed number of
visits at a time.

| Variable | Default | |
| --- | --- | --- |
| `WEB_URL` | `http://web:8080` | The web frontend (nginx), not the API. |
| `BROWSER_SESSIONS` | `2` | Visits at the same time. Each one is a browser: about 0.15 CPU and 450 MB. |
| `BROWSER_MIX` | `chromium:2,firefox:1,webkit:1` | Weights of the engines. |
| `BROWSER_MOBILE_SHARE` | `0.4` | Share of Chromium and WebKit visits on a phone or tablet. Playwright's Firefox cannot emulate one. |
| `BROWSER_GAP_S` | `5-20` | Seconds between one visit and the next in the same slot. |

```sh
npm install && npx playwright install --with-deps chromium firefox webkit
node loadgen.mjs --dry-run                               # ten planned visits; no browser, no network
WEB_URL=http://localhost:5173 node loadgen.mjs --once    # one visit per engine against `npm run dev` in ../web; exit 1 if one fails
WEB_URL=http://localhost:5173 node loadgen.mjs           # for ever
```

On Kubernetes it is the Deployment `browser-loadgen` in `k8s/jobs.yaml` (image `fakeco-browser-loadgen:dev`, built by
`scripts/build-images.sh`). The Dockerfile installs only the three headless browsers (about 700 MB compressed, 2.6 GB unpacked). Check a deployment with `kubectl -n fakeco exec deploy/browser-loadgen -- node loadgen.mjs --once`; stop it completely
with `kubectl -n fakeco scale deploy/browser-loadgen --replicas=0`.
