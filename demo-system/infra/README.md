# devrel-banking-demo: the prod deploy

This Pulumi program deploys the demo system (`demo-system/`) to **prod**: the shared devrel EKS cluster in eu-west-1, at
`https://devrel-banking-demo.devrel.hny.wtf`. It works like `honeycombio/takeout-telemetry` (`infra/takeout-telemetry`).

**dev** is the Amp Box `kenrimple/k8s-box`. It is deployed with `scripts/deploy-to-box.sh`, never from here.

| Where | What |
| --- | --- |
| Pulumi | Stack `honeycomb-devrel/devrel-banking-demo/prod` (org/project/stack). Only a prod stack exists. |
| ESC | Environment `honeycomb-devrel/devrel-banking-demo/prod-aws`: the Honeycomb keys. |
| AWS | Account `657166037864` (`really-devrel-sandbox`), region eu-west-1. The cluster comes from the stack `honeycomb-devrel/infra-aws/prod`. |
| ECR | `devrel-banking-demo-services`, `-web` and `-browser-loadgen`. Each keeps its last 10 images. |
| Kubernetes | Namespace `devrel-banking-demo`. The manifests are `demo-system/k8s` plus the overlay `demo-system/k8s-prod`. |

## What it creates

1. **Images.** The three images, built for linux/amd64 on your machine and pushed to ECR. The pods use them by a tag made from a hash of each image's source (`src-...`), so a preview knows every image the manifests name and shows the real diff; a changed source gets a new tag and restarts its pods.
2. **Namespace and Secret.** The Namespace, and the Secret `honeycomb` after the checks below.
3. **Manifests.** `kubectl kustomize ../k8s-prod`, with the ECR images in place. ConfigMaps are updated in place (`enableConfigMapMutable`), and each pod template carries a hash of the ConfigMaps it reads, so a changed setting restarts exactly the pods that read it. The prod overlay changes these things from the Box:
   - Postgres keeps its data in the pod (the cluster has no EBS storage driver) and seeds itself.
   - Web is a ClusterIP Service behind the ALB, with no NodePort.
   - The cluster-wide collector RBAC objects are named `devrel-banking-demo-otel-collector`.
   - The kubelet TLS check is off, because EKS kubelets have self-signed certificates.
   - The services use rolling updates.
   - Postgres and `browser-loadgen` request what they use (measured on the Box).
   - `FAKECO_ENV` is `prod`.
   - The collector runs the contrib image, with its own ServiceAccount `otel-collector-s3`, and also copies everything to S3 (below).
4. **Ingress.**
   - An internet-facing ALB in its own group, `devrel-banking-demo`, with the existing `*.devrel.hny.wtf` certificate.
   - Health checks on `/healthz`; the idle timeout is 330 s (a chat answer can take up to 300 s).
   - external-dns makes the DNS record.

### Honeycomb

The collector sends everything to the **prod Honeycomb environment**, and a copy to the environment **`banking-demo` of the team `devrel-demo`** in Honeycomb US
Dogfood (the prod environment has the same name). Like `scripts/set-honeycomb-keys.sh`, the deploy first asks Honeycomb (`/1/auth`) which environment each key belongs to. It stops when:

- a key belongs to `trading-system-app`;
- the ingest and configuration key are not of one environment;
- a Dogfood key is not a Dogfood key.

The stack outputs `honeycombEnvironment` and `dogfoodEnvironment` show where the data goes. No key is ever printed.
Without `dogfoodIngestKey` only the prod environment gets data.

### S3

The collector also writes every trace, log and metric, as OTLP JSON (`.json`, the format takeout-telemetry's packer reads), to
`s3://devrel-takeout-telemetry/devrel-ai-in-finance-demo/year=…/month=…/day=…/hour=…/minute=…/` (us-east-1). The config keys
`s3ExportBucket`, `s3ExportRegion` and `s3ExportPrefix` in `Pulumi.prod.yaml` set the destination, and
`demo-system/k8s-prod/collector-s3.yaml` has the exporter. The S3 copy has its own pipelines and queue, so when S3 fails,
Honeycomb still gets everything.

The stack creates an IAM role that may only `s3:PutObject` under the prefix (output `s3ExportRoleArn`). It binds the role
to `otel-collector-s3` with an EKS Pod Identity association, so no AWS keys are stored anywhere. A bucket in another
account, or one encrypted with SSE-KMS, also needs a bucket policy or a KMS key grant for that role.

### Access

The site is public, like takeout's and the Box. There are no passwords: people pick who they are on the sign-in page.
Anyone with the URL can use the Operations pages (stories, faults, the load generator) and send telemetry through `/otlp`.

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

## Rotate a key

```sh
pulumi env set honeycomb-devrel/devrel-banking-demo/prod-aws pulumiConfig.honeycombIngestKey '<new key>' --secret
pulumi up --stack honeycomb-devrel/devrel-banking-demo/prod
```

Only the Secret changes, and `otel-collector` and `concierge-api` restart to read it.

## Take it down

`pulumi destroy --stack honeycomb-devrel/devrel-banking-demo/prod` deletes the namespace, the ALB, the DNS record and the ECR repositories.
The Box is not affected.
