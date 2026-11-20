import * as crypto from "crypto";
import * as pulumi from "@pulumi/pulumi";
import { createClusterProvider } from "./src/cluster";
import { createImages, LocalImage } from "./src/images";
import { honeycombSecret } from "./src/honeycomb";
import { prodManifests, renderOverlay } from "./src/manifests";
import { createApp } from "./src/app";
import { createS3ExportAccess, S3Export } from "./src/s3";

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

// A hash of the Secret, so a changed key restarts the pods that read it. It shows only that something changed.
const honeycombChecksum = pulumi.unsecret(
  hc.data.apply((data) => crypto.createHash("sha256").update(JSON.stringify(data)).digest("hex").slice(0, 16)),
);

const s3Export: S3Export = {
  bucket: config.require("s3ExportBucket"),
  region: config.require("s3ExportRegion"),
  prefix: config.require("s3ExportPrefix"),
};

const cluster = createClusterProvider();
const images = createImages();
const overlay = renderOverlay();
const s3Access = createS3ExportAccess({ s3: s3Export, clusterName: cluster.clusterName, namespace });

const app = createApp({
  namespace,
  hostname,
  certificateArn: config.require("certificateArn"),
  honeycombSecretData: hc.data,
  objects: pulumi
    .all([pulumi.all(images.refs), honeycombChecksum])
    .apply(([refs, sum]) => prodManifests(overlay, { images: refs as Record<LocalImage, string>, honeycombChecksum: sum, s3Export })),
  manifestsDependOn: [s3Access.association, ...images.images],
  k8sProvider: cluster.k8sProvider,
});

export const url = `https://${hostname}`;
export const namespaceName = app.namespace.metadata.name;
export const honeycombEnvironment = pulumi.unsecret(hc.targets.environment);
export const honeycombApiUrl = pulumi.unsecret(hc.targets.apiUrl);
export const dogfoodEnvironment = pulumi.unsecret(hc.targets.apply((t) => t.dogfoodEnvironment ?? "(none)"));
export const ecrRepoUrls = images.repos.map((r) => r.repositoryUrl);
export const s3ExportUrl = `s3://${s3Export.bucket}/${s3Export.prefix}/`;
export const s3ExportRoleArn = s3Access.role.arn;
