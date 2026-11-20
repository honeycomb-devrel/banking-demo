import { execFileSync } from "child_process";
import * as crypto from "crypto";
import * as path from "path";
import * as yaml from "js-yaml";
import { IMAGES, LocalImage } from "./images";
import { S3Export, s3ExportEnv } from "./s3";

/** The prod overlay of demo-system/k8s. */
export const OVERLAY = path.resolve(__dirname, "../../k8s-prod");

/** Pod-template annotation that changes when the Secret `honeycomb` changes, so Kubernetes restarts the pods that read it. */
export const HONEYCOMB_CHECKSUM = "devrel-banking-demo/honeycomb-secret";
/** Pod-template annotation with a hash of the ConfigMaps the pod reads: the provider updates ConfigMaps in place (cluster.ts), and only a
 * changed pod template makes Kubernetes restart the pods that read them. */
export const CONFIG_CHECKSUM = "devrel-banking-demo/config-maps";
/** The Deployments that read the Secret `honeycomb` when they start. */
const HONEYCOMB_READERS = ["otel-collector", "concierge-api"];

/** `kubectl kustomize` of the overlay (kubectl must be on PATH). */
export function renderOverlay(dir: string = OVERLAY): any[] {
  const out = execFileSync("kubectl", ["kustomize", dir], { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  return yaml.loadAll(out).filter((o): o is any => !!o);
}

export interface ManifestInputs {
  images: Record<LocalImage, string>;
  /** A hash (not the keys) of the Secret `honeycomb`. */
  honeycombChecksum: string;
  /** Where the collector copies its telemetry. */
  s3Export: S3Export;
}

/**
 * The overlay's objects with the ECR images in place of the local `:dev` names, and the Secret checksum on the pods
 * that read it, and the S3 destination on the collector. Fails when a container would still use a local image, which no
 * node of the cluster has.
 */
export function prodManifests(objects: any[], inputs: ManifestInputs): any[] {
  const objs = structuredClone(objects);
  const maps = new Map(objs.filter((o) => o.kind === "ConfigMap").map((o) => [o.metadata.name, o]));
  for (const o of objs) {
    const spec = o.spec?.template?.spec;
    if (!spec) continue;
    for (const c of [...(spec.initContainers ?? []), ...spec.containers]) {
      if (c.image in IMAGES) c.image = inputs.images[c.image as LocalImage];
      else if (c.image.startsWith("fakeco-")) throw new Error(`${o.kind}/${o.metadata.name}: no image is built for ${c.image}`);
    }
    const read = [...new Set(configMapsOf(spec))].sort().filter((n) => maps.has(n));
    if (read.length) {
      const meta = (o.spec.template.metadata ??= {});
      const sum = crypto.createHash("sha256").update(JSON.stringify(read.map((n) => [n, maps.get(n).data ?? {}, maps.get(n).binaryData ?? {}]))).digest("hex").slice(0, 16);
      meta.annotations = { ...meta.annotations, [CONFIG_CHECKSUM]: sum };
    }
    if (o.kind === "Deployment" && HONEYCOMB_READERS.includes(o.metadata.name)) {
      const meta = (o.spec.template.metadata ??= {});
      meta.annotations = { ...meta.annotations, [HONEYCOMB_CHECKSUM]: inputs.honeycombChecksum };
    }
    if (o.kind === "Deployment" && o.metadata.name === "otel-collector") {
      const c = spec.containers.find((c: any) => c.name === "collector");
      c.env = [...(c.env ?? []), ...s3ExportEnv(inputs.s3Export)];
    }
  }
  return objs;
}

/** The names of the ConfigMaps a pod spec reads: envFrom, env valueFrom and volumes (projected ones too). */
function configMapsOf(spec: any): string[] {
  const cs = [...(spec.initContainers ?? []), ...(spec.containers ?? [])];
  return [
    ...cs.flatMap((c: any) => (c.envFrom ?? []).map((e: any) => e.configMapRef?.name)),
    ...cs.flatMap((c: any) => (c.env ?? []).map((e: any) => e.valueFrom?.configMapKeyRef?.name)),
    ...(spec.volumes ?? []).flatMap((v: any) => [v.configMap?.name, ...(v.projected?.sources ?? []).map((s: any) => s.configMap?.name)]),
  ].filter(Boolean);
}
