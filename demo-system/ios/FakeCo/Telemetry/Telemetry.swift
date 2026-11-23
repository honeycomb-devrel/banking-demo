// OpenTelemetry for the iOS app: opentelemetry-swift 2.6.0 (core API and SDK from opentelemetry-swift-core), OTLP/HTTP
// to the demo collector, and the same names as the Android app (demo-system/android/README.md, Telemetry). README.md in
// demo-system/ios lists what is sent; keep it and this file in step.
//
// Everything here fails quietly: without a collector the app works the same.
import Foundation
import MetricKit
import MetricKitInstrumentation
import Network
import OpenTelemetryApi
import OpenTelemetryProtocolExporterCommon
import OpenTelemetryProtocolExporterHttp
import OpenTelemetrySdk
import os
import ResourceExtension
import Sessions
import SignPostIntegration
import UIKit
import URLSessionInstrumentation

enum Telemetry {
    static let serviceName = "concierge-ios"
    static let serviceNamespace = "fakeco-securities"
    static let scope = "com.fakeco.securities"

    enum Key {
        static let sessionId = "session.id"
        static let personaRole = "app.persona.role"
        static let customerId = "app.customer.id"
        static let customerName = "app.customer.name"
        static let staffId = "app.staff.id"
        static let screenName = "app.screen.name"
        static let chatChip = "app.chat.chip"
    }

    private static let log = os.Logger(subsystem: "com.fakeco.securities", category: "otel")
    private static let lock = NSLock()
    nonisolated(unsafe) private static var started = false
    nonisolated(unsafe) private static var persona: () -> Person? = { nil }
    nonisolated(unsafe) private static var screens: [String] = []
    nonisolated(unsafe) private static var tracerProvider: TracerProviderSdk?
    nonisolated(unsafe) private static var logProcessor: LogRecordProcessor?
    nonisolated(unsafe) private static var keepAlive: [AnyObject] = []

    /// The OTLP base URL telemetry was started with ("" before `start`).
    nonisolated(unsafe) private(set) static var otlpURL = ""

    /// Starts telemetry. Call once at launch, before the API client sends anything.
    ///
    /// - Parameters:
    ///   - otlpURL: OTLP/HTTP base URL; the exporters add /v1/traces and /v1/logs.
    ///   - currentPersona: the signed-in person, or nil; read on every span and log record.
    ///   - spanExporter, logExporter: for tests (in-memory exporters, exported at once); nil means OTLP/HTTP in batches.
    static func start(otlpURL: String, currentPersona: @escaping () -> Person?,
                      spanExporter: SpanExporter? = nil, logExporter: LogRecordExporter? = nil) {
        guard lock.withLock({ () -> Bool in
            if started { return false }
            started = true
            return true
        }) else { return }
        persona = currentPersona
        self.otlpURL = otlpURL

        // Resource: the ResourceExtension detectors (device.model.identifier, device.id, os.*, telemetry.sdk.*, and
        // service.* from the bundle), then the names the Android app uses, which win.
        var resource = DefaultResources().get()
        resource.merge(other: Resource(attributes: [
            "service.name": .string(serviceName),
            "service.version": .string(appVersion),
            "service.namespace": .string(serviceNamespace),
            "deployment.environment.name": .string("demo"),
            "app.bundle.id": .string(Bundle.main.bundleIdentifier ?? ""),
        ]))

        let traces: SpanExporter
        let logs: LogRecordExporter
        if let spanExporter, let logExporter {
            traces = spanExporter
            logs = logExporter
        } else if let tracesURL = URL(string: "\(otlpURL)/v1/traces"), let logsURL = URL(string: "\(otlpURL)/v1/logs"),
                  tracesURL.host != nil {
            // Protobuf with gzip, as the Android agent sends. The exporter's own requests are not /api calls, so the
            // URLSession instrumentation below leaves them alone.
            let config = OtlpConfiguration(timeout: 10, compression: .gzip, exportAsJson: false)
            traces = OtlpHttpTraceExporter(endpoint: tracesURL, config: config, envVarHeaders: nil)
            logs = OtlpHttpLogExporter(endpoint: logsURL, config: config, envVarHeaders: nil)
        } else {
            log.warning("OpenTelemetry not started: bad OTLP URL \(otlpURL, privacy: .public)")
            return
        }
        let testing = spanExporter != nil

        // session.id (and session.previous_id) on every span and log record; session.start and session.end events.
        // A session ends after 30 minutes without telemetry or after 4 hours.
        let sessions = SessionManager(configuration: SessionConfig(sessionTimeout: 30 * 60, maxLifetime: 4 * 60 * 60))
        SessionManagerProvider.register(sessionManager: sessions)

        let spanOut: SpanProcessor = testing
            ? SimpleSpanProcessor(spanExporter: traces)
            : BatchSpanProcessor(spanExporter: traces, scheduleDelay: 2, maxExportBatchSize: 256)
        let tracer = TracerProviderBuilder()
            .with(resource: resource)
            .add(spanProcessor: SessionSpanProcessor(sessionManager: sessions))
            .add(spanProcessor: GlobalAttributesSpanProcessor())
            // Spans as os_signpost intervals, so they show in Instruments next to the app's own work.
            .add(spanProcessor: OSSignposterIntegration())
            .add(spanProcessor: spanOut)
            .build()
        OpenTelemetry.registerTracerProvider(tracerProvider: tracer)

        let logOut: LogRecordProcessor = testing
            ? SimpleLogRecordProcessor(logRecordExporter: logs)
            : BatchLogRecordProcessor(logRecordExporter: logs, scheduleDelay: 2)
        let logChain = GlobalAttributesLogRecordProcessor(next: SessionLogRecordProcessor(nextProcessor: logOut, sessionManager: sessions))
        let logger = LoggerProviderBuilder().with(resource: resource).with(processors: [logChain]).build()
        OpenTelemetry.registerLoggerProvider(loggerProvider: logger)
        lock.withLock {
            tracerProvider = tracer
            logProcessor = logChain
        }
        SessionEventInstrumentation.install()

        installURLSessionInstrumentation()
        AppLifecycle.install()
        NetworkChanges.install()
        // Crashes, hangs, CPU and disk exceptions and launch times from MetricKit, delivered at the next launch (crash
        // and hang diagnostics) or once a day (metrics). MXMetricManager holds its subscribers weakly.
        let metricKit = MetricKitInstrumentation()
        MXMetricManager.shared.add(metricKit)
        lock.withLock { keepAlive.append(metricKit) }

        log.info("OpenTelemetry started: OTLP \(otlpURL, privacy: .public), session \(sessions.getSession().id, privacy: .public)")
    }

