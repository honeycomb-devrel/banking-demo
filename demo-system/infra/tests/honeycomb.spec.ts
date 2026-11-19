import { expect } from "chai";
import { DOGFOOD_URL, Fetch, honeycombSecret } from "../src/honeycomb";

const US = "https://api.honeycomb.io";
const EU = "https://api.eu1.honeycomb.io";

/** A Honeycomb that knows each key in one place: key -> [url, environment slug]. Records every URL asked. */
function fakeHoneycomb(known: Record<string, [string, string]>) {
  const asked: string[] = [];
  const fetchFn: Fetch = async (url, init) => {
    asked.push(url);
    const hit = known[init.headers["X-Honeycomb-Team"]];
    const ok = !!hit && url === `${hit[0]}/1/auth`;
    return { ok, json: async () => (ok ? { environment: { slug: hit![1] } } : { error: "unknown API key" }) };
  };
  return { fetchFn, asked };
}

async function rejection(p: Promise<unknown>): Promise<string> {
  try {
    await p;
  } catch (e) {
    return (e as Error).message;
  }
  throw new Error("expected a rejection");
}

describe("honeycombSecret", () => {
  it("writes both destinations when Dogfood keys are given, with the region the keys belong to", async () => {
    const hc = fakeHoneycomb({ ik: [EU, "Banking-Prod"], ck: [EU, "banking-prod"], dk: [DOGFOOD_URL, "banking-demo-dogfood"], dc: [DOGFOOD_URL, "banking-demo-dogfood"] });
    const s = await honeycombSecret({ ingestKey: "ik", configurationKey: "ck", dogfoodIngestKey: "dk", dogfoodConfigurationKey: "dc" }, hc.fetchFn);
    expect(s.targets).to.deep.equal({ environment: "banking-prod", apiUrl: EU, dogfoodEnvironment: "banking-demo-dogfood" });
    expect(s.data).to.deep.equal({
      COLLECTOR_CONFIG: "honeycomb-dogfood",
      HONEYCOMB_API_URL: EU,
      HONEYCOMB_INGEST_KEY: "ik",
      HONEYCOMB_CONFIGURATION_KEY: "ck",
      HONEYCOMB_DOGFOOD_INGEST_KEY: "dk",
      HONEYCOMB_DOGFOOD_CONFIGURATION_KEY: "dc",
    });
  });

  it("sends to the first environment only without a Dogfood key", async () => {
    const hc = fakeHoneycomb({ ik: [US, "banking-prod"], ck: [US, "banking-prod"] });
    const s = await honeycombSecret({ ingestKey: "ik", configurationKey: "ck" }, hc.fetchFn);
    expect(s.data.COLLECTOR_CONFIG).to.equal("honeycomb");
    expect(s.data.HONEYCOMB_DOGFOOD_INGEST_KEY).to.equal("");
    expect(s.targets.dogfoodEnvironment).to.equal(undefined);
    expect(hc.asked.some((u) => u.startsWith(DOGFOOD_URL))).to.equal(false);
  });

  it("refuses a key of trading-system-app, whatever its case", async () => {
    const hc = fakeHoneycomb({ ik: [US, "Trading-System-App"], ck: [US, "trading-system-app"] });
    expect(await rejection(honeycombSecret({ ingestKey: "ik", configurationKey: "ck" }, hc.fetchFn))).to.match(/trading-system-app/);
  });

  it("refuses a Dogfood key that belongs to trading-system-app", async () => {
    const hc = fakeHoneycomb({ ik: [US, "banking-prod"], ck: [US, "banking-prod"], dk: [DOGFOOD_URL, "trading-system-app"] });
    expect(await rejection(honeycombSecret({ ingestKey: "ik", configurationKey: "ck", dogfoodIngestKey: "dk" }, hc.fetchFn))).to.match(/trading-system-app/);
  });

  it("refuses an ingest key and a configuration key of different environments", async () => {
    const hc = fakeHoneycomb({ ik: [US, "banking-prod"], ck: [US, "banking-dev"] });
    expect(await rejection(honeycombSecret({ ingestKey: "ik", configurationKey: "ck" }, hc.fetchFn))).to.match(/different environments/);
  });

  it("refuses keys of the same environment name in different regions", async () => {
    const hc = fakeHoneycomb({ ik: [US, "banking-prod"], ck: [EU, "banking-prod"] });
    expect(await rejection(honeycombSecret({ ingestKey: "ik", configurationKey: "ck" }, hc.fetchFn))).to.match(/different environments/);
  });

  it("asks only Dogfood about the Dogfood key, so a production key given as one is refused", async () => {
    const hc = fakeHoneycomb({ ik: [US, "banking-prod"], ck: [US, "banking-prod"], dk: [US, "banking-demo-dogfood"] });
    expect(await rejection(honeycombSecret({ ingestKey: "ik", configurationKey: "ck", dogfoodIngestKey: "dk" }, hc.fetchFn))).to.match(/does not accept dogfoodIngestKey/);
  });

  it("refuses a Dogfood configuration key without the Dogfood ingest key", async () => {
    const hc = fakeHoneycomb({ ik: [US, "banking-prod"], ck: [US, "banking-prod"], dc: [DOGFOOD_URL, "banking-demo-dogfood"] });
    expect(await rejection(honeycombSecret({ ingestKey: "ik", configurationKey: "ck", dogfoodConfigurationKey: "dc" }, hc.fetchFn))).to.match(/needs dogfoodIngestKey/);
  });

  it("never puts a key in an error message", async () => {
    const hc = fakeHoneycomb({});
    const msg = await rejection(honeycombSecret({ ingestKey: "hcaik_secret_value", configurationKey: "ck" }, hc.fetchFn));
    expect(msg).to.match(/does not accept honeycombIngestKey/);
    expect(msg).not.to.include("hcaik_secret_value");
  });
});
