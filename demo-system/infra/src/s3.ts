import * as pulumi from "@pulumi/pulumi";
import * as aws from "@pulumi/aws";

/** Where the collector copies its telemetry (demo-system/k8s-prod/collector-s3.yaml). */
export interface S3Export {
  bucket: string;
  region: string;
  /** Key prefix, without slashes at either end. */
  prefix: string;
}

/** The collector's own ServiceAccount (collector-s3.yaml): only it gets the role. */
export const S3_SERVICE_ACCOUNT = "otel-collector-s3";

/** The env vars that collector-s3.yaml reads. */
export function s3ExportEnv(s3: S3Export): { name: string; value: string }[] {
  return [
    { name: "S3_EXPORT_BUCKET", value: s3.bucket },
    { name: "S3_EXPORT_REGION", value: s3.region },
    { name: "S3_EXPORT_PREFIX", value: s3.prefix },
  ];
}

/** Only s3:PutObject, and only under the prefix: the exporter writes new objects and never reads, lists or deletes. */
export function s3ExportPolicy(s3: S3Export): string {
  if (!s3.prefix || s3.prefix.startsWith("/") || s3.prefix.endsWith("/") || s3.prefix.includes("*")) {
    throw new Error(`s3ExportPrefix must be a plain prefix such as "devrel-ai-in-finance-demo", not "${s3.prefix}"`);
  }
  return JSON.stringify({
    Version: "2012-10-17",
    Statement: [{ Effect: "Allow", Action: ["s3:PutObject"], Resource: `arn:aws:s3:::${s3.bucket}/${s3.prefix}/*` }],
  });
}

/**
 * An IAM role that may write under the prefix, bound to the collector's ServiceAccount with EKS Pod Identity (the cluster
 * runs the eks-pod-identity-agent addon; external-dns gets its role the same way). The pod must start after the association
 * exists, or it gets no credentials.
 */
export function createS3ExportAccess(args: { s3: S3Export; clusterName: pulumi.Input<string>; namespace: string }) {
  const role = new aws.iam.Role("otel-collector-s3", {
    assumeRolePolicy: JSON.stringify({
      Version: "2012-10-17",
      Statement: [{ Effect: "Allow", Principal: { Service: "pods.eks.amazonaws.com" }, Action: ["sts:AssumeRole", "sts:TagSession"] }],
    }),
    tags: { ManagedBy: "Pulumi", Project: "devrel-banking-demo" },
  });
  const policy = new aws.iam.RolePolicy("otel-collector-s3", { role: role.id, policy: s3ExportPolicy(args.s3) });
  const association = new aws.eks.PodIdentityAssociation(
    "otel-collector-s3",
    { clusterName: args.clusterName, namespace: args.namespace, serviceAccount: S3_SERVICE_ACCOUNT, roleArn: role.arn },
    { dependsOn: [policy] },
  );
  return { role, association };
}
