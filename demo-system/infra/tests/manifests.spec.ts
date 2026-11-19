import { expect } from "chai";
import { HONEYCOMB_CHECKSUM, prodManifests, renderOverlay } from "../src/manifests";

const REFS = {
  "fakeco-services:dev": "123.dkr.ecr.eu-west-1.amazonaws.com/devrel-banking-demo-services@sha256:aaa",
  "fakeco-web:dev": "123.dkr.ecr.eu-west-1.amazonaws.com/devrel-banking-demo-web@sha256:bbb",
  "fakeco-browser-loadgen:dev": "123.dkr.ecr.eu-west-1.amazonaws.com/devrel-banking-demo-browser-loadgen@sha256:ccc",
};

const containers = (o: any): any[] => o.spec?.template?.spec?.containers ?? [];
const find = (objs: any[], kind: string, name: string) => objs.find((o) => o.kind === kind && o.metadata.name === name);

describe("the prod overlay (demo-system/k8s-prod), rendered", () => {
  const overlay = renderOverlay();
  const objs = prodManifests(overlay, { images: REFS, honeycombChecksum: "h1" });

  it("keeps every namespaced object in devrel-banking-demo and creates no Namespace", () => {
    const namespaced = objs.filter((o) => !["ClusterRole", "ClusterRoleBinding"].includes(o.kind));
    expect([...new Set(namespaced.map((o) => o.metadata.namespace))]).to.deep.equal(["devrel-banking-demo"]);
    expect(objs.filter((o) => o.kind === "Namespace")).to.have.length(0);
  });

  it("names its cluster-wide objects after the project and binds the collector of this namespace", () => {
    const binding = find(objs, "ClusterRoleBinding", "devrel-banking-demo-otel-collector");
    expect(find(objs, "ClusterRole", "devrel-banking-demo-otel-collector")).to.exist;
    expect(binding.roleRef.name).to.equal("devrel-banking-demo-otel-collector");
    expect(binding.subjects).to.deep.equal([{ kind: "ServiceAccount", name: "otel-collector", namespace: "devrel-banking-demo" }]);
  });

  it("runs only ECR images (pinned by digest) and public images, never a local :dev image", () => {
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

  it("does not change the rendered overlay it was given", () => {
    expect(find(overlay, "Deployment", "web").spec.template.spec.containers[0].image).to.equal("fakeco-web:dev");
  });

  it("refuses a local image it has no build for", () => {
    const extra = { kind: "Deployment", metadata: { name: "x" }, spec: { template: { spec: { containers: [{ name: "c", image: "fakeco-new:dev" }] } } } };
    expect(() => prodManifests([extra], { images: REFS, honeycombChecksum: "h1" })).to.throw(/no image is built for fakeco-new:dev/);
  });
});
