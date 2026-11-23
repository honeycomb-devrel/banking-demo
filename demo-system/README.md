# FakeCo Securities demo system

A fake broker that you can use as an account holder, a support agent, an operations engineer or a compliance officer. It has a responsive
React web app, a chat with a "Concierge" agent, 22 small services, queues, nightly runs, switchable faults and a load generator. Nothing in it
reaches a real trading system, bank or model provider: the money, the venue, the bank and the model are all simulated.

It makes the same telemetry as the generators in this repository (`concierge/`), but from real requests through real services.

| Where | What |
| --- | --- |
| `SPEC.md` | The public API, the people, the chat cards and the telemetry conventions. Start here. |
| `STORIES.md` | The stories of the demo, for the presenter: how to start each one, how to find it in Honeycomb, and why Honeycomb finds it. |
| `services/INTERNALS.md` | Tables, queue messages, internal routes and what each back-office process does. |
| `services/fakeco/` | All Python code. One image; `python -m fakeco.run <service>` starts one service. |
| `services/fakeco/agents/` | The agent loop, the tools, and `policies.py`: what the scripted model "decides". |
| `services/fakeco/model.py` | The simulated model call (tokens, latency, 429, context window). See "Model cost". |
| `services/fakeco/loadgen/` | The load generator (`README.md` there lists its settings). |
| `browser-loadgen/` | The browser load generator: headless Chromium, Firefox and WebKit that use the web app (Playwright). |
| `web/` | The React app and its nginx image (`README.md` there lists routes and decisions). |
| `android/` | The native Android app (sign-in, customer home, Concierge chat, staff overviews) with the OpenTelemetry Android agent; it uses the web pod's `/api` and `/otlp`. `README.md` there lists the telemetry. |
| `k8s/` | Manifests (namespace `fakeco` on the Box). `services.generated.yaml` is written by `scripts/render_services.py`. |
| `k8s-prod/` | The prod overlay of `k8s/`: what the shared EKS cluster needs (namespace `devrel-banking-demo`, no storage). |
| `infra/` | The prod deploy (Pulumi project `devrel-banking-demo`). Its `README.md` is the runbook. |
| `scripts/` | Build, deploy, keys and local run. |

## People

There are no passwords. The sign-in page lists everyone; each browser tab keeps its own person, so open one tab per role.

- Account holders `CUS-0001` to `CUS-0060`. `CUS-0058` to `CUS-0060` are "whales": asking the Concierge to value every holding overflows the model's context window. The fault flag `bulk_asset_positions` is the fix (see "Model cost").
- Support `SUP-ava`, `SUP-ben`: customers, conversations with tool calls, replies into a customer's chat, tickets.
- Operations `OPS-kai`, `OPS-mia`: service health, queues and dead letters, stories, fault flags, the load generator, nightly runs.
- Compliance `CMP-lee`: held transfers (over $10,000, or flagged by fraud-service) and the restricted list.

## Run it on Kubernetes

There are two targets:

| Target | Where | Deploy | Namespace |
| --- | --- | --- | --- |
| **dev** | The Amp Box `kenrimple/k8s-box` (k3s) | `scripts/deploy-to-box.sh` (below) | `fakeco` |
| **prod** | The devrel EKS cluster, `https://devrel-banking-demo.devrel.hny.wtf`, public like the Box | `pulumi up --stack honeycomb-devrel/devrel-banking-demo/prod` in `infra/` (see `infra/README.md`) | `devrel-banking-demo` |

Both run the same manifests (`k8s/`); prod adds the overlay `k8s-prod/`. Each sends to its own Honeycomb environment.

### dev: the Box

```sh
DOCKER="sudo docker" demo-system/scripts/build-images.sh     # builds the three images into demo-system/.build/
demo-system/scripts/deploy-to-box.sh [namespace/box]         # default kenrimple/k8s-box; --no-images applies only the manifests
```

`deploy-to-box.sh` copies the images to the Box, imports them into k3s, applies `k8s/` and waits for the pods. On a 2-vCPU Box the 22
Python services take about 4 minutes to start. For another cluster: push the three images to a registry, change the image names in
`scripts/render_services.py`, `k8s/jobs.yaml` and `k8s/web.yaml`, and run `kubectl apply -k demo-system/k8s`.

