import * as pulumi from "@pulumi/pulumi";
import * as aws from "@pulumi/aws";
import * as dockerBuild from "@pulumi/docker-build";

/** The three images of the demo, by the local name the manifests in demo-system/k8s use (the Box imports them under it). */
export const IMAGES = {
  "fakeco-services:dev": { repo: "devrel-banking-demo-services", context: "../services" },
  "fakeco-web:dev": { repo: "devrel-banking-demo-web", context: "../web" },
  "fakeco-browser-loadgen:dev": { repo: "devrel-banking-demo-browser-loadgen", context: "../browser-loadgen" },
} as const;

export type LocalImage = keyof typeof IMAGES;

/** ECR keeps the last 10 images of each repository; a deploy pushes a new one every time a source changed. */
const LIFECYCLE_POLICY = JSON.stringify({
  rules: [
    {
      rulePriority: 1,
      description: "keep the last 10 images",
      selection: { tagStatus: "any", countType: "imageCountMoreThan", countNumber: 10 },
      action: { type: "expire" },
    },
  ],
});

export interface BuiltImages {
  repos: aws.ecr.Repository[];
  /** Digest-pinned refs (repo@sha256:...) by local image name. */
  refs: Record<LocalImage, pulumi.Output<string>>;
}

/**
 * One ECR repository per image, and a linux/amd64 build pushed into it (the devrel cluster's nodes are m6a.xlarge).
 * The build runs on the machine that runs `pulumi up` and needs Docker there.
 */
export function createImages(): BuiltImages {
  const repos: aws.ecr.Repository[] = [];
  const refs = {} as Record<LocalImage, pulumi.Output<string>>;

  for (const [local, spec] of Object.entries(IMAGES) as [LocalImage, (typeof IMAGES)[LocalImage]][]) {
    const repo = new aws.ecr.Repository(spec.repo, { name: spec.repo, forceDelete: true });
    new aws.ecr.LifecyclePolicy(spec.repo, { repository: repo.name, policy: LIFECYCLE_POLICY });
    const auth = aws.ecr.getAuthorizationTokenOutput({ registryId: repo.registryId });

    const image = new dockerBuild.Image(
      spec.repo,
      {
        tags: [pulumi.interpolate`${repo.repositoryUrl}:latest`],
        context: { location: spec.context },
        platforms: [dockerBuild.Platform.Linux_amd64],
        push: true,
        registries: [{ address: repo.repositoryUrl, username: auth.userName, password: auth.password }],
      },
      // The ECR token changes on every run and makes Pulumi replace the image; without retainOnDelete the replace
      // deletes the pushed manifest (same digest) and the pods cannot pull it. Learned in takeout-telemetry.
      { retainOnDelete: true },
    );

    repos.push(repo);
    refs[local] = image.ref;
  }
  return { repos, refs };
}
