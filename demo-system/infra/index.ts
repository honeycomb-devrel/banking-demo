import * as crypto from "crypto";
import * as pulumi from "@pulumi/pulumi";
import { createClusterProvider } from "./src/cluster";
import { createImages, LocalImage } from "./src/images";
import { honeycombSecret } from "./src/honeycomb";
import { htpasswdLine } from "./src/password";
import { prodManifests, renderOverlay } from "./src/manifests";
import { createApp } from "./src/app";

// Only a prod stack exists: dev is the Amp Box (demo-system/scripts/deploy-to-box.sh), which this program never touches.
if (pulumi.getStack() !== "prod") throw new Error(`devrel-banking-demo has only a prod stack, not ${pulumi.getStack()}`);

const config = new pulumi.Config();
const namespace = config.require("namespace");
const hostname = config.require("hostname");

const hc = pulumi
  .all([
    config.requireSecret("honeycombIngestKey"),
    config.requireSecret("honeycombConfigurationKey"),
    config.getSecret("dogfoodIngestKey"),
    config.getSecret("dogfoodConfigurationKey"),
  ])
  .apply(([ingestKey, configurationKey, dogfoodIngestKey, dogfoodConfigurationKey]) =>
    honeycombSecret({ ingestKey, configurationKey, dogfoodIngestKey, dogfoodConfigurationKey }, fetch),
  );
const htpasswd = config.requireSecret("demoPassword").apply((p) => `${htpasswdLine(p)}\n`);

// Hashes of the Secrets, so a changed key or password restarts the pods that read it. They show only that something changed.
const sha = (s: string) => crypto.createHash("sha256").update(s).digest("hex").slice(0, 16);
const checksums = pulumi.unsecret(
  pulumi.all([hc.data, htpasswd]).apply(([data, h]) => ({ honeycomb: sha(JSON.stringify(data)), basicAuth: sha(h) })),
);

const cluster = createClusterProvider();
const images = createImages();
const overlay = renderOverlay();

const app = createApp({
  namespace,
  hostname,
  certificateArn: config.require("certificateArn"),
  honeycombSecretData: hc.data,
  htpasswd,
  objects: pulumi
    .all([pulumi.all(images.refs), checksums])
    .apply(([refs, sums]) => prodManifests(overlay, { images: refs as Record<LocalImage, string>, checksums: sums })),
  k8sProvider: cluster.k8sProvider,
});

export const url = `https://${hostname}`;
export const namespaceName = app.namespace.metadata.name;
export const honeycombEnvironment = pulumi.unsecret(hc.targets.environment);
export const honeycombApiUrl = pulumi.unsecret(hc.targets.apiUrl);
export const dogfoodEnvironment = pulumi.unsecret(hc.targets.apply((t) => t.dogfoodEnvironment ?? "(none)"));
export const ecrRepoUrls = images.repos.map((r) => r.repositoryUrl);
