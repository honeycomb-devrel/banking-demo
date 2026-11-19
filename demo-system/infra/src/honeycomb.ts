/**
 * The Secret `honeycomb` for prod, with the rules of demo-system/scripts/set-honeycomb-keys.sh: Honeycomb says which
 * environment each key belongs to (an environment name stored next to a key means nothing), `trading-system-app` is
 * refused, and the keys of one destination must belong to one environment. No key is ever printed.
 */

export const FORBIDDEN_ENVIRONMENT = "trading-system-app";
export const REGIONS = ["https://api.honeycomb.io", "https://api.eu1.honeycomb.io"];
export const DOGFOOD_URL = "https://api-dogfood.honeycomb.io";

export interface HoneycombKeys {
  ingestKey: string;
  configurationKey: string;
  dogfoodIngestKey?: string;
  dogfoodConfigurationKey?: string;
}

/** What the deploy may show: environment names and URLs, never keys. */
export interface HoneycombTargets {
  environment: string;
  apiUrl: string;
  dogfoodEnvironment?: string;
}

export interface HoneycombSecret {
  targets: HoneycombTargets;
  /** stringData of the Secret `honeycomb`, with the same keys set-honeycomb-keys.sh writes. */
  data: Record<string, string>;
}

export type Fetch = (url: string, init: { headers: Record<string, string> }) => Promise<{ ok: boolean; json(): Promise<any> }>;

/** The environment slug of a key and the Honeycomb URL that knows it, or undefined. */
async function lookup(fetchFn: Fetch, key: string, urls: string[]): Promise<{ slug: string; url: string } | undefined> {
  for (const url of urls) {
    try {
      const r = await fetchFn(`${url}/1/auth`, { headers: { "X-Honeycomb-Team": key } });
      if (!r.ok) continue;
      const slug = (await r.json())?.environment?.slug;
      if (typeof slug === "string" && slug) return { slug: slug.toLowerCase(), url };
    } catch {
      // try the next region
    }
  }
  return undefined;
}

async function environmentOf(fetchFn: Fetch, name: string, key: string, urls: string[]) {
  const found = await lookup(fetchFn, key, urls);
  if (!found) throw new Error(`Honeycomb does not accept ${name} (asked ${urls.join(" and ")}).`);
  if (found.slug === FORBIDDEN_ENVIRONMENT) {
    throw new Error(`${name} belongs to the environment ${FORBIDDEN_ENVIRONMENT}, the real application. This demo must not send there.`);
  }
  return found;
}

export async function honeycombSecret(keys: HoneycombKeys, fetchFn: Fetch): Promise<HoneycombSecret> {
  const ingest = await environmentOf(fetchFn, "honeycombIngestKey", keys.ingestKey, REGIONS);
  const config = await environmentOf(fetchFn, "honeycombConfigurationKey", keys.configurationKey, REGIONS);
  if (config.slug !== ingest.slug || config.url !== ingest.url) {
    throw new Error(
      `honeycombIngestKey and honeycombConfigurationKey belong to different environments (${ingest.slug} and ${config.slug}): the trace links would point at the wrong one.`,
    );
  }

  let dogfoodEnvironment: string | undefined;
  if (keys.dogfoodIngestKey) {
    dogfoodEnvironment = (await environmentOf(fetchFn, "dogfoodIngestKey", keys.dogfoodIngestKey, [DOGFOOD_URL])).slug;
    if (keys.dogfoodConfigurationKey) {
      const markers = await environmentOf(fetchFn, "dogfoodConfigurationKey", keys.dogfoodConfigurationKey, [DOGFOOD_URL]);
      if (markers.slug !== dogfoodEnvironment) {
        throw new Error(`The two Dogfood keys belong to different environments (${dogfoodEnvironment} and ${markers.slug}).`);
      }
    }
  } else if (keys.dogfoodConfigurationKey) {
    throw new Error("dogfoodConfigurationKey needs dogfoodIngestKey: markers in Dogfood without the data there.");
  }

  return {
    targets: { environment: ingest.slug, apiUrl: ingest.url, dogfoodEnvironment },
    data: {
      COLLECTOR_CONFIG: keys.dogfoodIngestKey ? "honeycomb-dogfood" : "honeycomb",
      HONEYCOMB_API_URL: ingest.url,
      HONEYCOMB_INGEST_KEY: keys.ingestKey,
      HONEYCOMB_CONFIGURATION_KEY: keys.configurationKey,
      HONEYCOMB_DOGFOOD_INGEST_KEY: keys.dogfoodIngestKey ?? "",
      HONEYCOMB_DOGFOOD_CONFIGURATION_KEY: keys.dogfoodIngestKey ? (keys.dogfoodConfigurationKey ?? "") : "",
    },
  };
}
