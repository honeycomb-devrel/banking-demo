import { execFileSync } from "child_process";
import * as path from "path";
import * as yaml from "js-yaml";
import { IMAGES, LocalImage } from "./images";

/** The prod overlay of demo-system/k8s. */
export const OVERLAY = path.resolve(__dirname, "../../k8s-prod");

/** Pod-template annotations that change when a Secret the pod reads at start changes, so Kubernetes restarts it. */
export const CHECKSUM_ANNOTATIONS = {
  honeycomb: "devrel-banking-demo/honeycomb-secret",
  basicAuth: "devrel-banking-demo/basic-auth-secret",
};
/** The Deployments that read each Secret when they start. */
const READERS = {
  honeycomb: ["otel-collector", "concierge-api"],
  basicAuth: ["web"],
};

/** `kubectl kustomize` of the overlay (kubectl must be on PATH). */
export function renderOverlay(dir: string = OVERLAY): any[] {
  const out = execFileSync("kubectl", ["kustomize", dir], { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  return yaml.loadAll(out).filter((o): o is any => !!o);
}

export interface ManifestInputs {
  images: Record<LocalImage, string>;
  /** Hashes (not the secrets) of the Secrets `honeycomb` and `web-basic-auth`. */
  checksums: { honeycomb: string; basicAuth: string };
}

/**
 * The overlay's objects with the ECR images in place of the local `:dev` names, and the Secret checksums on the pods
 * that read them. Fails when a container would still use a local image, which no node of the cluster has.
 */
export function prodManifests(objects: any[], inputs: ManifestInputs): any[] {
  const objs = structuredClone(objects);
  for (const o of objs) {
    const spec = o.spec?.template?.spec;
    if (!spec) continue;
    for (const c of [...(spec.initContainers ?? []), ...spec.containers]) {
      if (c.image in IMAGES) c.image = inputs.images[c.image as LocalImage];
      else if (c.image.startsWith("fakeco-")) throw new Error(`${o.kind}/${o.metadata.name}: no image is built for ${c.image}`);
    }
    for (const which of ["honeycomb", "basicAuth"] as const) {
      if (o.kind === "Deployment" && READERS[which].includes(o.metadata.name)) {
        const meta = (o.spec.template.metadata ??= {});
        meta.annotations = { ...meta.annotations, [CHECKSUM_ANNOTATIONS[which]]: inputs.checksums[which] };
      }
    }
  }
  return objs;
}
