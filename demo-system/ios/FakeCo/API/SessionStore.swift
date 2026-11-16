import Foundation
import Observation

/// The signed-in person and their token, kept across app restarts (Android: SessionStore.kt). `person` is observable,
/// so the screens follow sign-in and sign-out; telemetry reads `currentPerson` for every span and log record, from any
/// thread.
@Observable
final class SessionStore: @unchecked Sendable {
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let lock = NSLock()
    @ObservationIgnored private var lockedPerson: Person?
    @ObservationIgnored private var lockedToken: String?

    /// The signed-in person (observable; set it with `set` or `clear`).
    private(set) var person: Person?

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        lockedToken = defaults.string(forKey: Keys.token)
        if let data = defaults.data(forKey: Keys.person) {
            lockedPerson = try? JSONDecoder().decode(Person.self, from: data)
        }
        person = lockedToken == nil ? nil : lockedPerson
        if lockedToken == nil { lockedPerson = nil }
    }

    var token: String? { lock.withLock { lockedToken } }

    /// The signed-in person, safe to read from any thread (telemetry processors run on the caller's thread).
    var currentPerson: Person? { lock.withLock { lockedPerson } }

    func set(token: String, person: Person) {
        lock.withLock {
            lockedToken = token
            lockedPerson = person
        }
        defaults.set(token, forKey: Keys.token)
        defaults.set(try? JSONEncoder().encode(person), forKey: Keys.person)
        self.person = person
    }

    func clear() {
        lock.withLock {
            lockedToken = nil
            lockedPerson = nil
        }
        defaults.removeObject(forKey: Keys.token)
        defaults.removeObject(forKey: Keys.person)
        person = nil
    }

    private enum Keys {
        static let token = "fakeco.session.token"
        static let person = "fakeco.session.person"
    }
}