The web Service is a NodePort on 30080. On `kenrimple/k8s-box` the Box deployment `otel-demo` forwards its public URL to that port.

## Honeycomb keys

This section is about dev, the Box. In prod, Pulumi writes the Secret from the ESC environment, with the same checks (`infra/README.md`).

All services, the load generator and the browser send OTLP to the `otel-collector` Deployment, and only the collector holds the ingest key.
Until a key is set, the collector counts what it gets and drops it.

The keys live in the Secret `honeycomb` in namespace `fakeco`. Do not write that Secret by hand; run this where `kubectl` reaches the cluster:

```sh
FAKECO_HONEYCOMB_INGEST_KEY=...  FAKECO_HONEYCOMB_CONFIGURATION_KEY=...  demo-system/scripts/set-honeycomb-keys.sh
demo-system/scripts/set-honeycomb-keys.sh --from-file keys.env    # the same names as NAME=value lines; the file is deleted after
demo-system/scripts/set-honeycomb-keys.sh --clear                 # stop sending
```

- The ingest key is required. It sends traces, logs and metrics. The metrics are the CPU, memory, restarts and readiness of the pods and
  containers in `fakeco`, which the collector and its node agent read from Kubernetes (`k8s/collector.yaml`); the services send no metrics.
- The configuration key is optional and needs the "Manage Markers" permission. `concierge-api` uses it for the "View trace" links in the chat and for a marker when a story starts.
  The marker's title names the story, which tells the audience what is broken, so `FAKECO_STORY_MARKERS` in `k8s/config.yaml` is `"off"`.
  To get markers, set it to `"on"`, apply it, and run `kubectl -n fakeco rollout restart deploy/concierge-api`.
  With the same key, `deploy-to-box.sh` makes a `deploy` marker (`deploy <git describe>`, from the apply to all pods ready), and every change on
  "Fault flags" makes a `config` marker titled only "configuration change", which does not name the flag. The fix flag `bulk_asset_positions`
  (`RELEASE_FLAGS` in `services/fakeco/stories.py`) makes a `deploy` marker with a random build id when it is turned on or off (or its time limit ends),
  in place of the `config` marker, so it looks like a release and then a rollback.
  The stories named in `FAKECO_STORY_BUILD_MARKERS` (`k8s/config.yaml`, empty by default) make a `deploy` marker with a random build id when they
  start, which looks like a release and does not name the story. `FAKECO_FAULT_ATTRIBUTES` (`"off"` by default) puts `app.fault.name` and
  `app.fault.active` on the span of a fault flag change.
- `FAKECO_DOGFOOD_INGEST_KEY` is optional: an ingest key of Honeycomb US Dogfood (`api-dogfood.honeycomb.io`). With it the collector
  sends everything to both places; without it, only to the first. Run the script again without it to stop the copy.
- `FAKECO_DOGFOOD_CONFIGURATION_KEY` is optional and needs `FAKECO_DOGFOOD_INGEST_KEY` of the same environment: each story marker then goes to
  Dogfood too. The "View trace" links stay on the first environment.
- The script asks Honeycomb which environment each key belongs to, prints that name, and refuses `trading-system-app` and two keys from different environments. It never prints a key.
- On the Box, kubectl is `sudo k3s kubectl`: run the script there with `KUBECTL="sudo k3s kubectl"`.

At the default load this is roughly one million events a day, plus about 400,000 from settlement-service's account reconciliations, which run while the load generator is on. Stop the load generator when nobody is looking.

## Load generator

It signs in as random account holders and chats, trades and transfers, following the flows of the telemetry generator's stories. Operations
controls it on the "Load generator" page: on/off, conversations and transactions per minute, and "auto stories" (it starts a random story
every 10 to 20 minutes). To stop it completely: `kubectl -n fakeco scale deploy/loadgen --replicas=0`.

