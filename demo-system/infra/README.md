# devrel-banking-demo: the prod deploy

This Pulumi program deploys the demo system (`demo-system/`) to **prod**: the shared devrel EKS cluster in eu-west-1, at
`https://devrel-banking-demo.devrel.hny.wtf`. It works like `honeycombio/takeout-telemetry` (`infra/takeout-telemetry`).

**dev** is the Amp Box `kenrimple/k8s-box`. It is deployed with `scripts/deploy-to-box.sh`, never from here.

| Where | What |
| --- | --- |
| Pulumi | Stack `honeycomb-devrel/devrel-banking-demo/prod` (org/project/stack). Only a prod stack exists. |
| ESC | Environment `honeycomb-devrel/devrel-banking-demo/prod-aws`: the keys and the password. |
| AWS | Account `657166037864` (`really-devrel-sandbox`), region eu-west-1. The cluster comes from the stack `honeycomb-devrel/infra-aws/prod`. |
| ECR | `devrel-banking-demo-services`, `-web` and `-browser-loadgen`. Each keeps its last 10 images. |
| Kubernetes | Namespace `devrel-banking-demo`. The manifests are `demo-system/k8s` plus the overlay `demo-system/k8s-prod`. |

## What it creates

1. **Images.** The three images, built for linux/amd64 on your machine and pushed to ECR. The pods use them by digest.
2. **Namespace and Secrets.**
   - The Namespace.
   - The Secret `honeycomb`, after the checks below.
   - The Secret `web-basic-auth`: the bcrypt hash of the password, never the password.
3. **Manifests.** `kubectl kustomize ../k8s-prod`, with the ECR images in place. The prod overlay changes these things from the Box:
   - Postgres keeps its data in the pod (the cluster has no EBS storage driver) and seeds itself.
   - Web is a ClusterIP Service and asks for the password on port 8080.
   - `browser-loadgen` uses port 8081 inside the cluster, which never asks for the password.
   - The cluster-wide collector RBAC objects are named `devrel-banking-demo-otel-collector`.
   - The kubelet TLS check is off, because EKS kubelets have self-signed certificates.
   - The services use rolling updates.
   - Postgres and `browser-loadgen` request what they use (measured on the Box).
   - `FAKECO_ENV` is `prod`.
4. **Ingress.**
   - An internet-facing ALB in its own group, `devrel-banking-demo`, with the existing `*.devrel.hny.wtf` certificate.
   - Health checks on `/healthz`; the idle timeout is 120 s.
   - external-dns makes the DNS record.

### Honeycomb

The collector sends everything to the **prod Honeycomb environment**, and a copy to the environment **`banking-demo` of the team `devrel-demo`** in Honeycomb US
Dogfood (the prod environment has the same name). Like `scripts/set-honeycomb-keys.sh`, the deploy first asks Honeycomb (`/1/auth`) which environment each key belongs to. It stops when:

- a key belongs to `trading-system-app`;
- the ingest and configuration key are not of one environment;
- a Dogfood key is not a Dogfood key.

The stack outputs `honeycombEnvironment` and `dogfoodEnvironment` show where the data goes. No key is ever printed.
Without `dogfoodIngestKey` only the prod environment gets data.

### The password

The web app asks for one shared password: user `demo`, password `demoPassword` from ESC. `/healthz` never asks.
Inside the app, people still pick who they are on the sign-in page.

## Before the first deploy

1. You need these tools:
   - Pulumi CLI, logged in to the org `honeycomb-devrel` (`pulumi login`).
   - ESC: it is part of the Pulumi CLI as `pulumi env` (a standalone `esc` CLI also exists).
   - AWS CLI with an SSO session for account 657166037864 (`aws sso login`, then `export AWS_PROFILE=...`).
   - Docker.
   - kubectl.
   - Node.js 22.
2. Make the ESC environment and fill it. No certificate is needed: the stack uses the existing wildcard certificate of
   `devrel.hny.wtf` that takeout-telemetry's ALB uses; its ARN is in `Pulumi.prod.yaml`.

```sh copy Copy ESC Setup
E=honeycomb-devrel/devrel-banking-demo/prod-aws
pulumi env init $E
pulumi env set $E pulumiConfig.honeycombIngestKey '...' --secret
pulumi env set $E pulumiConfig.honeycombConfigurationKey '...' --secret
pulumi env set $E pulumiConfig.dogfoodIngestKey '...' --secret
pulumi env set $E pulumiConfig.dogfoodConfigurationKey '...' --secret
pulumi env set $E pulumiConfig.demoPassword '...' --secret
```

3. Create the stack once: `pulumi stack init honeycomb-devrel/devrel-banking-demo/prod`. Always pass the full org/project/stack name: a shorter one can resolve to another org or project (takeout ran into that).

## Deploy

```sh
cd demo-system/infra
npm ci
npm test                                                # no network, no AWS: key checks, the rendered overlay, the Ingress
pulumi preview --stack honeycomb-devrel/devrel-banking-demo/prod
pulumi up --stack honeycomb-devrel/devrel-banking-demo/prod                 # a person runs this, after reading the preview
```

The first `up` takes a while. It builds and pushes about 1 GB of images (most of it the browsers), and the 22 services start after Postgres has seeded.

Afterwards:

```sh
pulumi stack output --stack honeycomb-devrel/devrel-banking-demo/prod       # url, honeycombEnvironment, dogfoodEnvironment, ecrRepoUrls
aws eks update-kubeconfig --region eu-west-1 --name "$(pulumi stack output clusterName --stack honeycomb-devrel/infra-aws/prod)"
kubectl -n devrel-banking-demo get pods
```

The README of `demo-system` covers the commands that work on any cluster, such as starting again with fresh data and stopping the load generator. Use namespace
`devrel-banking-demo` instead of `fakeco`. In prod, `pulumi up` sets the load generator replicas back to the manifests' value.

## Rotate the password or a key

```sh
pulumi env set honeycomb-devrel/devrel-banking-demo/prod-aws pulumiConfig.demoPassword '<new password>' --secret
pulumi up --stack honeycomb-devrel/devrel-banking-demo/prod
```

Only the Secret changes, and the pods that read it restart:

- **Password:** the web pod restarts, in about 30 s. Browsers ask for the new password.
- **Key:** `otel-collector` and `concierge-api` restart.

To read the password: `pulumi env get honeycomb-devrel/devrel-banking-demo/prod-aws --show-secrets`.

## Take it down

`pulumi destroy --stack honeycomb-devrel/devrel-banking-demo/prod` deletes the namespace, the ALB, the DNS record and the ECR repositories.
The Box is not affected.
