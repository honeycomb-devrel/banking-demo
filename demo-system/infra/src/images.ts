import * as crypto from "crypto";
import * as fs from "fs";
import * as path from "path";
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

/** Directories of a build context that are never part of an image (dependencies, build output, caches). */
const NOT_SOURCE = new Set(["node_modules", "dist", ".git", "__pycache__", ".pytest_cache"]);

/**
 * A tag from the content of a build context (every file's path and bytes): the same source gives the same tag, any change a new one.
 * The program computes it before anything runs, so a preview knows every image reference the manifests use.
 */
export function contextTag(dir: string): string {
  const h = crypto.createHash("sha256");
  const walk = (d: string) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))) {
      if (NOT_SOURCE.has(e.name)) continue;
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.isFile()) h.update(path.relative(dir, p)).update("\0").update(fs.readFileSync(p)).update("\0");
    }
  };
  walk(dir);
  return `src-${h.digest("hex").slice(0, 16)}`;
}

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
  /** The builds: the manifests depend on them, so no pod is pointed at a tag before it is pushed. */
  images: dockerBuild.Image[];
  /** repo:src-<content hash> by local image name. Known in a preview (unlike the digest, which only the build gives), so the preview shows the real diff. */
  refs: Record<LocalImage, pulumi.Output<string>>;
}

/**
 * One ECR repository per image, and a linux/amd64 build pushed into it (the devrel cluster's nodes are m6a.xlarge).
 * The build runs on the machine that runs `pulumi up` and needs Docker there.
 */
export function createImages(): BuiltImages {
  const repos: aws.ecr.Repository[] = [];
  const images: dockerBuild.Image[] = [];
  const refs = {} as Record<LocalImage, pulumi.Output<string>>;

  for (const [local, spec] of Object.entries(IMAGES) as [LocalImage, (typeof IMAGES)[LocalImage]][]) {
    const repo = new aws.ecr.Repository(spec.repo, { name: spec.repo, forceDelete: true });
    new aws.ecr.LifecyclePolicy(spec.repo, { repository: repo.name, policy: LIFECYCLE_POLICY });
    const auth = aws.ecr.getAuthorizationTokenOutput({ registryId: repo.registryId });
    const tag = contextTag(path.resolve(__dirname, "..", spec.context));

    const image = new dockerBuild.Image(
      spec.repo,
      {
        tags: [pulumi.interpolate`${repo.repositoryUrl}:latest`, pulumi.interpolate`${repo.repositoryUrl}:${tag}`],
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
    images.push(image);
    refs[local] = pulumi.interpolate`${repo.repositoryUrl}:${tag}`;
  }
  return { repos, images, refs };
}
