import { expect } from "chai";
import { CONFIG_CHECKSUM, HONEYCOMB_CHECKSUM, prodManifests, renderOverlay } from "../src/manifests";
import { s3ExportPolicy } from "../src/s3";

const REFS = {
  "fakeco-services:dev": "123.dkr.ecr.eu-west-1.amazonaws.com/devrel-banking-demo-services:src-aaaaaaaaaaaaaaaa",
  "fakeco-web:dev": "123.dkr.ecr.eu-west-1.amazonaws.com/devrel-banking-demo-web:src-bbbbbbbbbbbbbbbb",
  "fakeco-browser-loadgen:dev": "123.dkr.ecr.eu-west-1.amazonaws.com/devrel-banking-demo-browser-loadgen:src-cccccccccccccccc",
};

const S3 = { bucket: "devrel-takeout-telemetry", region: "us-east-1", prefix: "devrel-ai-in-finance-demo" };

const containers = (o: any): any[] => o.spec?.template?.spec?.containers ?? [];
const find = (objs: any[], kind: string, name: string) => objs.find((o) => o.kind === kind && o.metadata.name === name);

describe("the prod overlay (demo-system/k8s-prod), rendered", () => {
  const overlay = renderOverlay();
  const objs = prodManifests(overlay, { images: REFS, honeycombChecksum: "h1", s3Export: S3 });

  it("keeps every namespaced object in devrel-banking-demo and creates no Namespace", () => {
    const namespaced = objs.filter((o) => !["ClusterRole", "ClusterRoleBinding"].includes(o.kind));
    expect([...new Set(namespaced.map((o) => o.metadata.namespace))]).to.deep.equal(["devrel-banking-demo"]);
    expect(objs.filter((o) => o.kind === "Namespace")).to.have.length(0);
  });

  it("names its cluster-wide objects after the project and binds the collector of this namespace", () => {
    const binding = find(objs, "ClusterRoleBinding", "devrel-banking-demo-otel-collector");
    expect(find(objs, "ClusterRole", "devrel-banking-demo-otel-collector")).to.exist;
    expect(binding.roleRef.name).to.equal("devrel-banking-demo-otel-collector");
    expect(binding.subjects).to.deep.equal([
      { kind: "ServiceAccount", name: "otel-collector", namespace: "devrel-banking-demo" },
      { kind: "ServiceAccount", name: "otel-collector-s3", namespace: "devrel-banking-demo" },
    ]);
  });

  it("runs the collector on the contrib image with its own ServiceAccount, the S3 config after the Honeycomb one, and the bucket", () => {
    const pod = find(objs, "Deployment", "otel-collector").spec.template.spec;
    const c = pod.containers[0];
    expect(pod.serviceAccountName).to.equal("otel-collector-s3");
    expect(c.image).to.equal("otel/opentelemetry-collector-contrib:0.165.0");
    expect(c.args).to.deep.equal(["--config=/conf/$(COLLECTOR_CONFIG).yaml", "--config=/conf-s3/s3.yaml"]);
    expect(c.volumeMounts).to.deep.include.members([{ name: "conf", mountPath: "/conf" }, { name: "conf-s3", mountPath: "/conf-s3" }]);
    expect(pod.volumes).to.deep.include({ name: "conf-s3", configMap: { name: "otel-collector-s3" } });
    expect(c.env).to.deep.include.members([
      { name: "S3_EXPORT_BUCKET", value: "devrel-takeout-telemetry" },
      { name: "S3_EXPORT_REGION", value: "us-east-1" },
      { name: "S3_EXPORT_PREFIX", value: "devrel-ai-in-finance-demo" },
    ]);
    expect(find(objs, "ConfigMap", "otel-collector-s3").data["s3.yaml"]).to.include("marshaler: otlp_json");
  });

  it("leaves the node agents, which have no S3 role, on the k8s image and the shared ServiceAccount", () => {
    const pod = find(objs, "DaemonSet", "otel-node-agent").spec.template.spec;
    expect(pod.serviceAccountName).to.equal("otel-collector");
    expect(pod.containers[0].image).to.equal("otel/opentelemetry-collector-k8s:0.165.0");
    expect(pod.containers[0].env.map((e: any) => e.name)).not.to.include("S3_EXPORT_BUCKET");
  });

  it("lets the collector only put objects under its prefix", () => {
    expect(JSON.parse(s3ExportPolicy(S3)).Statement).to.deep.equal([
      { Effect: "Allow", Action: ["s3:PutObject"], Resource: "arn:aws:s3:::devrel-takeout-telemetry/devrel-ai-in-finance-demo/*" },
    ]);
    for (const prefix of ["", "/x", "x/", "x*"]) expect(() => s3ExportPolicy({ ...S3, prefix })).to.throw(/plain prefix/);
  });

  it("runs only ECR images (by source-hash tag) and public images, never a local :dev image", () => {
    const images = objs.flatMap(containers).map((c) => c.image);
    expect(images.filter((i) => i.startsWith("fakeco-"))).to.deep.equal([]);
    expect(images).to.include(REFS["fakeco-services:dev"]);
    expect(find(objs, "Deployment", "web").spec.template.spec.containers[0].image).to.equal(REFS["fakeco-web:dev"]);
    expect(find(objs, "Deployment", "browser-loadgen").spec.template.spec.containers[0].image).to.equal(REFS["fakeco-browser-loadgen:dev"]);
  });

  it("needs no storage: no PVC, no seed Job, and Postgres seeds itself from inside its pod", () => {
    expect(objs.filter((o) => ["PersistentVolumeClaim", "Job"].includes(o.kind))).to.deep.equal([]);
    const pg = find(objs, "Deployment", "postgres").spec.template.spec;
    expect(pg.volumes).to.deep.equal([{ name: "data", emptyDir: { sizeLimit: "2Gi" } }]);
    const seed = pg.containers.find((c: any) => c.name === "seed");
    expect(seed.image).to.equal(REFS["fakeco-services:dev"]);
    expect(seed.env).to.deep.include({ name: "DATABASE_URL", value: "postgresql://fakeco:fakeco@127.0.0.1:5432/fakeco" });
  });

  it("serves web on 8080 as a ClusterIP Service with no NodePort, and points the browsers at it", () => {
    const svc = find(objs, "Service", "web").spec;
    expect(svc.type).to.equal("ClusterIP");
    expect(svc.ports.map((p: any) => [p.port, p.nodePort])).to.deep.equal([[8080, undefined]]);
    const browsers = find(objs, "Deployment", "browser-loadgen").spec.template.spec.containers[0];
    expect(browsers.env).to.deep.include({ name: "WEB_URL", value: "http://web:8080" });
  });

  it("restarts exactly the pods that read the Secret honeycomb when it changes", () => {
    const annotated = objs.filter((o) => o.spec?.template?.metadata?.annotations?.[HONEYCOMB_CHECKSUM]).map((o) => o.metadata.name).sort();
    expect(annotated).to.deep.equal(["concierge-api", "otel-collector"]);
  });

  it("restarts exactly the pods that read a ConfigMap when its data changes, since ConfigMaps are updated in place", () => {
    const sum = (os: any[], name: string) => find(os, "Deployment", name).spec.template.metadata?.annotations?.[CONFIG_CHECKSUM];
    const changed = structuredClone(overlay);
    find(changed, "ConfigMap", "fakeco").data.FAKECO_AGENT_MODELS = "Concierge=claude-opus-4-1-20250805";
    const after = prodManifests(changed, { images: REFS, honeycombChecksum: "h1", s3Export: S3 });
    expect(sum(objs, "portfolio-specialist")).to.match(/^[0-9a-f]{16}$/);
    expect(sum(after, "portfolio-specialist")).to.not.equal(sum(objs, "portfolio-specialist"));   // reads fakeco: restarts
    expect(sum(after, "otel-collector")).to.equal(sum(objs, "otel-collector"));                   // reads only its own ConfigMaps: stays
  });

  it("does not change the rendered overlay it was given", () => {
    expect(find(overlay, "Deployment", "web").spec.template.spec.containers[0].image).to.equal("fakeco-web:dev");
  });

  it("refuses a local image it has no build for", () => {
    const extra = { kind: "Deployment", metadata: { name: "x" }, spec: { template: { spec: { containers: [{ name: "c", image: "fakeco-new:dev" }] } } } };
    expect(() => prodManifests([extra], { images: REFS, honeycombChecksum: "h1", s3Export: S3 })).to.throw(/no image is built for fakeco-new:dev/);
  });
});
