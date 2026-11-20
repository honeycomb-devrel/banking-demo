import * as pulumi from "@pulumi/pulumi";
import * as aws from "@pulumi/aws";
import * as k8s from "@pulumi/kubernetes";

/** The stack that owns the shared devrel EKS cluster (honeycombio/devrel-opentelemetry-demo-infra, infra-aws/). */
export const INFRA_STACK = "honeycomb-devrel/infra-aws/prod";
/** The cluster's region; the stack's aws:region is the same, so the default AWS provider is used. */
export const CLUSTER_REGION = "eu-west-1";

export interface ClusterResources {
  clusterName: pulumi.Output<string>;
  kubeconfig: pulumi.Output<string>;
  k8sProvider: k8s.Provider;
}

/**
 * A Kubernetes provider for the devrel EKS cluster, as takeout-telemetry does it. The cluster name always comes from the
 * infra stack: the account has more than one cluster tagged main-eksCluster. Credentials come from `aws eks get-token`,
 * so whoever runs `pulumi up` needs an AWS SSO session for the account.
 */
export function createClusterProvider(): ClusterResources {
  const infra = new pulumi.StackReference(INFRA_STACK);
  const clusterName = infra.getOutput("clusterName") as pulumi.Output<string>;
  const cluster = aws.eks.getClusterOutput({ name: clusterName });

  const kubeconfig = pulumi.all([clusterName, cluster]).apply(([name, c]) =>
    JSON.stringify({
      apiVersion: "v1",
      kind: "Config",
      clusters: [{ name: "eks", cluster: { server: c.endpoint, "certificate-authority-data": c.certificateAuthorities[0].data } }],
      contexts: [{ name: "eks", context: { cluster: "eks", user: "aws" } }],
      "current-context": "eks",
      users: [
        {
          name: "aws",
          user: {
            exec: {
              apiVersion: "client.authentication.k8s.io/v1beta1",
              command: "aws",
              args: ["--region", CLUSTER_REGION, "eks", "get-token", "--cluster-name", name, "--output", "json"],
            },
          },
        },
      ],
    }),
  );

  // ConfigMaps are updated in place: the manifests name theirs (fakeco, otel-collector-s3), and the provider's default, a replace,
  // creates the new one under the same name before deleting the old one, which fails with "already exists".
  const k8sProvider = new k8s.Provider("eks", { kubeconfig, enableConfigMapMutable: true });
  return { clusterName, kubeconfig, k8sProvider };
}