The Deployment `browser-loadgen` adds real browsers: two headless Chromium, Firefox or WebKit visits at a time, on desktop, phone and
tablet sizes, that sign in on the web app, browse and chat with the Concierge. They make the browser telemetry (`concierge-web`) that
the API-only load generator cannot. It obeys the same on/off switch; its settings are in `browser-loadgen/README.md`. The image is
about 700 MB compressed and 2.6 GB unpacked, most of it the three browsers.

## Stories and faults

A story is a named set of fault flags with a time limit, for example `trades-service-slow`, `bank-outage-ach-returns` or `rate-limit-afternoon`. Operations
starts and stops them on the "Stories" page; "Fault flags" shows and edits the single flags. The names and effects match the stories of
`python3 -m concierge` in this repository. `STORIES.md` tells each story for the presenter: how to find it in Honeycomb and what it shows.

One flag has no story: `settlement_lot_cache_leak`. It plays out over a long time and starts on its own at every settlement cycle (every 2 h,
on the clock). Each cycle, settlement-service's Bronze-plan reconciliations slow down, one Bronze customer most of all. The pod's memory climbs
until Kubernetes OOM-kills it after about 20 minutes. It repeats every cycle until the flag is turned off (`services/INTERNALS.md`,
"Settlement cycle"). To start it at once, turn the flag on and then start a settlement run on the "Runs" page: a run started by a person opens a
cycle immediately (the load generator's own runs do not). To rehearse, set its `minutes` to 5.

New faults and the `plan` and `tax_lots` columns come from the seed, so a database seeded before them needs the reset in "Start again with fresh data".

## Model cost

No model provider is called. `services/fakeco/model.py` `create()` has the request and response shape of the Anthropic Messages API, and
`agents/policies.py` decides what the "model" answers from the message and the tool results. The agent loop, the tool calls, the specialists
and every back-end request are real. Model spans carry `app.model.simulated=true`. Token counts are computed from the real history, so a
long conversation costs more "tokens", and the whale accounts overflow the context window for real. A model call takes as long as on a real
provider: about 1 s per 25k input tokens to read the prompt, about 1.3 s for each tool result it has to reason over, then 6 ms per output
token. A normal chat turn takes 5 to 10 s; a whale's runaway valuation about 3 min (`concierge-api` gives up after 300 s, `HANG_CAP_S`).

The fault flag `bulk_asset_positions` is the fix for that runaway. While it is on, PortfolioSpecialist has `get_asset_positions` in place of
`get_asset_valuation`: one call with the asset names, an answer of only each name and its position, no daily closes. A whale's valuation then
takes 3 model calls of under 5,000 input tokens each (about 9,000 in all, 10 s) where it took hundreds of thousands and overflowed. The flag is
read on every request to `portfolio-specialist`, so it takes effect within 3 s of the change.

`create()` is the one place to put a real provider call; nothing else knows the model is scripted. That is not built: a real model also
needs real prompts and tool descriptions in place of `policies.py`.

### Which agent uses which model

Three settings in `k8s/config.yaml` (the ConfigMap `fakeco`, the same on the Box and in prod):

| Setting | Default | What it does |
| --- | --- | --- |
| `FAKECO_MODEL_NAME` | `claude-haiku-4-5-20251001` | The model of every agent that `FAKECO_AGENT_MODELS` does not name. |
| `FAKECO_AGENT_MODELS` | `Concierge=claude-sonnet-4-5-20250929,PortfolioSpecialist=claude-sonnet-4-5-20250929` | One model per agent: `Agent=model` pairs separated by commas. The agents are `Concierge`, `PortfolioSpecialist`, `TradesSpecialist`, `TransfersSpecialist`, `RebalanceSpecialist` and `TicketSpecialist`. A pod refuses to make a model call with a value that is not pairs; a misspelled agent name is not caught (that agent keeps the default). |
| `FAKECO_MODEL_SPEED` | `1` | A factor on every simulated wait. `0.3` makes every chat quicker. |

An agent's model is what its telemetry says: the span name `chat <model>`, `gen_ai.request.model` and `gen_ai.response.model` on its
`chat` spans, `gen_ai.request.model` on its `invoke_agent` span, and the Concierge's model on the evaluation records. Honeycomb's cost estimate
uses that model's price. It also sets the latency: the family in the model id is a weight on every part of the call (`model.MODEL_WEIGHTS`:
Haiku 1, Sonnet 1.7, Opus 3, an unknown model counts as Haiku). A normal turn takes about 7 s on Haiku, 12 s on Sonnet and 21 s on Opus.