    // MARK: API spans

    /// One CLIENT span per /api call, named after the method as on Android, with the stable HTTP attributes (url.full,
    /// http.response.status_code) and network.connection.type; W3C traceparent goes on the request.
    private static func installURLSessionInstrumentation() {
        let config = URLSessionInstrumentationConfiguration(
            shouldInstrument: { isApiCall($0) },
            nameSpan: { $0.httpMethod ?? "GET" },
            spanCustomization: { request, builder in
                if let tag = ChatCallTag.find(request) { builder.setAttribute(key: Key.chatChip, value: tag.chip) }
            },
            shouldInjectTracingHeaders: { isApiCall($0) },
            createdRequest: { request, span in
                guard let tag = ChatCallTag.find(request) else { return }
                tag.spanStarted(span.context, at: Date())
                ChatSpans.open(span.context.spanId, tag)
            },
            receivedResponse: { response, _, span in
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                ChatSpans.ended(span.context.spanId, failure: (200..<300).contains(status) ? nil : "HTTP \(status)")
            },
            receivedError: { error, _, _, span in
                let e = error as NSError
                ChatSpans.ended(span.context.spanId, failure: "\(e.domain) \(e.code)")
            },
            semanticConvention: .stable
        )
        let instrumentation = URLSessionInstrumentation(configuration: config)
        lock.withLock { keepAlive.append(instrumentation) }
    }

    static func isApiCall(_ request: URLRequest) -> Bool {
        request.url?.path.hasPrefix("/api/") ?? false
    }

    /// The chat calls whose client span is open, by span ID.
    private enum ChatSpans {
        private static let lock = NSLock()
        nonisolated(unsafe) private static var open: [SpanId: ChatCallTag] = [:]

        static func open(_ id: SpanId, _ tag: ChatCallTag) { lock.withLock { open[id] = tag } }

