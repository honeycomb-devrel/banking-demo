import { expect } from "chai";
import * as k8s from "@pulumi/kubernetes";
import { setupMocks, valueOf } from "./mocks";
import { AppResources, createApp } from "../src/app";

setupMocks();

describe("createApp", () => {
  const k8sProvider = new k8s.Provider("test-k8s", { kubeconfig: "{}" });
  const base = {
    namespace: "devrel-banking-demo",
    hostname: "devrel-banking-demo.devrel.hny.wtf",
    certificateArn: "arn:aws:acm:eu-west-1:657166037864:certificate/test",
    honeycombSecretData: { COLLECTOR_CONFIG: "honeycomb-dogfood", HONEYCOMB_INGEST_KEY: "ik" },
    htpasswd: "demo:$2b$10$x\n",
    objects: [],
    k8sProvider,
  };
  let res: AppResources;
  before(() => {
    res = createApp(base);
  });

  it("puts the Secrets the manifests read, under the names they read, in the namespace", async () => {
    expect(await valueOf(res.namespace.metadata.name)).to.equal("devrel-banking-demo");
    expect(await valueOf(res.honeycombSecret.metadata.name)).to.equal("honeycomb");
    expect(await valueOf(res.honeycombSecret.metadata.namespace)).to.equal("devrel-banking-demo");
    expect(await valueOf(res.basicAuthSecret.metadata.name)).to.equal("web-basic-auth");
    expect(await valueOf(res.basicAuthSecret.stringData)).to.deep.equal({ htpasswd: "demo:$2b$10$x\n" });
  });

  it("fronts web:8080 with an internet-facing ALB of its own group, with TLS, /healthz checks and a 120 s idle timeout", async () => {
    const a = await valueOf(res.ingress.metadata.annotations);
    expect(a["kubernetes.io/ingress.class"]).to.equal("alb");
    expect(a["alb.ingress.kubernetes.io/group.name"]).to.equal("devrel-banking-demo");
    expect(a["alb.ingress.kubernetes.io/scheme"]).to.equal("internet-facing");
    expect(a["alb.ingress.kubernetes.io/target-type"]).to.equal("ip");
    expect(a["alb.ingress.kubernetes.io/certificate-arn"]).to.equal(base.certificateArn);
    expect(a["alb.ingress.kubernetes.io/ssl-redirect"]).to.equal("443");
    expect(a["alb.ingress.kubernetes.io/healthcheck-path"]).to.equal("/healthz");
    expect(a["alb.ingress.kubernetes.io/load-balancer-attributes"]).to.equal("idle_timeout.timeout_seconds=120");
    const spec = await valueOf(res.ingress.spec);
    expect(spec.tls).to.deep.equal([{ hosts: [base.hostname], secretName: "devrel-banking-demo-tls" }]);
    expect(spec.rules![0].host).to.equal(base.hostname);
    expect(spec.rules![0].http!.paths[0].backend.service).to.deep.equal({ name: "web", port: { number: 8080 } });
  });

  it("refuses a wildcard hostname, which external-dns would turn into a record for the whole zone", () => {
    expect(() => createApp({ ...base, hostname: "*.devrel.hny.wtf" })).to.throw(/exact host/);
  });
});