Mind the time limits when you choose a slow model for `PortfolioSpecialist`: a whale's runaway valuation takes about 1-3 min on Haiku, 2-5 min
on Sonnet and 3-8 min on Opus. The Concierge waits 270 s for a specialist (`SPECIALIST_LIMIT_S`) and `concierge-api` 300 s (`HANG_CAP_S`); past
that the customer sees "The Concierge could not answer", and the specialist's run goes on to the overflow anyway (see STORIES.md).

To change it on the Box without a deploy (the agents read the settings when they start):

```sh
sudo k3s kubectl -n fakeco patch configmap fakeco --type merge -p '{"data":{"FAKECO_AGENT_MODELS":"Concierge=claude-opus-4-1-20250805"}}'
sudo k3s kubectl -n fakeco rollout restart deploy -l fakeco/kind=agent
```

Put the same value in `k8s/config.yaml`, or the next `deploy-to-box.sh` (or `pulumi up` in prod) puts the file's value back.

## Run it on one machine

```sh
cd demo-system/services
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
docker run -d --name fakeco-pg -e POSTGRES_USER=fakeco -e POSTGRES_PASSWORD=fakeco -e POSTGRES_DB=fakeco -p 5432:5432 postgres:16-alpine
FAKECO_LOCAL=1 .venv/bin/python -m fakeco.seed
../scripts/run-local.sh                  # every service; WITH_LOADGEN=1 adds the load generator; the API is on 127.0.0.1:9000
cd ../web && npm install && API_TARGET=http://127.0.0.1:9000 npm run dev
```

With `FAKECO_LOCAL=1` nothing is exported unless `FAKECO_EXPORT=1` is also set.

## Checks

```sh
cd demo-system/services
FAKECO_LOCAL=1 .venv/bin/python -m pytest tests -q            # load generator, rebalance plan, manifests; no network
FAKECO_LOCAL=1 .venv/bin/python scripts/backoffice_check.py   # 16 end-to-end cases; needs the local services running
cd ../web && npm run build
```

## Dependency updates

Dependabot (`.github/dependabot.yml`) opens update PRs every week for the demo system's pip, npm, Gradle and Dockerfile dependencies and for
GitHub Actions. The `demo-system` workflow (`.github/workflows/demo-system.yml`) runs the services tests, the web build and the Android unit tests on each one.

- Minor and patch updates come as one PR per ecosystem. Each major upgrade comes as its own PR, except Kotlin, AGP and the OpenTelemetry
  Android agent, which move together in one PR.
- Python and Node majors in the Dockerfiles are not proposed: CI uses the same versions, so change both by hand.
- Security alerts get a PR as soon as they appear when "Dependabot security updates" is on in the repository settings.
- Nothing merges itself. Review and merge each PR by hand, then build and deploy again.

## Start again with fresh data

```sh
kubectl -n fakeco scale deploy/loadgen deploy/browser-loadgen --replicas=0
kubectl -n fakeco wait --for=delete pod -l 'app in (loadgen, browser-loadgen)' --timeout=60s
kubectl -n fakeco exec deploy/concierge-api -- python -m fakeco.seed --reset
kubectl -n fakeco scale deploy/loadgen deploy/browser-loadgen --replicas=1
```

The reset drops and refills every table in about a second. The services keep running; requests in that second fail, and everyone must sign in again.

## Change something

- A new service: add it to `SERVICES` in `services/fakeco/config.py`, then run `python3 demo-system/scripts/render_services.py`.
- A new chat answer or tool: `services/fakeco/agents/policies.py`, `tools.py` and `cards.py`; the card types are in `SPEC.md` section 3.3.
- A new story: `services/fakeco/stories.py`.
- After a change, build and deploy again. The deploy restarts every pod.
