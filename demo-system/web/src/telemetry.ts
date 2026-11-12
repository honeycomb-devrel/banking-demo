// Browser telemetry, section 4 of the specification: OTLP/HTTP JSON to
// <otlp_path>/v1/traces, W3C traceparent on /api calls, and the app.* and
// session.id attributes on every span. Everything here fails quietly: if the
// collector is not there, the app works the same.
import type { Context } from "@opentelemetry/api";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { WebTracerProvider } from "@opentelemetry/sdk-trace-web";
import { BatchSpanProcessor, type Span, type SpanProcessor } from "@opentelemetry/sdk-trace-base";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { registerInstrumentations } from "@opentelemetry/instrumentation";
import { FetchInstrumentation } from "@opentelemetry/instrumentation-fetch";
import { DocumentLoadInstrumentation } from "@opentelemetry/instrumentation-document-load";
import { session } from "./api";
import type { AppConfig, Person } from "./types";

const SESSION_KEY = "fakeco.session";

/** One id per browser tab, so two tabs are two sessions. */
export const sessionId: string = (() => {
  let id = sessionStorage.getItem(SESSION_KEY);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(SESSION_KEY, id);
  }
  return id;
})();

let persona: Person | null = session.user;

/** Called by the sign-in code whenever the person changes. */
export function setTelemetryPersona(p: Person | null) {
  persona = p;
}

/** Adds the attributes that belong on every browser span. */
class PersonaProcessor implements SpanProcessor {
  onStart(span: Span, _ctx: Context) {
    void _ctx;
    span.setAttribute("session.id", sessionId);
    if (persona) {
      span.setAttribute(persona.role === "customer" ? "app.customer.id" : "app.staff.id", persona.id);
      span.setAttribute("app.persona.role", persona.role);
    }
  }
  onEnd() {}
  forceFlush() {
    return Promise.resolve();
  }
  shutdown() {
    return Promise.resolve();
  }
}

let started = false;

export function startTelemetry(config: AppConfig) {
  if (started || !config.otlp_path) return;
  started = true;
  try {
    const base = config.otlp_path.replace(/\/$/, "");
    const provider = new WebTracerProvider({
      resource: resourceFromAttributes({
        "service.name": config.service_name || "concierge-web",
        "service.namespace": "fakeco-securities",
        "service.version": config.version,
        "deployment.environment.name": config.environment,
      }),
      spanProcessors: [
        new PersonaProcessor(),
        new BatchSpanProcessor(new OTLPTraceExporter({ url: `${base}/v1/traces` })),
      ],
    });
    provider.register();
    registerInstrumentations({
      tracerProvider: provider,
      instrumentations: [
        new DocumentLoadInstrumentation(),
        new FetchInstrumentation({
          // Same-origin calls get traceparent anyway; this makes it explicit.
          propagateTraceHeaderCorsUrls: [/\/api\//],
          ignoreUrls: [new RegExp(`${base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}/v1/`)],
          requestHook(span, request) {
            // Name the span "POST /api/chat" like the others, and mark chat
            // sends with app.chat.chip.
            try {
              const attrs = (span as unknown as { attributes?: Record<string, unknown> }).attributes ?? {};
              const method = String(attrs["http.request.method"] ?? ("method" in request && request.method) ?? "GET");
              const path = new URL(String(attrs["url.full"] ?? ""), location.href).pathname;
              span.updateName(`${method.toUpperCase()} ${path}`);
              if (path === "/api/chat" && "body" in request && typeof request.body === "string") {
                span.setAttribute("app.chat.chip", JSON.parse(request.body).chip === true);
              }
            } catch {
              /* keep the default name */
            }
          },
        }),
      ],
    });
  } catch {
    /* telemetry must never break the app */
  }
}