        /// Logs "chat message sent", then "chat reply complete" or "chat request failed: <error>", as the real Concierge
        /// Android app does. Logged at the end, not at send time, because only then is the span known for sure.
        static func ended(_ id: SpanId, failure: String?) {
            guard let tag = lock.withLock({ open.removeValue(forKey: id) }), let span = tag.spanContext else { return }
            tag.spanEnded(at: Date())
            Telemetry.log(.info, "chat message sent", span: span, timestamp: tag.start)
            if let failure {
                Telemetry.log(.error, "chat request failed: \(failure)", span: span)
            } else {
                Telemetry.log(.info, "chat reply complete", span: span)
            }
        }
    }

    // MARK: Attributes on every span and log record

    /// The persona attributes and app.screen.name (session.id comes from the Sessions processors).
    static func globalAttributes() -> [String: AttributeValue] {
        var out: [String: AttributeValue] = [:]
        if let p = persona() {
            out[Key.personaRole] = .string(p.role.rawValue)
            out[p.role == .customer ? Key.customerId : Key.staffId] = .string(p.id)
            if p.role == .customer { out[Key.customerName] = .string(p.name) }
        }
        if let screen = currentScreen { out[Key.screenName] = .string(screen) }
        return out
    }

    private struct GlobalAttributesSpanProcessor: SpanProcessor {
        let isStartRequired = true
        let isEndRequired = false
        func onStart(parentContext: SpanContext?, span: ReadableSpan) {
            for (k, v) in Telemetry.globalAttributes() { span.setAttribute(key: k, value: v) }
        }
        func onEnd(span: ReadableSpan) {}
        func shutdown(explicitTimeout: TimeInterval?) {}
        func forceFlush(timeout: TimeInterval?) {}
    }

    private struct GlobalAttributesLogRecordProcessor: LogRecordProcessor {
        let next: LogRecordProcessor
        func onEmit(logRecord: ReadableLogRecord) {
            var record = logRecord
            for (k, v) in Telemetry.globalAttributes() where record.attributes[k] == nil { record.setAttribute(key: k, value: v) }
            next.onEmit(logRecord: record)
        }
        func forceFlush(explicitTimeout: TimeInterval?) -> ExportResult { next.forceFlush(explicitTimeout: explicitTimeout) }
        func shutdown(explicitTimeout: TimeInterval?) -> ExportResult { next.shutdown(explicitTimeout: explicitTimeout) }
    }

    // MARK: Screens

    /// The screen on top, for app.screen.name ("SignInScreen", "CustomerHomeScreen", "ChatScreen", "StaffHomeScreen").
    static var currentScreen: String? { lock.withLock { screens.last } }

    /// Called by `.telemetryScreen(_:)`. A pushed screen appears before the one under it disappears, so the screens
    /// are a stack. Each change is a short INTERNAL span, `Appeared` or `Disappeared`, with app.screen.name.
    static func screenAppeared(_ name: String) {
        lock.withLock {
            screens.removeAll { $0 == name }
            screens.append(name)
        }
        mark("Appeared", screen: name)
    }

    static func screenDisappeared(_ name: String) {
        mark("Disappeared", screen: name)
        lock.withLock { screens.removeAll { $0 == name } }
    }

    private static func mark(_ spanName: String, screen: String) {
        let span = tracer.spanBuilder(spanName: spanName).setSpanKind(spanKind: .internal).setNoParent().startSpan()
        span.setAttribute(key: Key.screenName, value: screen)
        span.end()
    }

    // MARK: Events and log records

    static var tracer: Tracer { OpenTelemetry.instance.tracerProvider.get(instrumentationName: scope, instrumentationVersion: appVersion) }

    private static var logger: OpenTelemetryApi.Logger {
        OpenTelemetry.instance.loggerProvider.loggerBuilder(instrumentationScopeName: scope).setInstrumentationVersion(appVersion).build()
    }

    /// Emits an OpenTelemetry event (a log record with an event name), for example `app.sign_in`. `span` ties it to a
    /// trace; `timestamp` stamps it at another time than now.
    static func event(_ name: String, attributes: [String: AttributeValue] = [:], span: SpanContext? = nil, timestamp: Date? = nil) {
        var b = logger.logRecordBuilder().setEventName(name).setAttributes(attributes).setTimestamp(timestamp ?? Date())
        if let span, span.isValid { b = b.setSpanContext(span) }
        b.emit()
    }

