import * as crypto from "crypto";
import * as bcrypt from "bcryptjs";

/** The user name the password prompt expects. Only the password is secret. */
export const DEMO_USER = "demo";

/**
 * One htpasswd line for nginx: `demo:<bcrypt hash>`.
 *
 * The salt comes from the password itself, so the same password always gives the same line. With a random salt every
 * `pulumi up` would change the Secret and restart the web pod. A salt derived from the password lets two deployments
 * of the same password share a hash, which is acceptable for one shared demo password.
 */
export function htpasswdLine(password: string): string {
  if (password.length < 8) throw new Error("demoPassword must have at least 8 characters");
  const seed = crypto.createHash("sha256").update(`devrel-banking-demo:${password}`).digest();
  const salt = `$2b$10$${bcrypt.encodeBase64(seed, 16)}`;
  return `${DEMO_USER}:${bcrypt.hashSync(password, salt)}`;
}
