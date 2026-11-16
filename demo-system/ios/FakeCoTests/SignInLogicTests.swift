import XCTest
@testable import FakeCo

/// The sign-in screen's logic (SignInLogic.swift) and AppModel.signIn against a stub server, as SignInLogicTest.kt.
@MainActor
final class SignInLogicTests: XCTestCase {
    private func person(_ id: String, _ role: Role, _ name: String, email: String = "", note: String = "") -> Person {
        Person(id: id, role: role, name: name, email: email, note: note)
    }

    func testStaffIsGroupedInRoleOrderKeepingServerOrderWithinARole() {
        // The server sorts staff by id, so compliance comes first; the screen shows support first.
        let lee = person("CMP-lee", .compliance, "Lee Tran")
        let kai = person("OPS-kai", .operations, "Kai Jensen")
        let mia = person("OPS-mia", .operations, "Mia Rossi")
        let ben = person("SUP-ben", .support, "Ben Ortiz")
        let ava = person("SUP-ava", .support, "Ava Chen")
        let stray = person("CUS-0001", .customer, "Dana Ruiz")

        XCTAssertEqual(staffByRole([lee, kai, ben, stray, mia, ava]), [
            StaffSection(role: .support, people: [ben, ava]),
            StaffSection(role: .operations, people: [kai, mia]),
            StaffSection(role: .compliance, people: [lee]),
        ])
        XCTAssertEqual(staffByRole([kai]), [StaffSection(role: .operations, people: [kai])])
        XCTAssertEqual(staffByRole([]), [])
    }

    func testSearchMatchesNameIdEmailAndNoteIgnoringCaseAndSpaces() {
        let dana = person("CUS-0001", .customer, "Dana Ruiz", email: "dana.ruiz@example.com", note: "12 holdings")
        let marcus = person("CUS-0042", .customer, "Marcus Okafor", email: "marcus.okafor@example.com", note: "7 holdings")
        let whale = person("CUS-0058", .customer, "Priya Shah", email: "p.shah@example.com", note: "Whale: 140 holdings")
        let jordan = person("CUS-0003", .customer, "Jordan Park", email: "jordan@danaher.example", note: "9 holdings")
        let all = [dana, marcus, whale, jordan]

        XCTAssertEqual(filterCustomers(all, query: ""), all)
        XCTAssertEqual(filterCustomers(all, query: "   "), all)
        XCTAssertEqual(filterCustomers(all, query: "  DANA "), [dana, jordan]) // name, and email of someone else
        XCTAssertEqual(filterCustomers(all, query: "cus-0042"), [marcus]) // id
        XCTAssertEqual(filterCustomers(all, query: "whale"), [whale]) // note
        XCTAssertEqual(filterCustomers(all, query: "p.shah@"), [whale]) // email only
        XCTAssertEqual(filterCustomers(all, query: "holdings"), all)
        XCTAssertEqual(filterCustomers(all, query: "zebra"), [])
    }

    func testUrlsMustBeHttpOrEmpty() {
        XCTAssertNil(urlProblem(""))
        XCTAssertNil(urlProblem("  "))
        XCTAssertNil(urlProblem(" http://192.168.1.20:30080/ "))
        XCTAssertNil(urlProblem("https://collector.example/otlp"))
        XCTAssertNil(urlProblem("HTTP://localhost:30080"))
        XCTAssertNotNil(urlProblem("192.168.1.20:30080")) // parses with scheme "192.168.1.20" and no host
        XCTAssertNotNil(urlProblem("localhost:30080"))
        XCTAssertNotNil(urlProblem("ftp://192.168.1.20"))
        XCTAssertNotNil(urlProblem("http://"))
        XCTAssertNotNil(urlProblem("http://local host:30080"))
    }

