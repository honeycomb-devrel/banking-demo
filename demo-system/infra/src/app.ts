import * as pulumi from "@pulumi/pulumi";
import * as k8s from "@pulumi/kubernetes";

export interface AppConfig {
  namespace: string;
  hostname: string;
  certificateArn: pulumi.Input<string>;
  /** stringData of the Secret `honeycomb` (src/honeycomb.ts). */
  honeycombSecretData: pulumi.Input<Record<string, string>>;
  /** The objects of the prod overlay, images in place (src/manifests.ts). */
  objects: pulumi.Input<any[]>;
  /** What the pods need before they start, such as the collector's Pod Identity association (src/s3.ts). */
  manifestsDependOn?: pulumi.Resource[];
  k8sProvider: k8s.Provider;
}

export interface AppResources {
  namespace: k8s.core.v1.Namespace;
  honeycombSecret: k8s.core.v1.Secret;
  manifests: k8s.yaml.v2.ConfigGroup;
  ingress: k8s.networking.v1.Ingress;
}

/** The web Service of demo-system/k8s. */
const WEB_SERVICE = "web";
const WEB_PORT = 8080;

/**
 * The namespace, the Secret `honeycomb`, the overlay's objects, and an ALB Ingress in front of the web Service, the way
 * takeout-telemetry does it. external-dns makes the DNS record of the hostname; the certificate is the existing one.
 */
export function createApp(cfg: AppConfig): AppResources {
  if (cfg.hostname.includes("*")) throw new Error("hostname must be one exact host");
  const opts = { provider: cfg.k8sProvider };

  const namespace = new k8s.core.v1.Namespace("namespace", { metadata: { name: cfg.namespace } }, opts);
  const ns = namespace.metadata.name;

  const honeycombSecret = new k8s.core.v1.Secret(
    "honeycomb",
    { metadata: { name: "honeycomb", namespace: ns }, stringData: cfg.honeycombSecretData },
    opts,
  );

  const manifests = new k8s.yaml.v2.ConfigGroup(
    "demo-system",
    { objs: cfg.objects },
    { ...opts, dependsOn: [namespace, honeycombSecret, ...(cfg.manifestsDependOn ?? [])] },
  );

  const ingress = new k8s.networking.v1.Ingress(
    "web",
    {
      metadata: {
        name: "web",
        namespace: ns,
        annotations: {
          "kubernetes.io/ingress.class": "alb",
          "alb.ingress.kubernetes.io/group.name": cfg.namespace,
          "alb.ingress.kubernetes.io/scheme": "internet-facing",
          "alb.ingress.kubernetes.io/target-type": "ip",
          "alb.ingress.kubernetes.io/listen-ports": '[{"HTTP": 80, "HTTPS": 443}]',
          "alb.ingress.kubernetes.io/backend-protocol": "HTTP",
          "alb.ingress.kubernetes.io/certificate-arn": cfg.certificateArn,
          "alb.ingress.kubernetes.io/ssl-redirect": "443",
          "alb.ingress.kubernetes.io/healthcheck-path": "/healthz",
          "alb.ingress.kubernetes.io/healthcheck-interval-seconds": "30",
          // a chat answer can take up to 300 s (a runaway valuation; concierge-api's cap) and nginx waits 330 s; the ALB's default is 60 s
          "alb.ingress.kubernetes.io/load-balancer-attributes": "idle_timeout.timeout_seconds=330",
        },
      },
      spec: {
        // The exact host, never a wildcard: external-dns reads the tls hosts and would point *.devrel.hny.wtf at this ALB.
        // The ALB's certificate comes from the certificate-arn annotation, not from this block.
        tls: [{ hosts: [cfg.hostname], secretName: `${cfg.namespace}-tls` }],
        rules: [
          {
            host: cfg.hostname,
            http: {
              paths: [{ path: "/", pathType: "Prefix", backend: { service: { name: WEB_SERVICE, port: { number: WEB_PORT } } } }],
            },
          },
        ],
      },
    },
    { ...opts, dependsOn: [manifests] },
  );

  return { namespace, honeycombSecret, manifests, ingress };
}
