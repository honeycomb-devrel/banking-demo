import * as pulumi from "@pulumi/pulumi";

let installed = false;

/** One setMocks for the whole run: mocha loads every spec into one process. */
export function setupMocks(): void {
  if (installed) return;
  installed = true;
  pulumi.runtime.setMocks(
    {
      newResource: (args) => ({ id: `${args.name}_id`, state: { ...args.inputs } }),
      call: (args) => args.inputs,
    },
    "devrel-banking-demo",
    "prod",
  );
}

export function valueOf<T>(output: pulumi.Output<T>): Promise<T> {
  return new Promise((resolve) => output.apply((v) => resolve(v)));
}