    /// Emits a plain log record, for example "chat reply complete".
    static func log(_ severity: Severity, _ body: String, attributes: [String: AttributeValue] = [:], span: SpanContext? = nil,
                    timestamp: Date? = nil) {
        var b = logger.logRecordBuilder().setSeverity(severity).setBody(.string(body)).setAttributes(attributes)
            .setTimestamp(timestamp ?? Date())
        if let span, span.isValid { b = b.setSpanContext(span) }
        b.emit()
    }

    /// Sends what is queued now, for example before the app is suspended in the background.
    static func flush() {
        let (t, l) = lock.withLock { (tracerProvider, logProcessor) }
        t?.forceFlush()
        _ = l?.forceFlush(explicitTimeout: 5)
    }

    /// The session in progress ("" before `start`).
    static var sessionId: String {
        lock.withLock { started } ? SessionManagerProvider.getInstance().peekSession()?.id ?? "" : ""
    }

    static var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0"
    }
}

// MARK: - App start and lifecycle

/// `AppStart` spans (start.type cold from process start to the first active scene, warm from foreground to active) and
/// `device.app.lifecycle` events with `ios.app.state` (the OpenTelemetry semantic conventions for iOS lifecycle).
/// opentelemetry-swift has no app-start or lifecycle instrumentation, so this is the app's own.
enum AppLifecycle {
    nonisolated(unsafe) private static var startSpan: Span?
    nonisolated(unsafe) private static var observers: [NSObjectProtocol] = []

    static func install() {
        DispatchQueue.main.async { installOnMain() }
    }

    private static func installOnMain() {
        let cold = Telemetry.tracer.spanBuilder(spanName: "AppStart").setNoParent().setSpanKind(spanKind: .internal)
            .setStartTime(time: processStartTime() ?? Date()).startSpan()
        cold.setAttribute(key: "start.type", value: "cold")
        startSpan = cold
        if UIApplication.shared.applicationState == .active { endStart() }

        let center = NotificationCenter.default
        let states: [(Notification.Name, String)] = [
            (UIApplication.didBecomeActiveNotification, "active"),
            (UIApplication.willResignActiveNotification, "inactive"),
            (UIApplication.didEnterBackgroundNotification, "background"),
            (UIApplication.willEnterForegroundNotification, "foreground"),
            (UIApplication.willTerminateNotification, "terminate"),
        ]
        for (name, state) in states {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { _ in
                Telemetry.event("device.app.lifecycle", attributes: ["ios.app.state": .string(state)])
                switch state {
                case "foreground":
                    let warm = Telemetry.tracer.spanBuilder(spanName: "AppStart").setNoParent().setSpanKind(spanKind: .internal).startSpan()
                    warm.setAttribute(key: "start.type", value: "warm")
                    startSpan = warm
                case "active":
                    endStart()
                case "background", "terminate":
                    Telemetry.flush()
                default:
                    break
                }
            })
        }
    }

    private static func endStart() {
        startSpan?.end()
        startSpan = nil
    }

    /// When the kernel started this process.
    static func processStartTime() -> Date? {
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, getpid()]
        guard sysctl(&mib, u_int(mib.count), &info, &size, nil, 0) == 0 else { return nil }
        let t = info.kp_proc.p_un.__p_starttime
        return Date(timeIntervalSince1970: TimeInterval(t.tv_sec) + TimeInterval(t.tv_usec) / 1_000_000)
    }
}

// MARK: - Network changes

/// `network.change` events with `network.status` (available or lost) and `network.connection.type`, as the Android
/// agent sends. The URLSession instrumentation puts network.connection.type on each API span itself (NetworkStatus).
enum NetworkChanges {
    nonisolated(unsafe) private static var monitor: NWPathMonitor?
    nonisolated(unsafe) private static var last: String?

    static func install() {
        let m = NWPathMonitor()
        m.pathUpdateHandler = { path in
            let type: String
            if path.status != .satisfied { type = "unavailable" }
            else if path.usesInterfaceType(.wifi) { type = "wifi" }
            else if path.usesInterfaceType(.cellular) { type = "cell" }
            else if path.usesInterfaceType(.wiredEthernet) { type = "wired" }
            else { type = "unknown" }
            guard type != last else { return }
            let first = last == nil
            last = type
            if first { return } // the state at launch is not a change
            Telemetry.event("network.change", attributes: [
                "network.status": .string(path.status == .satisfied ? "available" : "lost"),
                "network.connection.type": .string(type),
            ])
        }
        m.start(queue: DispatchQueue(label: "com.fakeco.securities.network"))
        monitor = m
    }
}