    func testOtlpEndpointIsTheOverrideOrServerSlashOtlp() {
        XCTAssertEqual(effectiveOtlpURL(server: "http://s:1", otlpOverride: " http://c:4318/ ", defaultServer: "http://d:2"), "http://c:4318")
        XCTAssertEqual(effectiveOtlpURL(server: "http://s:1/", otlpOverride: "", defaultServer: "http://d:2"), "http://s:1/otlp")
        XCTAssertEqual(effectiveOtlpURL(server: "  ", otlpOverride: "", defaultServer: "http://d:2/"), "http://d:2/otlp")
    }

    func testEffectiveOtlpMatchesWhatAppSettingsGivesAfterSaving() {
        let settings = AppSettings(defaults: UserDefaults(suiteName: "SignInLogicTests.settings")!)
        for (server, otlp) in [("http://s:1/", ""), ("", ""), (" http://s:1 ", " http://c:4318/ ")] {
            settings.serverURL = server
            settings.otlpOverride = otlp
            XCTAssertEqual(settings.otlpURL, effectiveOtlpURL(server: server, otlpOverride: otlp, defaultServer: settings.defaultServerURL))
        }
    }

    // AppModel.signIn against the stub server.

    private var app: AppModel!
    private var session: SessionStore!
    private let danaJSON = #"{"id":"CUS-0001","role":"customer","name":"Dana Ruiz","email":"dana.ruiz@example.com","note":"12 holdings"}"#

    override func setUp() async throws {
        StubServer.reset()
        session = SessionStore(defaults: UserDefaults(suiteName: "SignInLogicTests.session")!)
        session.clear()
        let settings = AppSettings(defaults: UserDefaults(suiteName: "SignInLogicTests.settings")!)
        settings.serverURL = "http://stub.test"
        app = AppModel(settings: settings, session: session,
                       api: ApiClient(settings: settings, session: session, appVersion: "test", configuration: StubServer.configuration))
    }

    func testSignInCallsMeWithTheNewTokenAndKeepsTheAccountId() async throws {
        session.set(token: "old-token", person: person("SUP-ava", .support, "Ava Chen"))
        StubServer.reply("POST /api/login", #"{"token":"new-token","user":\#(danaJSON)}"#)
        StubServer.reply("GET /api/me", String(danaJSON.dropLast()) + #","account_id":"ACC-0001"}"#)

        let me = try await app.signIn(userId: "CUS-0001")

        XCTAssertEqual(me.accountId, "ACC-0001")
        XCTAssertEqual(session.person, me)
        XCTAssertEqual(session.token, "new-token")
        let seen = StubServer.seen
        XCTAssertEqual(seen.map { $0.url?.path }, ["/api/login", "/api/me"])
        XCTAssertEqual(try JSONSerialization.jsonObject(with: XCTUnwrap(seen[0].httpBody)) as? [String: String], ["user_id": "CUS-0001"])
        XCTAssertEqual(seen[1].value(forHTTPHeaderField: "Authorization"), "Bearer new-token")
    }

    func testSignInKeepsTheLoginPersonWhenMeFails() async throws {
        StubServer.reply("POST /api/login", #"{"token":"t","user":\#(danaJSON)}"#)
        StubServer.reply("GET /api/me", status: 500, #"{"error":{"code":"boom","message":"down"}}"#)

        let me = try await app.signIn(userId: "CUS-0001")

        XCTAssertEqual(me.name, "Dana Ruiz")
        XCTAssertNil(me.accountId)
        XCTAssertEqual(session.person, me)
        XCTAssertEqual(session.token, "t")
    }

    func testFailedLoginThrowsAndLeavesTheSessionAlone() async throws {
        StubServer.reply("POST /api/login", status: 404, #"{"error":{"code":"unknown_user","message":"No such person"}}"#)

        do {
            try await app.signIn(userId: "CUS-9999")
            XCTFail("expected ApiError")
        } catch let e as ApiError {
            XCTAssertEqual(e.code, "unknown_user")
            XCTAssertEqual(e.localizedDescription, "No such person")
        }
        XCTAssertNil(session.person)
        XCTAssertNil(session.token)
        XCTAssertEqual(StubServer.seen.count, 1)
    }
}
